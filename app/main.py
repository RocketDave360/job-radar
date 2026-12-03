from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import geo
from .database import db, init_db
from .collectors import collect_all, jooble_status, STATS, ERRORS

scheduler = AsyncIOScheduler()

SORT_OPTIONS = ["best", "pay_high", "pay_low", "distance", "newest"]

SUPERMARKETS = [
    {
        "name": "Tesco",
        "url": "https://www.tesco.com/careers",
    },
    {
        "name": "Asda",
        "url": "https://www.asda.jobs/",
    },
    {
        "name": "Aldi",
        "url": "https://www.aldirecruitment.co.uk/",
    },
    {
        "name": "Lidl",
        "url": "https://careers.lidl.co.uk/",
    },
    {
        "name": "Sainsbury's",
        "url": "https://www.sainsburys.jobs/",
    },
]


class SearchIn(BaseModel):
    keywords: str
    location: str = ""
    radius_miles: int = 25
    min_hourly: float = 0
    remote_only: bool = False
    part_time_only: bool = False
    apprenticeships_only: bool = False
    no_experience_only: bool = False
    max_age_days: int = 14
    age: int = 17


def site_name(url):
    host = urlparse(url or "").netloc.lower()

    if host.startswith("www."):
        host = host[4:]

    return host


async def refresh_all():
    now = datetime.now(timezone.utc).isoformat()

    with db() as conn:
        searches = conn.execute(
            "SELECT * FROM searches WHERE enabled = 1"
        ).fetchall()

    for row in searches:
        search = dict(row)
        jobs = await collect_all(search)

        try:
            places = [search.get("location", "")]
            places.extend(job.get("location", "") for job in jobs)
            await geo.geocode_many(places)
        except Exception:
            pass

        with db() as conn:
            for job in jobs:
                conn.execute(
                    """
                    INSERT INTO jobs
                    (
                        source, external_id, title, company, location,
                        salary, contract_type, remote, posted_at,
                        description, url, search_id, age,
                        suitability_score, suitable, hourly_rate, last_seen
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, external_id) DO UPDATE SET
                        title = excluded.title,
                        company = excluded.company,
                        location = excluded.location,
                        salary = excluded.salary,
                        contract_type = excluded.contract_type,
                        remote = excluded.remote,
                        posted_at = excluded.posted_at,
                        description = excluded.description,
                        age = excluded.age,
                        suitability_score = excluded.suitability_score,
                        suitable = excluded.suitable,
                        hourly_rate = excluded.hourly_rate,
                        last_seen = excluded.last_seen
                    """,
                    (
                        job["source"],
                        job["external_id"],
                        job["title"],
                        job["company"],
                        job["location"],
                        job["salary"],
                        job["contract_type"],
                        job["remote"],
                        job["posted_at"],
                        job["description"],
                        job["url"],
                        job["search_id"],
                        job["age"],
                        job["suitability_score"],
                        job["suitable"],
                        job["hourly"],
                        now,
                    ),
                )


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler.add_job(
        refresh_all,
        "interval",
        hours=1,
        id="refresh_jobs",
    )
    scheduler.start()

    yield

    scheduler.shutdown()


app = FastAPI(title="17+ Job Radar", lifespan=lifespan)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/")
def dashboard():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/supermarkets")
def list_supermarkets():
    return SUPERMARKETS


@app.get("/api/debug")
def debug():
    with db() as conn:
        by_source = conn.execute(
            """
            SELECT source, COUNT(*) AS total, SUM(suitable) AS suitable
            FROM jobs
            GROUP BY source
            """
        ).fetchall()
        searches = conn.execute(
            "SELECT id, keywords, location, enabled FROM searches"
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

    return {
        "total_jobs": total,
        "jobs_by_source": [
            {
                "source": row["source"],
                "total": row["total"],
                "suitable": row["suitable"] or 0,
            }
            for row in by_source
        ],
        "searches": [dict(row) for row in searches],
        "last_collector_run": STATS,
        "last_errors": ERRORS,
        "jooble": jooble_status(),
        "geocache_entries": geo.cache_size(),
    }


@app.post("/api/searches")
def create_search(search: SearchIn):
    with db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO searches
            (
                keywords, location, radius_miles, min_hourly,
                remote_only, part_time_only, apprenticeships_only,
                no_experience_only, max_age_days, age
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                search.keywords,
                search.location,
                search.radius_miles,
                search.min_hourly,
                int(search.remote_only),
                int(search.part_time_only),
                int(search.apprenticeships_only),
                int(search.no_experience_only),
                search.max_age_days,
                search.age,
            ),
        )

        return {"id": cursor.lastrowid}


