import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv()

REED_API_KEY = os.getenv("REED_API_KEY", "")
JOOBLE_API_KEY = os.getenv("JOOBLE_API_KEY", "")
JOOBLE_BASE_URL = os.getenv("JOOBLE_BASE_URL", "https://uk.jooble.org/api")

try:
    JOOBLE_MIN_INTERVAL_HOURS = float(
        os.getenv("JOOBLE_MIN_INTERVAL_HOURS", "3")
    )
except ValueError:
    JOOBLE_MIN_INTERVAL_HOURS = 3.0

try:
    JOOBLE_MAX_CALLS_PER_DAY = int(
        os.getenv("JOOBLE_MAX_CALLS_PER_DAY", "80")
    )
except ValueError:
    JOOBLE_MAX_CALLS_PER_DAY = 80

JOOBLE_STATE_FILE = (
    Path(__file__).resolve().parent.parent / "data" / "jooble_state.json"
)
JOOBLE_RADIUS_KM = [0, 4, 8, 16, 26, 40, 80]
JOOBLE_MAX_ATTEMPTS = 3

EMPLOYER_FEEDS = [
    url.strip()
    for url in os.getenv("EMPLOYER_FEEDS", "").splitlines()
    if url.strip()
]

HOURS_PER_YEAR = 37.5 * 52
POUND = "\u00a3"

FULL_POSTCODE_RE = re.compile(r"^([A-Z]{1,2}\d[A-Z\d]?)(\d[A-Z]{2})$")
OUTCODE_RE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?$")

STRONG_BLOCK_PATTERNS = [
    r"\bdegree\s+required\b",
    r"\bgraduate\s+only\b",
    r"\b5\+?\s*years?.{0,30}experience\b",
]

UNDER_18_BLOCK_PATTERNS = [
    r"\b18\+",
    r"\bover\s+18\b",
    r"\baged?\s+18\b",
    r"\bminimum\s+age\s+18\b",
    r"\bmust\s+be\s+18\b",
    r"\b18\s+years?\s+old\b",
]

STATS = {}
ERRORS = {}
JOOBLE_LAST = {}


def redact(text):
    text = str(text)

    for secret in (REED_API_KEY, JOOBLE_API_KEY):
        if secret:
            text = text.replace(secret, "***")

    return re.sub(r"/api/[0-9a-fA-F-]{20,}", "/api/***", text)


def note_error(name, exc):
    ERRORS[name] = redact(
        f"{datetime.now().isoformat(timespec='seconds')} {exc!r}"
    )


async def fetch_json(url, params=None, auth=None):
    async with httpx.AsyncClient(
        timeout=30,
        follow_redirects=True,
    ) as client:
        response = await client.get(
            url,
            params=params,
            auth=auth,
        )
        response.raise_for_status()
        return response.json()


async def post_json(url, payload):
    async with httpx.AsyncClient(
        timeout=30,
        follow_redirects=True,
    ) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        return response.json()


async def resolve_locations(text):
    text = (text or "").strip()

    if not text:
        return [""]

    clean = re.sub(r"\s+", "", text).upper()
    is_full = bool(FULL_POSTCODE_RE.match(clean))
    is_outcode = bool(OUTCODE_RE.match(clean))

    if not is_full and not is_outcode:
        return [text]

    candidates = []

    try:
        if is_full:
            data = await fetch_json(
                f"https://api.postcodes.io/postcodes/{clean}"
            )
            result = data.get("result") or {}
            candidates.append(result.get("postcode"))
            candidates.append(result.get("outcode"))

            parish = result.get("parish") or ""

            if parish and "unparished" not in parish.lower():
                candidates.append(parish)

            candidates.append(result.get("admin_district"))
        else:
            data = await fetch_json(
                f"https://api.postcodes.io/outcodes/{clean}"
            )
            result = data.get("result") or {}
            candidates.append(clean)

            districts = result.get("admin_district") or []

            if districts:
                candidates.append(districts[0])

    except Exception:
        candidates = [text.upper()]

    unique = []

    for candidate in candidates:
        if candidate and candidate not in unique:
            unique.append(candidate)

    return unique or [text]


def is_postcode_like(text):
    clean = re.sub(r"\s+", "", str(text or "")).upper()
    return bool(FULL_POSTCODE_RE.match(clean) or OUTCODE_RE.match(clean))


def jooble_location_order(locations):
    names = [loc for loc in locations if loc and not is_postcode_like(loc)]
    codes = [loc for loc in locations if loc and is_postcode_like(loc)]
    ordered = names + codes

    return ordered or [""]


