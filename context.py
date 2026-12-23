"""Day-type, Uruguay holiday, and Open-Meteo historical weather context."""

from __future__ import annotations

import datetime as dt
import json
import urllib.parse
import urllib.request
from pathlib import Path

MONTEVIDEO_LAT = -34.9011
MONTEVIDEO_LON = -56.1645

# Fixed Uruguayan holidays (MM-DD)
FIXED_UY_HOLIDAYS = {
    "01-01": "Año Nuevo",
    "01-06": "Día de los Reyes",
    "05-01": "Día de los Trabajadores",
    "05-18": "Batalla de Las Piedras",
    "06-19": "Natalicio de Artigas",
    "07-18": "Jura de la Constitución",
    "08-25": "Declaratoria de la Independencia",
    "10-12": "Día de la Raza",
    "11-02": "Día de los Difuntos",
    "12-25": "Navidad",
}


def easter_date(year: int) -> dt.date:
    """Anonymous Gregorian algorithm for Easter Sunday."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(year, month, day)


def get_uy_holiday_name(day: dt.date) -> str | None:
    mmdd = day.strftime("%m-%d")
    if mmdd in FIXED_UY_HOLIDAYS:
        return FIXED_UY_HOLIDAYS[mmdd]
    easter = easter_date(day.year)
    carnival_mon = easter - dt.timedelta(days=48)
    carnival_tue = easter - dt.timedelta(days=47)
    if day in (carnival_mon, carnival_tue):
        return "Carnaval"
    turismo_start = easter - dt.timedelta(days=6)
    turismo_end = easter - dt.timedelta(days=1)
    if turismo_start <= day <= turismo_end:
        return "Semana de Turismo"
    return None


def day_category(day: dt.date) -> str:
    if get_uy_holiday_name(day):
        return "feriado"
    if day.weekday() == 5:
        return "sabado"
    if day.weekday() == 6:
        return "domingo"
    return "habil"


def load_weather_cache(cache_path: Path) -> dict[str, dict]:
    if not cache_path.exists():
        return {}
    return json.loads(cache_path.read_text(encoding="utf-8"))


def fetch_hourly_weather(dates: list[str], cache_path: Path) -> dict[str, dict]:
    """Fetch and cache hourly precipitation/temperature for given YYYY-MM-DD dates."""
    cache = load_weather_cache(cache_path)
    today_str = dt.date.today().isoformat()
    missing = sorted({d for d in dates if d not in cache and d < today_str})
    if not missing:
        return cache

    start_date = missing[0]
    end_date = missing[-1]
    params = urllib.parse.urlencode(
        {
            "latitude": MONTEVIDEO_LAT,
            "longitude": MONTEVIDEO_LON,
            "start_date": start_date,
            "end_date": end_date,
            "hourly": "precipitation,temperature_2m",
            "timezone": "America/Montevideo",
        }
    )
    url = f"https://archive-api.open-meteo.com/v1/archive?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "bondis-uy/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return cache

    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    precs = hourly.get("precipitation") or []
    temps = hourly.get("temperature_2m") or []

    by_date: dict[str, dict[str, dict]] = {}
    for t_str, pr, tp in zip(times, precs, temps):
        d_str, h_str = t_str.split("T")
        hh = h_str[:2]
        by_date.setdefault(d_str, {})[hh] = {
            "precip_mm": float(pr or 0.0),
            "temp_c": float(tp) if tp is not None else None,
        }

    for d_str in missing:
        if d_str in by_date:
            cache[d_str] = by_date[d_str]

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache


def weather_at(cache: dict[str, dict], ts: dt.datetime) -> dict | None:
    day_data = cache.get(ts.strftime("%Y-%m-%d"))
    if not day_data:
        return None
    return day_data.get(f"{ts:%H}")