@app.get("/api/searches")
def list_searches():
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM searches ORDER BY created_at DESC"
        ).fetchall()

    return [dict(row) for row in rows]


@app.delete("/api/searches/{search_id}")
def delete_search(search_id: int):
    with db() as conn:
        conn.execute(
            "DELETE FROM searches WHERE id = ?",
            (search_id,),
        )
        conn.execute(
            "DELETE FROM jobs WHERE search_id = ?",
            (search_id,),
        )

    return {"ok": True}


def number_key(value, descending):
    if value is None:
        return (1, 0)

    return (0, -value if descending else value)


@app.get("/api/jobs")
def list_jobs(
    search_id: int | None = None,
    q: str = "",
    suitable_only: bool = True,
    remote_only: bool = False,
    sort: str = "best",
    limit: int = 200,
):
    if sort not in SORT_OPTIONS:
        sort = "best"

    sql = "SELECT * FROM jobs WHERE hidden = 0"
    args = []

    if suitable_only:
        sql += " AND suitable = 1"

    if search_id:
        sql += " AND search_id = ?"
        args.append(search_id)

    if q:
        sql += " AND (title LIKE ? OR company LIKE ? OR description LIKE ?)"
        args.extend([f"%{q}%"] * 3)

    if remote_only:
        sql += " AND remote = 1"

    sql += """
        ORDER BY
            suitability_score DESC,
            datetime(posted_at) DESC,
            first_seen DESC
    """

    with db() as conn:
        rows = conn.execute(sql, args).fetchall()
        origins = {
            row["id"]: row["location"]
            for row in conn.execute(
                "SELECT id, location FROM searches"
            ).fetchall()
        }

    jobs = []

    for row in rows:
        job = dict(row)
        site = site_name(job.get("url"))
        job["site"] = site
        job["distance_miles"] = geo.distance_miles(
            origins.get(job.get("search_id"), ""),
            job.get("location", ""),
        )

        if site:
            job["source"] = f"{job['source']} \u00b7 {site}"

        jobs.append(job)

    if sort == "pay_high":
        jobs.sort(key=lambda j: number_key(j.get("hourly_rate"), True))
    elif sort == "pay_low":
        jobs.sort(key=lambda j: number_key(j.get("hourly_rate"), False))
    elif sort == "distance":
        jobs.sort(key=lambda j: number_key(j.get("distance_miles"), False))
    elif sort == "newest":
        jobs.sort(key=lambda j: j.get("posted_at") or "", reverse=True)

    return jobs[:limit]


@app.post("/api/jobs/{job_id}/shortlist")
def shortlist(job_id: int):
    with db() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET shortlisted = 1 - shortlisted
            WHERE id = ?
            """,
            (job_id,),
        )

    return {"ok": True}


@app.post("/api/jobs/{job_id}/applied")
def applied(job_id: int):
    with db() as conn:
        conn.execute(
            "UPDATE jobs SET applied = 1 WHERE id = ?",
            (job_id,),
        )

    return {"ok": True}


@app.post("/api/jobs/{job_id}/hide")
def hide(job_id: int):
    with db() as conn:
        conn.execute(
            "UPDATE jobs SET hidden = 1 WHERE id = ?",
            (job_id,),
        )

    return {"ok": True}


@app.post("/api/refresh")
async def refresh_now():
    await refresh_all()
    return {"ok": True}


app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static",
)