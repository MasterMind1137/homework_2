import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.main import app

CITY = {
    "name": "  Нью   Йорк ",
    "latitude": 40.71,
    "longitude": -74.0,
    "low": 5,
    "high": 25,
}
CURRENT = {
    "time": "2026-01-03T11:00",
    "temperature_2m": 5,
    "wind_speed_10m": 12,
    "relative_humidity_2m": 45,
    "interval": 900,
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    with TestClient(app) as c:
        yield c


def test_docs(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    for path in ["/places", "/places/{place_id}"]:
        assert set(
            client.options(path.replace("{place_id}", "1"))
            .headers["allow"]
            .lower()
            .split(", ")
        ) == set(paths[path])


def test_lifecycle_and_restart(client):
    r = client.post("/places", json=CITY)
    assert r.status_code == 201 and r.json()["name"] == "Нью Йорк"
    assert client.post("/places", json={**CITY, "name": "нью йорк"}).status_code == 409
    client.post("/places", json={**CITY, "name": "Сочи"})
    assert client.get("/places", params={"q": "ЬЮ"}).json() == [r.json()]
    assert client.get("/places?limit=1&offset=1").json()[0]["name"] == "Сочи"
    assert client.put("/places/1", json={**CITY, "name": "Сочи"}).status_code == 409
    assert client.put("/places/1", json={**CITY, "high": 20}).status_code == 200
    with TestClient(app) as new:
        assert new.get("/places/1").json()["high"] == 20
        assert new.delete("/places/1").status_code == 204
    for method in ["get", "delete", "put"]:
        assert client.request(method, "/places/1", json=CITY).status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "  "},
        {"name": "42"},
        {"low": 25},
        {"latitude": 91},
        {"longitude": 181},
        {"foo": 1},
        {"low": True},
    ],
)
def test_bad_input(client, changes):
    assert client.post("/places", json={**CITY, **changes}).status_code == 422
    assert client.get("/places").json() == []


@pytest.mark.parametrize("url", ["/places/0", "/places?limit=101", "/places?offset=-1"])
def test_query(client, url):
    assert client.get(url).status_code == 422


def test_batch(client):
    rows = json.loads(
        (Path(__file__).parents[1] / "examples/places.json").read_text(encoding="utf-8")
    )
    report = client.post("/validate", json={"records": rows}).json()
    assert len(report["valid"]) == 3
    assert [r["row"] for r in report["rejected"] if r["reasons"]] == [4, 5, 6]
    assert client.get("/places").json() == []


def test_parallel_and_history(client, monkeypatch):
    for name in ("Москва", "Сочи"):
        client.post("/places", json={**CITY, "name": name})
    waiting = set()

    async def weather(self, url, params):
        waiting.add(asyncio.current_task())
        for _ in range(100):
            if len(waiting) >= 2:
                break
            await asyncio.sleep(0.005)
        assert len(waiting) >= 2
        return httpx.Response(
            200, json={"current": CURRENT}, request=httpx.Request("GET", url)
        )

    monkeypatch.setattr(httpx.AsyncClient, "get", weather)
    r = client.post("/compare", json={"ids": [2, 1]}).json()
    assert [x["place_id"] for x in r] == [2, 1]
    assert "interval" not in r[0] and r[0]["comfortable"] and r[0]["time"].endswith("Z")
    assert client.get("/places/1/history").json() == [r[1]]
    client.put("/places/1", json={**CITY, "latitude": 35})
    assert client.get("/places/1/history").json() == []


@pytest.mark.parametrize(
    "failure,code",
    [(httpx.ReadTimeout, 504), (httpx.ConnectError, 502), (ValueError, 502)],
)
def test_upstream_failure(client, monkeypatch, failure, code):
    async def fail(*args, **kwargs):
        raise failure("offline")

    monkeypatch.setattr(httpx.AsyncClient, "get", fail)
    client.post("/places", json=CITY)
    assert client.post("/compare", json={"ids": [1]}).status_code == code
    assert client.get("/places/1/history").json() == []