def pay_info(low, high):
    values = []

    for value in (low, high):
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue

        if number > 0:
            values.append(number)

    if not values:
        return None, ""

    top = max(values)
    bottom = min(values)

    if top <= 100:
        if bottom == top:
            return top, f"{POUND}{top:.2f}/hr"

        return top, f"{POUND}{bottom:.2f}-{POUND}{top:.2f}/hr"

    hourly = top / HOURS_PER_YEAR

    if bottom == top:
        return hourly, f"{POUND}{top:,.0f}/yr (about {POUND}{hourly:.2f}/hr)"

    return hourly, (
        f"{POUND}{bottom:,.0f}-{POUND}{top:,.0f}/yr "
        f"(up to about {POUND}{hourly:.2f}/hr)"
    )


def jooble_pay(text):
    text = (text or "").strip()

    if not text:
        return None, ""

    low = text.lower()
    pattern = r"(\d[\d,]*(?:\.\d+)?)\s*(k\b)?"

    if "\u00a3" in low:
        scope = " ".join(
            part for part in re.findall(r"\u00a3\s*[\d,.]+\s*k?\b", low)
        )
    else:
        scope = low

    numbers = []

    for amount, thousand in re.findall(pattern, scope):
        try:
            value = float(amount.replace(",", ""))
        except ValueError:
            continue

        if thousand:
            value *= 1000

        if value > 0:
            numbers.append(value)

    if not numbers:
        return None, text

    top = max(numbers)

    if "hour" in low or "/hr" in low or "ph" in re.findall(r"\b\w+\b", low):
        hourly = top
    elif (
        "year" in low
        or "annum" in low
        or "annual" in low
        or re.search(r"\bp\.?a\b", low)
    ):
        hourly = top / HOURS_PER_YEAR
    elif "month" in low:
        hourly = top * 12 / HOURS_PER_YEAR
    elif "week" in low:
        hourly = top * 52 / HOURS_PER_YEAR
    elif "day" in low:
        hourly = top * 260 / HOURS_PER_YEAR
    else:
        hourly = top if top <= 100 else top / HOURS_PER_YEAR

    return hourly, text


