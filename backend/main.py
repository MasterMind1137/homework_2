import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Path, Query, Response
from pydantic import ValidationError

from . import config, storage
from .schemas import (
    Batch,
    PlaceIn,
    PlaceOut,
    Reading,
    Rejected,
    Report,
    Selection,
    WeatherOut,
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await asyncio.to_thread(storage.initialize)
    yield


app = FastAPI(
    title="Окно погоды",
    description="Выбор города для прогулки. Каталог, личные температурные границы и данные Open-Meteo в UTC.",
    version="1.0.0",
    lifespan=lifespan,
)
PlaceId = Annotated[int, Path(gt=0, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
COLLECTION = "GET, POST, OPTIONS"
ITEM = "GET, PUT, DELETE, OPTIONS"


@app.get("/health", summary="Проверить подключение к SQLite")
def health() -> dict[str, str]:
    with storage.connection() as db:
        db.execute("SELECT id FROM places LIMIT 1")
    return {"status": "ok"}


@app.get(
    "/places", response_model=list[PlaceOut], summary="Найти города по части названия"
)
def places(
    q: Annotated[str, Query(max_length=70)] = "",
    limit: Limit = 20,
    offset: Annotated[int, Query(ge=0, le=10**9)] = 0,
) -> list[PlaceOut]:
    with storage.connection() as db:
        rows = db.execute(
            "SELECT * FROM places WHERE instr(key, ?) > 0 ORDER BY id LIMIT ? OFFSET ?",
            (" ".join(q.split()).casefold(), limit, offset),
        )
        return [storage.decode(row) for row in rows]


@app.post("/places", status_code=201, response_model=PlaceOut, summary="Добавить город")
def create(place: PlaceIn) -> PlaceOut:
    return storage.save(place)


@app.get("/places/{place_id}", response_model=PlaceOut, summary="Открыть карточку")
def get_place(place_id: PlaceId) -> PlaceOut:
    with storage.connection() as db:
        return storage.decode(storage.lookup(db, place_id))


@app.put(
    "/places/{place_id}", response_model=PlaceOut, summary="Заменить карточку города"
)
def update(place_id: PlaceId, place: PlaceIn) -> PlaceOut:
    return storage.save(place, place_id)


@app.delete(
    "/places/{place_id}", status_code=204, summary="Удалить город вместе с историей"
)
def delete(place_id: PlaceId) -> Response:
    with storage.connection() as db:
        if not db.execute("DELETE FROM places WHERE id=?", (place_id,)).rowcount:
            raise HTTPException(404, "Город не найден")
    return Response(status_code=204)


@app.options("/places", summary="Методы коллекции")
def collection_options(response: Response) -> list[str]:
    response.headers["Allow"] = COLLECTION
    return COLLECTION.split(", ")


@app.options("/places/{place_id}", summary="Методы карточки")
def item_options(place_id: PlaceId, response: Response) -> list[str]:
    response.headers["Allow"] = ITEM
    return ITEM.split(", ")


@app.post(
    "/validate", response_model=Report, summary="Проверить пакет без записи в базу"
)
def validate_batch(batch: Batch) -> Report:
    result = Report(valid=[], rejected=[])
    with storage.connection() as db:
        seen = {row["key"] for row in db.execute("SELECT key FROM places")}
    for n, raw in enumerate(batch.records, 1):
        try:
            place = PlaceIn.model_validate(raw)
        except ValidationError as exc:
            reasons = [
                f"{'.'.join(map(str, e['loc'])) or 'record'}: {e['msg']}"
                for e in exc.errors()
            ]
        else:
            if place.name.casefold() not in seen:
                seen.add(place.name.casefold())
                result.valid.append(place)
                continue
            reasons = ["Такой город уже в базе или в текущем пакете"]
        result.rejected.append(Rejected(row=n, reasons=reasons))
    return result


async def fetch(client: httpx.AsyncClient, city: PlaceOut) -> Reading:
    params = {
        "latitude": city.latitude,
        "longitude": city.longitude,
        "current": "temperature_2m,wind_speed_10m,relative_humidity_2m",
        "timezone": "GMT",
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
    }
    try:
        response = await client.get(config.WEATHER_URL, params=params)
        response.raise_for_status()
        weather = WeatherOut.model_validate(response.json()["current"])
    except httpx.TimeoutException as exc:
        raise HTTPException(504, f"{city.name}: Open-Meteo не ответил вовремя") from exc
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(502, f"{city.name}: данные Open-Meteo недоступны") from exc
    return Reading(
        **weather.model_dump(),
        place_id=city.id,
        name=city.name,
        comfortable=city.low <= weather.temperature_2m <= city.high,
    )


@app.post(
    "/compare",
    response_model=list[Reading],
    summary="Сравнить города и сохранить наблюдения",
)
async def compare(selection: Selection) -> list[Reading]:
    if any(i > 2**63 - 1 for i in selection.ids):
        raise HTTPException(422, "ID выходит за диапазон SQLite")
    saved = await asyncio.to_thread(storage.snapshot, selection.ids)
    async with httpx.AsyncClient(
        timeout=config.TIMEOUT, headers={"User-Agent": config.USER_AGENT}
    ) as client:
        results = await asyncio.gather(
            *(fetch(client, p) for p, _ in saved), return_exceptions=True
        )
    readings = []
    for result in results:
        if isinstance(result, BaseException):
            raise result
        readings.append(result)
    await asyncio.to_thread(storage.record, readings, [rev for _, rev in saved])
    return readings


@app.get(
    "/places/{place_id}/history",
    response_model=list[Reading],
    summary="Последние наблюдения",
)
def history(place_id: PlaceId, limit: Limit = 20) -> list[Reading]:
    with storage.connection() as db:
        storage.lookup(db, place_id)
        rows = db.execute(
            "SELECT payload FROM readings WHERE place_id=? ORDER BY time DESC LIMIT ?",
            (place_id, limit),
        )
        return [Reading.model_validate_json(row["payload"]) for row in rows]
