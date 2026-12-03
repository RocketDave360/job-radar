import json
import math
import re
from pathlib import Path

import httpx

CACHE_FILE = Path(__file__).resolve().parent.parent / "data" / "geocache.json"

FULL_POSTCODE_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)(\d[A-Z]{2})$")
OUTCODE_RE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?$")
SETTLEMENT_TYPES = {
    "city",
    "capital city",
    "town",
    "village",
    "hamlet",
    "suburb",
    "other settlement",
}

_cache = None


def normalise_key(text):
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def load_cache():
    global _cache

    if _cache is None:
        try:
            _cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            _cache = {}

    return _cache


def save_cache():
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(
        json.dumps(load_cache(), indent=1),
        encoding="utf-8",
    )


def cache_size():
    return len(load_cache())


def coords(text):
    key = normalise_key(text)

    if not key:
        return None

    value = load_cache().get(key)

    return tuple(value) if value else None


def haversine_miles(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    d_lat = lat2 - lat1
    d_lon = lon2 - lon1
    h = (
        math.sin(d_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(d_lon / 2) ** 2
    )

    return 3958.8 * 2 * math.asin(math.sqrt(h))


def distance_miles(origin_text, job_location):
    origin = coords(origin_text)
    target = coords(job_location)

    if not origin or not target:
        return None

    return round(haversine_miles(origin, target), 1)


async def get_json(client, url, params=None):
    response = await client.get(url, params=params)

    if response.status_code == 404:
        return None

    response.raise_for_status()
    return response.json()


def pick_place(results, name):
    if not results:
        return {}

    wanted = name.lower()

    for place in results:
        local_type = str(place.get("local_type") or "").lower()
        place_name = str(place.get("name_1") or "").lower()

        if local_type in SETTLEMENT_TYPES and place_name == wanted:
            return place

    for place in results:
        if str(place.get("local_type") or "").lower() in SETTLEMENT_TYPES:
            return place

    return results[0]


async def lookup(client, text):
    clean = re.sub(r"\s+", "", text).upper()

    if FULL_POSTCODE_RE.match(clean):
        data = await get_json(
            client,
            f"https://api.postcodes.io/postcodes/{clean}",
        )
        result = (data or {}).get("result") or {}
    elif OUTCODE_RE.match(clean):
        data = await get_json(
            client,
            f"https://api.postcodes.io/outcodes/{clean}",
        )
        result = (data or {}).get("result") or {}
    else:
        name = text.split(",")[0].strip()
        data = await get_json(
            client,
            "https://api.postcodes.io/places",
            {"q": name, "limit": 5},
        )
        result = pick_place((data or {}).get("result") or [], name)

    lat = result.get("latitude")
    lon = result.get("longitude")

    if lat is None or lon is None:
        return None

    return [float(lat), float(lon)]


async def geocode_many(texts, max_new=40):
    cache = load_cache()
    pending = []

    for text in texts:
        key = normalise_key(text)

        if key and key not in cache and text not in pending:
            pending.append(text)

    if not pending:
        return

    async with httpx.AsyncClient(timeout=15) as client:
        for text in pending[:max_new]:
            try:
                found = await lookup(client, text)
            except Exception:
                break

            cache[normalise_key(text)] = found

    save_cache()