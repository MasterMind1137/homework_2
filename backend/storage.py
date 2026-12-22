import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from . import config
from .schemas import PlaceIn, PlaceOut, Reading


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(config.DB_PATH, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Название уже занято или город был удалён") from exc
    except sqlite3.OperationalError as exc:
        raise HTTPException(503, "Хранилище временно недоступно") from exc
    finally:
        db.close()


def initialize() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connection() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS places (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                key TEXT UNIQUE NOT NULL, latitude REAL, longitude REAL,
                low REAL, high REAL, revision INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS readings (
                place_id INTEGER REFERENCES places(id) ON DELETE CASCADE,
                time TEXT, payload TEXT NOT NULL, PRIMARY KEY(place_id, time)
            );
        """)


def lookup(db: sqlite3.Connection, place_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM places WHERE id=?", (place_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Город с ID {place_id} не найден")
    return row


def decode(row: sqlite3.Row) -> PlaceOut:
    return PlaceOut(**{k: row[k] for k in PlaceOut.model_fields})


def save(place: PlaceIn, place_id: int | None = None) -> PlaceOut:
    values = {**place.model_dump(), "key": place.name.casefold()}
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if place_id is None:
            cursor = db.execute(
                """
                INSERT INTO places(name,key,latitude,longitude,low,high)
                VALUES(:name,:key,:latitude,:longitude,:low,:high)
            """,
                values,
            )
            place_id = cursor.lastrowid
        else:
            old = decode(lookup(db, place_id))
            if (place.latitude, place.longitude) != (old.latitude, old.longitude):
                db.execute("DELETE FROM readings WHERE place_id=?", (place_id,))
            db.execute(
                """
                UPDATE places SET name=:name,key=:key,latitude=:latitude,
                longitude=:longitude,low=:low,high=:high,revision=revision+1 WHERE id=:id
            """,
                {**values, "id": place_id},
            )
        return decode(lookup(db, place_id))


def snapshot(ids: list[int]) -> list[tuple[PlaceOut, int]]:
    with connection() as db:
        rows = [lookup(db, i) for i in ids]
        return [(decode(row), row["revision"]) for row in rows]


def record(items: list[Reading], versions: list[int]) -> None:
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for item, version in zip(items, versions, strict=True):
            if lookup(db, item.place_id)["revision"] != version:
                raise HTTPException(409, "Город изменён. Повторите запрос")
            db.execute(
                """
                INSERT OR REPLACE INTO readings(place_id,time,payload) VALUES(?,?,?)
            """,
                (item.place_id, item.time.isoformat(), item.model_dump_json()),
            )