def parse_date(value):
    if not value:
        return ""

    value = str(value).strip()

    try:
        return datetime.strptime(value, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        pass

    match = re.match(r"\d{4}-\d{2}-\d{2}", value)

    if match:
        return match.group(0)

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d")
    except ValueError:
        return ""


def too_old(job, max_days):
    if not max_days or not job.get("posted_at"):
        return False

    try:
        posted = datetime.strptime(job["posted_at"][:10], "%Y-%m-%d")
    except ValueError:
        return False

    return posted < datetime.now() - timedelta(days=int(max_days))


def job_text(job):
    return " ".join(
        str(job.get(field, ""))
        for field in (
            "title",
            "description",
            "summary",
            "requirements",
            "category",
        )
    ).lower()


def mentions_18_plus(text):
    return any(
        re.search(pattern, text) for pattern in UNDER_18_BLOCK_PATTERNS
    )


def suitability_score(job, age=17):
    text = job_text(job)
    score = 0

    if "apprenticeship" in text or "apprentice" in text:
        score += 45

    if "traineeship" in text:
        score += 35

    if "entry level" in text or "entry-level" in text:
        score += 25

    if "no experience" in text or "no previous experience" in text:
        score += 20

    if "school leaver" in text:
        score += 20

    if "junior" in text:
        score += 15

    if "part time" in text or "part-time" in text:
        score += 10

    if "weekend" in text or "after school" in text:
        score += 10

    if re.search(r"\b16\+", text) or re.search(r"\b17\+", text):
        score += 15

    if age < 18 and mentions_18_plus(text):
        score -= 200

    if any(re.search(pattern, text) for pattern in STRONG_BLOCK_PATTERNS):
        score -= 100

    return score


def is_suitable_for_age(job, age=17):
    text = job_text(job)

    if age < 18 and mentions_18_plus(text):
        return False

    if any(re.search(pattern, text) for pattern in STRONG_BLOCK_PATTERNS):
        return False

    return True


def normalise(source, raw, search):
    url = (
        raw.get("jobUrl")
        or raw.get("redirect_url")
        or raw.get("url")
        or raw.get("link")
        or raw.get("absolute_url")
    )

    if not url:
        return None

    hourly, salary_text = pay_info(
        raw.get("minimumSalary"),
        raw.get("maximumSalary"),
    )

    if not salary_text and raw.get("salary_text"):
        hourly = raw.get("hourly_guess")
        salary_text = raw["salary_text"]

    location = (
        raw.get("locationName")
        or raw.get("location_name")
        or raw.get("location")
        or ""
    )

    if isinstance(location, dict):
        location = location.get("name", "")

    title = raw.get("jobTitle") or raw.get("title") or "Untitled job"

    job = {
        "source": source,
        "external_id": str(
            raw.get("jobId")
            or raw.get("id")
            or raw.get("job_id")
            or url
        ),
        "title": title,
        "company": (
            raw.get("employerName")
            or raw.get("company_name")
            or raw.get("company")
            or ""
        ),
        "location": location,
        "salary": salary_text,
        "hourly": hourly,
        "contract_type": (
            raw.get("contractTime")
            or raw.get("contract_type")
            or ""
        ),
        "remote": 1 if "remote" in f"{location} {title}".lower() else 0,
        "posted_at": parse_date(
            raw.get("date")
            or raw.get("created")
            or raw.get("updated_at")
            or raw.get("posted")
        ),
        "description": (
            raw.get("jobDescription")
            or raw.get("description")
            or raw.get("summary")
            or raw.get("content")
            or ""
        ),
        "url": url,
        "search_id": search["id"],
        "age": search.get("age", 17),
    }

    job["suitability_score"] = suitability_score(
        job,
        search.get("age", 17),
    )
    job["suitable"] = 1 if is_suitable_for_age(
        job,
        search.get("age", 17),
    ) else 0

    return job


async def collect_reed(search):
    if not REED_API_KEY:
        return []

    locations = await resolve_locations(search.get("location", ""))
    raw_results = []

    for location in locations:
        params = {
            "keywords": search["keywords"],
            "resultsToTake": 50,
        }

        if location:
            params["locationName"] = location

            if search.get("radius_miles"):
                params["distanceFromLocation"] = search["radius_miles"]

        if search.get("part_time_only"):
            params["partTime"] = "true"

        try:
            data = await fetch_json(
                "https://www.reed.co.uk/api/1.0/search",
                params=params,
                auth=(REED_API_KEY, ""),
            )
        except Exception as exc:
            note_error("Reed", exc)
            continue

        raw_results = data.get("results", [])

        if raw_results:
            break

    jobs = []

    for raw in raw_results:
        job = normalise("Reed", raw, search)

        if job:
            jobs.append(job)

    return jobs


def today_utc():
    return datetime.now(timezone.utc).date().isoformat()


def load_jooble_state():
    try:
        state = json.loads(JOOBLE_STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        state = {}

    state.setdefault("total_calls", 0)
    state.setdefault("last", {})
    state.setdefault("day", today_utc())
    state.setdefault("day_calls", 0)

    if state["day"] != today_utc():
        state["day"] = today_utc()
        state["day_calls"] = 0

    return state


def save_jooble_state(state):
    JOOBLE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    JOOBLE_STATE_FILE.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8",
    )


def count_jooble_call(state):
    state["total_calls"] += 1
    state["day_calls"] += 1


def jooble_status():
    state = load_jooble_state()

    return {
        "configured": bool(JOOBLE_API_KEY),
        "base_url": JOOBLE_BASE_URL,
        "min_interval_hours": JOOBLE_MIN_INTERVAL_HOURS,
        "max_calls_per_day": JOOBLE_MAX_CALLS_PER_DAY,
        "calls_today": state["day_calls"],
        "total_calls": state["total_calls"],
        "last_calls": state["last"],
        "last_attempt": JOOBLE_LAST,
    }


def jooble_due(state, search_key):
    last = state.get("last", {}).get(search_key)

    if not last or JOOBLE_MIN_INTERVAL_HOURS <= 0:
        return True

    try:
        last_time = datetime.fromisoformat(last)
    except ValueError:
        return True

    return datetime.now(timezone.utc) - last_time >= timedelta(
        hours=JOOBLE_MIN_INTERVAL_HOURS
    )


def jooble_radius(miles):
    try:
        km = float(miles) * 1.609
    except (TypeError, ValueError):
        return None

    return str(min(JOOBLE_RADIUS_KM, key=lambda value: abs(value - km)))


def strip_tags(text):
    text = re.sub(r"<[^>]+>", "", str(text or ""))
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", text).strip()


async def collect_jooble(search):
    if not JOOBLE_API_KEY:
        return []

    state = load_jooble_state()
    search_key = (
        f"{search['keywords']}|{search.get('location', '')}"
    ).lower()

    if not jooble_due(state, search_key):
        JOOBLE_LAST.clear()
        JOOBLE_LAST.update({"skipped": "waiting for interval"})
        return []

    resolved = await resolve_locations(search.get("location", ""))
    locations = jooble_location_order(resolved)
    url = f"{JOOBLE_BASE_URL.rstrip('/')}/{JOOBLE_API_KEY}"
    raw_results = []
    tried = []

    for location in locations[:JOOBLE_MAX_ATTEMPTS]:
        if state["day_calls"] >= JOOBLE_MAX_CALLS_PER_DAY:
            note_error("Jooble", "daily call cap reached")
            break

        payload = {
            "keywords": search["keywords"],
            "page": "1",
        }

        if location:
            payload["location"] = location

            radius = jooble_radius(search.get("radius_miles"))

            if radius is not None:
                payload["radius"] = radius

        try:
            count_jooble_call(state)

            try:
                data = await post_json(url, payload)
            except httpx.HTTPStatusError as exc:
                if (
                    exc.response.status_code == 400
                    and "radius" in payload
                    and state["day_calls"] < JOOBLE_MAX_CALLS_PER_DAY
                ):
                    payload.pop("radius")
                    count_jooble_call(state)
                    data = await post_json(url, payload)
                else:
                    raise
        except Exception as exc:
            note_error("Jooble", exc)
            break

        found = data.get("jobs", [])
        tried.append({"location": location, "jobs": len(found)})

        if found:
            raw_results = found
            break

    JOOBLE_LAST.clear()
    JOOBLE_LAST.update({"tried": tried})

    if raw_results:
        state["last"][search_key] = datetime.now(timezone.utc).isoformat()

    save_jooble_state(state)

    jobs = []

    for raw in raw_results:
        hourly, salary_text = jooble_pay(raw.get("salary"))

        job = normalise(
            "Jooble",
            {
                "id": raw.get("id"),
                "title": strip_tags(raw.get("title")),
                "company_name": strip_tags(raw.get("company")),
                "location": strip_tags(raw.get("location")),
                "url": raw.get("link"),
                "description": strip_tags(raw.get("snippet")),
                "contract_type": raw.get("type") or "",
                "updated_at": raw.get("updated"),
                "salary_text": salary_text,
                "hourly_guess": hourly,
            },
            search,
        )

        if job:
            jobs.append(job)

    return jobs


async def collect_employer_feeds(search):
    results = []

    for feed_url in EMPLOYER_FEEDS:
        try:
            data = await fetch_json(feed_url)

            if isinstance(data, dict):
                raw_jobs = data.get("jobs", [])
            elif isinstance(data, list):
                raw_jobs = data
            else:
                raw_jobs = []

            for raw in raw_jobs:
                title = str(raw.get("title", "")).lower()
                keywords = search["keywords"].lower().split()

                if keywords and not any(
                    keyword in title for keyword in keywords
                ):
                    continue

                job = normalise(
                    "Employer feed",
                    {
                        "id": raw.get("id"),
                        "title": raw.get("title"),
                        "company_name": raw.get("company_name")
                        or feed_url.split("/")[2],
                        "location": (
                            raw.get("location", {}).get("name", "")
                            if isinstance(raw.get("location"), dict)
                            else raw.get("location", "")
                        ),
                        "url": raw.get("absolute_url") or raw.get("url"),
                        "content": raw.get("content", ""),
                        "updated_at": raw.get("updated_at")
                        or raw.get("published_at"),
                    },
                    search,
                )

                if job:
                    results.append(job)

        except Exception as exc:
            note_error("Employer feed", exc)
            continue

    return results


def dedupe_key(job):
    title = re.sub(r"\W+", " ", job.get("title", "").lower()).strip()
    company = re.sub(r"\W+", " ", job.get("company", "").lower()).strip()

    if not title or not company:
        return None

    return f"{title}|{company}"


async def collect_all(search):
    search = dict(search)
    results = []

    collectors = (
        ("Reed", collect_reed),
        ("Jooble", collect_jooble),
        ("Employer feed", collect_employer_feeds),
    )

    for name, collector in collectors:
        try:
            found = await collector(search)
            results.extend(found)
            STATS[name] = {
                "last_count": len(found),
                "at": datetime.now().isoformat(timespec="seconds"),
            }
        except Exception as exc:
            note_error(name, exc)
            STATS[name] = {
                "last_count": 0,
                "at": datetime.now().isoformat(timespec="seconds"),
            }
            continue

    min_hourly = float(search.get("min_hourly") or 0)

    if min_hourly:
        results = [
            job for job in results
            if job["hourly"] is None or job["hourly"] >= min_hourly
        ]

    results = [
        job for job in results
        if not too_old(job, search.get("max_age_days"))
    ]

    if search.get("apprenticeships_only"):
        results = [
            job for job in results
            if "apprentice" in job["title"].lower()
            or "apprenticeship" in job["description"].lower()
        ]

    if search.get("no_experience_only"):
        results = [
            job for job in results
            if re.search(
                r"no experience|entry level|entry-level|school leaver|traineeship",
                job_text(job),
            )
        ]

    by_url = {}

    for job in results:
        if job and job.get("url") and job["url"] not in by_url:
            by_url[job["url"]] = job

    unique = []
    seen = set()

    for job in by_url.values():
        key = dedupe_key(job)

        if key and key in seen:
            continue

        if key:
            seen.add(key)

        unique.append(job)

    return unique