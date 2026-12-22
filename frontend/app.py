import json
import os
from pathlib import Path
from typing import Any

import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
API = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = float(os.getenv("API_TIMEOUT", "20"))
st.set_page_config(page_title="Окно погоды", page_icon="🌤️", layout="wide")


def request(method: str, path: str, **kwargs: Any) -> Any:
    try:
        r = requests.request(method, API + path, timeout=TIMEOUT, **kwargs)
        if r.status_code == 204:
            return True
        data = r.json()
        if r.ok:
            return data
        detail = data.get("detail", r.reason)
        if isinstance(detail, list):
            detail = " • ".join(f"{e['loc'][-1]} — {e['msg']}" for e in detail)
        st.error(f"{r.status_code} · {detail}")
    except requests.Timeout:
        st.error(
            "Превышено время ожидания. Проверьте состояние операции перед повтором."
        )
    except requests.ConnectionError:
        st.error("Нет связи с FastAPI. Проверьте API_URL и запуск сервера.")
    except (requests.RequestException, ValueError):
        st.error("Сервер вернул неожиданный ответ.")
    return None


def refresh(message: str) -> None:
    st.session_state["notice"] = message
    st.rerun()


def editor(city: dict | None = None) -> None:
    obj = city or {
        "name": "",
        "latitude": 55.75,
        "longitude": 37.62,
        "low": 5,
        "high": 25,
    }
    suffix = f"/{obj['id']}" if city else ""
    with st.form("city" + suffix, clear_on_submit=not city):
        name = st.text_input("Название города", obj["name"], max_chars=70)
        a, b = st.columns(2)
        lat = a.number_input(
            "Широта", -90.0, 90.0, float(obj["latitude"]), format="%.5f"
        )
        lon = b.number_input(
            "Долгота", -180.0, 180.0, float(obj["longitude"]), format="%.5f"
        )
        low = a.number_input("Минимум для прогулки, °C", -90.0, 60.0, float(obj["low"]))
        high = b.number_input(
            "Максимум для прогулки, °C", -90.0, 60.0, float(obj["high"])
        )
        if st.form_submit_button(
            "Сохранить изменения" if city else "Добавить город", type="primary"
        ):
            payload = {
                "name": name,
                "latitude": lat,
                "longitude": lon,
                "low": low,
                "high": high,
            }
            if request("PUT" if city else "POST", "/places" + suffix, json=payload):
                refresh("Карточка сохранена")


def table(rows: list[dict]) -> None:
    st.dataframe(
        [
            {
                "Город": r["name"],
                "Время UTC": r["time"][:16].replace("T", " "),
                "°C": r["temperature_2m"],
                "Ветер, км/ч": r["wind_speed_10m"],
                "Влажность, %": r["relative_humidity_2m"],
                "В диапазоне": "Да" if r["comfortable"] else "Нет",
            }
            for r in rows
        ],
        hide_index=True,
        width="stretch",
    )


def batch() -> None:
    st.subheader("Проверка записей")
    st.caption(
        "Загрузите JSON-массив до 200 городов. Для примера возьмите examples/places.json."
    )
    file = st.file_uploader("Файл с городами", type="json")
    if not file:
        return
    try:
        data = json.loads(file.getvalue())
        json.dumps(data, allow_nan=False)
    except (ValueError, RecursionError):
        st.error("Проверьте синтаксис JSON и кодировку файла.")
        return
    report = request("POST", "/validate", json={"records": data})
    if report is None:
        return
    good, bad = report["valid"], report["rejected"]
    a, b = st.columns(2)
    a.metric("Прошли проверку", len(good))
    b.metric("Отклонены", len(bad))
    if bad:
        st.dataframe(
            [{"Строка": x["row"], "Причины": " • ".join(x["reasons"])} for x in bad],
            hide_index=True,
            width="stretch",
        )
    if good:
        st.dataframe(good, hide_index=True, width="stretch")
        if st.button("Добавить проверенные города", type="primary"):
            count = 0
            for item in good:
                if request("POST", "/places", json=item) is None:
                    st.warning(f"Импорт остановлен. Сохранено {count} из {len(good)}.")
                    return
                count += 1
            refresh(f"Добавлено городов: {count}")


st.title("Окно погоды")
st.caption(
    "Сравните температуру с личными границами для прогулки. Данные — [Open-Meteo](https://open-meteo.com/)."
)
if "notice" in st.session_state:
    st.success(st.session_state.pop("notice"))
mode = st.sidebar.radio("Раздел", ["Мои города", "Добавить город", "Импорт JSON"])
if mode == "Добавить город":
    editor()
elif mode == "Импорт JSON":
    batch()
else:
    q = st.text_input("Поиск по названию", placeholder="Например, Сочи")
    page = st.number_input("Страница · по 20 городов", 1, 50000000, 1, key="page_" + q)
    cities = request(
        "GET", "/places", params={"q": q, "limit": 20, "offset": (page - 1) * 20}
    )
    if cities is None:
        st.stop()
    if not cities:
        st.info(
            "Городов нет на этой странице. Измените поиск или добавьте города через меню слева."
        )
        st.stop()
    names = {c["id"]: c["name"] for c in cities}
    st.dataframe(
        [
            {
                "ID": c["id"],
                "Город": c["name"],
                "Широта": c["latitude"],
                "Долгота": c["longitude"],
                "От, °C": c["low"],
                "До, °C": c["high"],
            }
            for c in cities
        ],
        hide_index=True,
        width="stretch",
    )
    st.subheader("Погода сейчас")
    ids = st.multiselect(
        "До 10 городов на странице",
        list(names),
        default=list(names)[:3],
        format_func=names.get,
        max_selections=10,
    )
    if st.button("Сравнить и сохранить", type="primary", disabled=not ids):
        with st.spinner("Получаем данные Open-Meteo…"):
            result = request("POST", "/compare", json={"ids": ids})
        if result:
            st.success("Наблюдения сохранены")
            table(result)
    st.divider()
    choice = st.selectbox("Карточка города", list(names), format_func=names.get)
    city = request("GET", f"/places/{choice}")
    if city:
        rows = request("GET", f"/places/{choice}/history")
        if rows:
            table(rows)
        elif rows == []:
            st.caption("История пока пуста. Выберите город для сравнения выше.")
        with st.expander("Редактировать"):
            st.caption("При изменении координат прежняя история будет удалена.")
            editor(city)
        with st.expander("Удалить"), st.form(f"delete_{choice}"):
            agreed = st.checkbox("Удалить город вместе с историей наблюдений")
            if st.form_submit_button("Удалить город"):
                if not agreed:
                    st.warning("Отметьте подтверждение удаления.")
                elif request("DELETE", f"/places/{choice}"):
                    refresh("Город удалён")
