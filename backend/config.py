import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

DB_PATH = ROOT / os.getenv("DB_PATH", "data/weather.sqlite3")
WEATHER_URL = os.getenv("WEATHER_URL", "https://api.open-meteo.com/v1/forecast")
USER_AGENT = os.getenv("WEATHER_USER_AGENT", "WeatherWindow/1.0")
TIMEOUT = float(os.getenv("WEATHER_TIMEOUT", "8"))
