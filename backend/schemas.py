from datetime import UTC, datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str = Field(min_length=2, max_length=70, examples=["Москва"])
    latitude: float = Field(ge=-90, le=90, strict=True, examples=[55.75])
    longitude: float = Field(ge=-180, le=180, strict=True, examples=[37.62])
    low: float = Field(ge=-90, le=60, strict=True, description="Нижний порог, °C")
    high: float = Field(ge=-90, le=60, strict=True, description="Верхний порог, °C")

    @field_validator("name", mode="before")
    @classmethod
    def normalize(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = " ".join(value.split())
            if not any(c.isalpha() for c in value):
                raise ValueError("В названии нужна хотя бы одна буква")
        return value

    @model_validator(mode="after")
    def check_range(self) -> Self:
        if self.low >= self.high:
            raise ValueError("Нижний порог должен быть меньше верхнего")
        return self


class PlaceOut(PlaceIn):
    id: int


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    records: list[Any] = Field(min_length=1, max_length=200)


class Rejected(BaseModel):
    row: int
    reasons: list[str]


class Report(BaseModel):
    valid: list[PlaceIn]
    rejected: list[Rejected]


class WeatherOut(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    time: datetime
    temperature_2m: float = Field(ge=-100, le=70)
    wind_speed_10m: float = Field(ge=0)
    relative_humidity_2m: int = Field(ge=0, le=100)

    @field_validator("time", mode="before")
    @classmethod
    def utc_time(cls, value: Any) -> datetime:
        # Open-Meteo returns local ISO timestamps without an offset. We request GMT.
        if isinstance(value, datetime):
            return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Ожидалась дата и время ISO 8601")
        dt = datetime.fromisoformat(value)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


class Reading(WeatherOut):
    place_id: int
    name: str
    comfortable: bool


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(min_length=1, max_length=10)

    @field_validator("ids")
    @classmethod
    def unique_positive(cls, ids: list[int]) -> list[int]:
        if min(ids) <= 0 or len(set(ids)) != len(ids):
            raise ValueError("Нужны уникальные положительные ID")
        return ids
