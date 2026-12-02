"""Live environmental data fetcher for Osh using Open-Meteo Air Quality and Weather APIs."""

from copy import deepcopy
import json
import os
import threading
import time
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

OPEN_METEO_AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
OPEN_METEO_WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
OSH_CENTER_LAT = 40.514
OSH_CENTER_LNG = 72.8161
CACHE_TTL_SECONDS = 600
REQUEST_TIMEOUT_SECONDS = 5

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {
    "fetched_at": 0.0,
    "air_by_id": {},
    "weather": None,
    "is_live": False,
}


def classify_aqi(aqi_value: int) -> tuple[str, float]:
    """Map US AQI value to EcoOsh status category and heatmap weight."""
    if aqi_value <= 50:
        status = "good"
    elif aqi_value <= 100:
        status = "moderate"
    elif aqi_value <= 150:
        status = "unhealthy"
    else:
        status = "critical"

    weight = round(min(1.0, max(0.18, aqi_value / 185.0)), 2)
    return status, weight


def fetch_json_url(base_url: str, params: dict[str, Any]) -> Any:
    """Execute a GET request against a JSON HTTP endpoint."""
    query = urlencode(params)
    url = f"{base_url}?{query}"
    with urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def build_air_snapshot(item: dict[str, Any]) -> dict[str, Any]:
    """Extract current pollutants and 6-hour AQI trend from an Open-Meteo response block."""
    current = item.get("current", {})
    hourly = item.get("hourly", {})

    raw_aqi = current.get("us_aqi")
    aqi = int(round(raw_aqi)) if raw_aqi is not None else 0
    status, weight = classify_aqi(aqi)

    raw_times = hourly.get("time", [])[-6:]
    raw_values = hourly.get("us_aqi", [])[-6:]
    trend_labels = [t.split("T")[-1][:5] for t in raw_times]
    trend_values = [int(round(v)) if v is not None else aqi for v in raw_values]

    return {
        "score": aqi,
        "status": status,
        "severity_weight": weight,
        "observed_at": current.get("time"),
        "pm2_5": round(float(current.get("pm2_5") or 0.0), 1),
        "pm10": round(float(current.get("pm10") or 0.0), 1),
        "no2": round(float(current.get("nitrogen_dioxide") or 0.0), 1),
        "so2": round(float(current.get("sulphur_dioxide") or 0.0), 1),
        "co": round(float(current.get("carbon_monoxide") or 0.0), 1),
        "trend_labels": trend_labels,
        "trend_values": trend_values,
    }


def fetch_live_snapshot(air_stations: list[dict[str, Any]], force_refresh: bool = False) -> dict[str, Any]:
    """Fetch and cache live Osh air quality and weather telemetry, falling back gracefully."""
    if os.environ.get("ECO_OSH_DISABLE_LIVE_API") == "1":
        return {"is_live": False, "air_by_id": {}, "weather": None}

    now = time.monotonic()
    with _CACHE_LOCK:
        cache_valid = not force_refresh and (now - _CACHE["fetched_at"] < CACHE_TTL_SECONDS)
        if cache_valid and _CACHE["fetched_at"] > 0:
            return {
                "is_live": _CACHE["is_live"],
                "air_by_id": deepcopy(_CACHE["air_by_id"]),
                "weather": deepcopy(_CACHE["weather"]),
            }

    air_by_id: dict[str, dict[str, Any]] = {}
    weather_data: dict[str, Any] | None = None
    is_live = False

    try:
        if air_stations:
            lats = ",".join(str(s["lat"]) for s in air_stations)
            lngs = ",".join(str(s["lng"]) for s in air_stations)
            raw_air = fetch_json_url(
                OPEN_METEO_AIR_URL,
                {
                    "latitude": lats,
                    "longitude": lngs,
                    "current": "us_aqi,pm2_5,pm10,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide",
                    "hourly": "us_aqi",
                    "past_hours": 6,
                    "forecast_hours": 1,
                    "timezone": "Asia/Bishkek",
                },
            )
            blocks = raw_air if isinstance(raw_air, list) else [raw_air]
            for station, block in zip(air_stations, blocks):
                if isinstance(block, dict) and "current" in block:
                    air_by_id[station["id"]] = build_air_snapshot(block)
            if air_by_id:
                is_live = True

        raw_weather = fetch_json_url(
            OPEN_METEO_WEATHER_URL,
            {
                "latitude": OSH_CENTER_LAT,
                "longitude": OSH_CENTER_LNG,
                "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,surface_pressure",
                "timezone": "Asia/Bishkek",
            },
        )
        current_weather = raw_weather.get("current", {})
        if current_weather:
            weather_data = {
                "temperature_c": round(float(current_weather.get("temperature_2m") or 0.0), 1),
                "humidity_pct": int(round(float(current_weather.get("relative_humidity_2m") or 0))),
                "wind_speed_kmh": round(float(current_weather.get("wind_speed_10m") or 0.0), 1),
                "precipitation_mm": round(float(current_weather.get("precipitation") or 0.0), 1),
                "pressure_hpa": round(float(current_weather.get("surface_pressure") or 0.0), 1),
                "observed_at": current_weather.get("time"),
            }
            is_live = True
    except (URLError, TimeoutError, ValueError, OSError):
        # Return previous cached data if available, otherwise signal offline fallback.
        with _CACHE_LOCK:
            if _CACHE["is_live"]:
                return {
                    "is_live": True,
                    "air_by_id": deepcopy(_CACHE["air_by_id"]),
                    "weather": deepcopy(_CACHE["weather"]),
                }
        return {"is_live": False, "air_by_id": {}, "weather": None}

    with _CACHE_LOCK:
        _CACHE["fetched_at"] = now
        _CACHE["air_by_id"] = deepcopy(air_by_id)
        _CACHE["weather"] = deepcopy(weather_data)
        _CACHE["is_live"] = is_live

    return {"is_live": is_live, "air_by_id": air_by_id, "weather": weather_data}


def merge_live_station_data(station: dict[str, Any], live_air: dict[str, Any] | None, lang: str) -> dict[str, Any]:
    """Merge live Open-Meteo air metrics into a localized station copy."""
    merged = dict(station)
    if not live_air or station.get("category") != "air":
        merged["data_source"] = "baseline"
        return merged

    unit_ug = "ug/m3" if lang == "en" else "мкг/м³"
    merged["score"] = live_air["score"]
    merged["status"] = live_air["status"]
    merged["severity_weight"] = live_air["severity_weight"]
    merged["observed_at"] = live_air["observed_at"]
    merged["data_source"] = "live"
    merged["metrics"] = [
        {"label": "PM2.5", "value": live_air["pm2_5"], "unit": unit_ug},
        {"label": "PM10", "value": live_air["pm10"], "unit": unit_ug},
        {"label": "NO2", "value": live_air["no2"], "unit": unit_ug},
        {"label": "SO2 / CO", "value": f"{live_air['so2']} / {live_air['co']}", "unit": unit_ug},
    ]
    if live_air["trend_labels"] and live_air["trend_values"]:
        merged["trend_labels"] = live_air["trend_labels"]
        merged["trend_values"] = live_air["trend_values"]

    return merged
