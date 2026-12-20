import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, covers, database, discover_engine, enricher_engine, scraper_engine

STATIC_DIR = Path(__file__).resolve().parent / "static"

# In-memory per-user job state
_jobs_lock = threading.Lock()
_user_jobs: Dict[str, Dict[str, Any]] = {}

# Simple in-memory rate limiter for login/register (max 15 attempts per 60s per IP)
_rate_lock = threading.Lock()
_auth_attempts: Dict[str, List[float]] = defaultdict(list)
AUTH_RATE_LIMIT = 15
AUTH_RATE_WINDOW = 60.0


def _check_auth_rate_limit(request: Request) -> None:
    client_ip = (
        request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.monotonic()
    with _rate_lock:
        recent = [t for t in _auth_attempts[client_ip] if now - t < AUTH_RATE_WINDOW]
        if len(recent) >= AUTH_RATE_LIMIT:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many authentication attempts. Please wait a minute and try again.",
            )
        recent.append(now)
        _auth_attempts[client_ip] = recent


def _get_user_job_state(user_id: str) -> Dict[str, Any]:
    with _jobs_lock:
        if user_id not in _user_jobs:
            _user_jobs[user_id] = {
                "sync": {
                    "running": False,
                    "done": 0,
                    "total": 0,
                    "found": 0,
                    "message": "",
                    "last_run": None,
                },
                "enrich": {
                    "running": False,
                    "done": 0,
                    "total": 0,
                    "matched": 0,
                    "no_match": 0,
                    "message": "",
                    "last_run": None,
                },
            }
        return _user_jobs[user_id]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    database.init_db()
    yield


app = FastAPI(title="MangaFlow Local", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-MangaFlow-Token"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ==========================================
# PYDANTIC MODELS
# ==========================================

class AuthPayload(BaseModel):
    username: str
    password: str


class BulkUpdatePayload(BaseModel):
    ids: List[str]
    fields: Dict[str, Any]


class BulkDeletePayload(BaseModel):
    ids: List[str]


class ProviderTogglePayload(BaseModel):
    manually_unsupported: bool


class AdminCreateUserPayload(BaseModel):
    username: str
    password: str
    is_admin: bool = False


class AdminUpdateUserPayload(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    is_admin: Optional[bool] = None


class AdminSettingsPayload(BaseModel):
    allow_registration: Optional[bool] = None
    http_proxy: Optional[str] = None
    check_fractional_chapters: Optional[bool] = None


class DomainSwapPayload(BaseModel):
    old_domain: str
    new_domain: str
    reset_status: bool = True


class ExtensionSettingsPayload(BaseModel):
    enabled: Optional[bool] = None
    regenerate_token: bool = False


class ExtensionTrackPayload(BaseModel):
    url: str
    title: Optional[str] = ""


class DiscoverAddPayload(BaseModel):
    title: str
    mal_url: str
    cover_url: Optional[str] = None


class AdminUserControlsPayload(BaseModel):
    max_syncs_per_day: Optional[int] = None
    schedule_enabled: Optional[bool] = None
    allowed_days: Optional[List[str]] = None
    allowed_start_time: Optional[str] = None
    allowed_end_time: Optional[str] = None
    blocked_domains: Optional[List[str]] = None


class AdminMangaRestrictPayload(BaseModel):
    is_restricted: bool


# ==========================================
# PAGE ROUTES
# ==========================================

@app.get("/")
def serve_library(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login")
def serve_login(request: Request):
    user = auth.get_optional_user(request)
    if user:
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/health")
@app.get("/supported-providers")
def serve_health(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "health.html")


@app.get("/admin")
def serve_admin(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if not user.get("is_admin"):
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/admin/user/{target_user_id}")
def serve_admin_user(target_user_id: str, request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if not user.get("is_admin"):
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(STATIC_DIR / "admin_user.html")


@app.get("/stats")
def serve_stats(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "stats.html")


@app.get("/discover")
def serve_discover(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "discover.html")


@app.get("/calendar")
def serve_calendar(request: Request):
    user = auth.get_optional_user(request)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    return FileResponse(STATIC_DIR / "calendar.html")


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/covers/{filename}")
def serve_cached_cover(filename: str):
    safe_name = os.path.basename(filename)
    path = os.path.join(covers.get_covers_dir(), safe_name)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Cover not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/healthcheck")
def api_healthcheck():
    return {"status": "ok"}


# ==========================================
# AUTH ROUTES
# ==========================================

def _set_session_cookie(response: Response, user_id: str):
    token = auth.create_session_token(user_id)
    secure_cookie = os.getenv("COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes")
    response.set_cookie(
        key=auth.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=secure_cookie,
        max_age=auth.SESSION_MAX_AGE,
        path="/",
    )


def _check_user_schedule(user: dict) -> tuple[bool, str]:
    if user.get("is_admin") or not user.get("schedule_enabled"):
        return True, ""
    now_local = datetime.now()
    today_name = WEEKDAYS[now_local.weekday()]
    allowed_days = user.get("allowed_days") or WEEKDAYS
    start_str = user.get("allowed_start_time") or "00:00"
    end_str = user.get("allowed_end_time") or "23:59"
    now_hm = now_local.strftime("%H:%M")

    if today_name not in allowed_days:
        return False, f"Reading is not allowed on {today_name}. Allowed days: {', '.join(allowed_days)} ({start_str} to {end_str})."
    if not (start_str <= now_hm <= end_str):
        return False, f"Reading is only allowed between {start_str} and {end_str} (current server time: {now_hm})."
    return True, ""


def _is_domain_blocked_for_user(user: dict, url: str) -> bool:
    if user.get("is_admin"):
        return False
    blocked = [d.strip().lower().removeprefix("www.") for d in (user.get("blocked_domains") or []) if d.strip()]
    if not blocked:
        return False
    try:
        dom = urlparse(url).netloc.lower().removeprefix("www.")
        return dom in blocked
    except Exception:
        return False


@app.get("/api/auth/me")
def api_auth_me(request: Request):
    user = auth.get_optional_user(request)
    schedule_ok, schedule_msg = _check_user_schedule(user) if user else (True, "")
    return {
        "authenticated": user is not None,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "is_admin": bool(user.get("is_admin")),
            "schedule_blocked": not schedule_ok,
            "schedule_message": schedule_msg,
        } if user else None,
        "allow_registration": auth.is_registration_allowed() or database.count_users() == 0,
    }


@app.post("/api/auth/register")
def api_register(payload: AuthPayload, request: Request, response: Response):
    _check_auth_rate_limit(request)
    # Always allow registration if no users exist yet (first-time setup)
    if not auth.is_registration_allowed() and database.count_users() > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New account registration is disabled by the server administrator.",
        )

    username = payload.username.strip()
    if len(username) < 2 or len(username) > 64:
        raise HTTPException(status_code=400, detail="Username must be between 2 and 64 characters.")
    if len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="Password must be at least 4 characters.")

    if database.get_user_by_username(username):
        raise HTTPException(status_code=409, detail="That username is already registered.")

    pw_hash = auth.hash_password(payload.password)
    user = database.create_user(username, pw_hash)
    _set_session_cookie(response, user["id"])
    return {"ok": True, "user": {"id": user["id"], "username": user["username"]}}


@app.post("/api/auth/login")
def api_login(payload: AuthPayload, request: Request, response: Response):
    _check_auth_rate_limit(request)
    username = payload.username.strip()
    user = database.get_user_by_username(username)
    if not user or not auth.verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    _set_session_cookie(response, user["id"])
    return {"ok": True, "user": {"id": user["id"], "username": user["username"]}}


@app.post("/api/auth/logout")
def api_logout(response: Response):
    response.delete_cookie(key=auth.COOKIE_NAME, path="/")
    return {"ok": True}


# ==========================================
# LIBRARY ROUTES
# ==========================================

@app.get("/api/library")
def api_get_library(user: dict = Depends(auth.require_user)):
    ok, msg = _check_user_schedule(user)
    if not ok:
        raise HTTPException(status_code=403, detail=msg)
    items = database.list_user_library(user["id"])
    if not user.get("is_admin"):
        items = [
            m
            for m in items
            if not m.get("is_restricted") and not _is_domain_blocked_for_user(user, m.get("manga_url") or "")
        ]
    unsupported = database.get_unsupported_domains()
    return {"items": items, "unsupported_domains": unsupported}


def _normalize_series_url(url: str) -> str:
    clean = re.sub(r"/chapter[-_]?\d+(?:\.\d+)?.*$", "", url.strip().lower(), flags=re.IGNORECASE)
    clean = re.sub(r"/ch[-_]?\d+(?:\.\d+)?.*$", "", clean, flags=re.IGNORECASE)
    return clean.rstrip("/")


def _cache_cover_async(user_id: str, manga_id: str, cover_url: Optional[str]) -> None:
    if not cover_url or covers.is_local_cover(cover_url):
        return

    def _job():
        local_path = covers.cache_cover_image(manga_id, cover_url)
        if local_path:
            database.update_manga(user_id, manga_id, {"cover_image_url": local_path})

    threading.Thread(target=_job, daemon=True).start()


@app.post("/api/library")
def api_create_library_items(payload: Any = Body(...), user: dict = Depends(auth.require_user)):
    ok, msg = _check_user_schedule(user)
    if not ok:
        raise HTTPException(status_code=403, detail=msg)
    is_bulk = False
    if isinstance(payload, dict) and "items" in payload:
        items = payload["items"]
        is_bulk = True
    elif isinstance(payload, list):
        items = payload
        is_bulk = True
    elif isinstance(payload, dict):
        items = [payload]
    else:
        raise HTTPException(status_code=400, detail="Invalid payload format.")

    valid_items = [
        it
        for it in items
        if isinstance(it, dict) and (it.get("manga_title") or "").strip() and (it.get("manga_url") or "").strip()
    ]
    if not valid_items:
        raise HTTPException(status_code=400, detail="At least one manga with title and URL is required.")

    if not user.get("is_admin"):
        allowed_items = [it for it in valid_items if not _is_domain_blocked_for_user(user, str(it.get("manga_url") or ""))]
        if not is_bulk and not allowed_items:
            raise HTTPException(status_code=403, detail="This provider domain is restricted by the administrator.")
        valid_items = allowed_items

    skipped_duplicates = 0
    if is_bulk:
        existing = database.list_user_library(user["id"])
        seen_titles = {e["manga_title"].strip().lower() for e in existing if e.get("manga_title")}
        seen_urls = {_normalize_series_url(e["manga_url"]) for e in existing if e.get("manga_url")}
        filtered = []
        for it in valid_items:
            t_key = str(it["manga_title"]).strip().lower()
            u_key = _normalize_series_url(str(it["manga_url"]))
            if t_key in seen_titles or (u_key and u_key in seen_urls):
                skipped_duplicates += 1
                continue
            seen_titles.add(t_key)
            if u_key:
                seen_urls.add(u_key)
            filtered.append(it)
        valid_items = filtered

    created = database.insert_manga_items(user["id"], valid_items) if valid_items else []
    if not is_bulk and len(created) == 1:
        _cache_cover_async(user["id"], created[0]["id"], created[0].get("cover_image_url"))
    return {"items": created, "count": len(created), "skipped_duplicates": skipped_duplicates}


@app.patch("/api/library/{manga_id}")
def api_update_manga(manga_id: str, fields: Dict[str, Any], user: dict = Depends(auth.require_user)):
    updated = database.update_manga(user["id"], manga_id, fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Manga not found.")
    if "current_chapter" in fields and fields["current_chapter"] is not None:
        try:
            database.record_chapter_history(user["id"], manga_id, float(fields["current_chapter"]))
        except Exception:
            pass
    if "cover_image_url" in fields and fields["cover_image_url"]:
        _cache_cover_async(user["id"], manga_id, fields["cover_image_url"])
    return {"item": updated}


@app.delete("/api/library/{manga_id}")
def api_delete_manga(manga_id: str, user: dict = Depends(auth.require_user)):
    deleted = database.delete_manga(user["id"], manga_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Manga not found.")
    covers.delete_cached_cover(manga_id)
    return {"ok": True}


@app.post("/api/library/bulk-update")
def api_bulk_update(payload: BulkUpdatePayload, user: dict = Depends(auth.require_user)):
    count = database.bulk_update_manga(user["id"], payload.ids, payload.fields)
    return {"ok": True, "updated": count}


@app.post("/api/library/bulk-delete")
def api_bulk_delete(payload: BulkDeletePayload, user: dict = Depends(auth.require_user)):
    count = database.bulk_delete_manga(user["id"], payload.ids)
    for mid in payload.ids:
        covers.delete_cached_cover(mid)
    return {"ok": True, "deleted": count}


@app.post("/api/library/{manga_id}/read")
def api_record_read(manga_id: str, user: dict = Depends(auth.require_user)):
    manga = database.get_manga_by_id(user["id"], manga_id)
    if not manga:
        raise HTTPException(status_code=404, detail="Manga not found.")
    database.record_read_event(user["id"], manga_id, "read")
    return {"ok": True}


def _compute_stats_for_user(user_id: str) -> Dict[str, Any]:
    items = database.list_user_library(user_id)
    providers_map = {p["domain"]: p["tracking_status"] for p in database.list_providers()}
    read_events = database.list_read_events(user_id, "read")

    status_counts = {"reading": 0, "completed": 0, "plan_to_read": 0, "hiatus": 0}
    tag_counter: Counter = Counter()
    domain_counter: Counter = Counter()
    weekday_reads = {d: 0 for d in WEEKDAYS}
    total_chapters = 0.0
    favorites = 0
    auto_tracked = 0
    new_chapters = 0
    cached_covers = 0
    missing_covers = 0
    restricted_count = 0

    for ev in read_events:
        try:
            dt = datetime.fromisoformat(ev["created_at"].replace("Z", "+00:00"))
            weekday_reads[WEEKDAYS[dt.weekday()]] += 1
        except Exception:
            pass

    for m in items:
        st = m.get("reading_status") or "reading"
        status_counts[st] = status_counts.get(st, 0) + 1
        ch = float(m.get("current_chapter") or 0)
        total_chapters += ch
        if m.get("is_favorite"):
            favorites += 1
        if m.get("is_restricted"):
            restricted_count += 1
        if m.get("auto_check_enabled"):
            auto_tracked += 1
            if float(m.get("latest_chapter") or 0) > ch:
                new_chapters += 1
        cov = m.get("cover_image_url") or ""
        if not cov:
            missing_covers += 1
        elif covers.is_local_cover(cov):
            cached_covers += 1
        for t in m.get("tags") or []:
            tag_counter[t] += 1
        try:
            dom = urlparse(m.get("manga_url") or "").netloc.replace("www.", "")
            if dom:
                domain_counter[dom] += 1
        except Exception:
            pass

    top_series = sorted(items, key=lambda x: float(x.get("current_chapter") or 0), reverse=True)[:8]
    most_read = sorted(
        [m for m in items if int(m.get("read_count") or 0) > 0],
        key=lambda x: int(x.get("read_count") or 0),
        reverse=True,
    )[:8]
    recently_read = sorted(
        [m for m in items if m.get("last_read_at")],
        key=lambda x: x.get("last_read_at") or "",
        reverse=True,
    )[:8]

    total_series = len(items)
    est_hours = round((total_chapters * 4.0) / 60.0, 1)  # ~4 minutes per chapter
    avg_chapters = round(total_chapters / total_series, 1) if total_series else 0.0
    completion_rate = round((status_counts["completed"] / total_series) * 100, 1) if total_series else 0.0

    return {
        "total_series": total_series,
        "total_chapters": round(total_chapters, 1),
        "est_reading_hours": est_hours,
        "avg_chapters_per_series": avg_chapters,
        "completion_rate": completion_rate,
        "favorites": favorites,
        "auto_tracked": auto_tracked,
        "new_chapters": new_chapters,
        "cached_covers": cached_covers,
        "missing_covers": missing_covers,
        "restricted_count": restricted_count,
        "syncs_today": database.count_events_today(user_id, "sync"),
        "status_counts": status_counts,
        "reads_by_weekday": weekday_reads,
        "top_tags": [{"tag": k, "count": v} for k, v in tag_counter.most_common(12)],
        "top_providers": [
            {"domain": k, "count": v, "status": providers_map.get(k, "Unknown")}
            for k, v in domain_counter.most_common(12)
        ],
        "longest_series": [
            {"title": m["manga_title"], "chapter": m["current_chapter"], "status": m.get("reading_status") or "reading"}
            for m in top_series
        ],
        "most_read": [
            {"title": m["manga_title"], "read_count": int(m.get("read_count") or 0), "chapter": m["current_chapter"]}
            for m in most_read
        ],
        "recently_read": [
            {"title": m["manga_title"], "last_read_at": m.get("last_read_at"), "chapter": m["current_chapter"]}
            for m in recently_read
        ],
    }


@app.get("/api/stats")
def api_get_stats(user: dict = Depends(auth.require_user)):
    return _compute_stats_for_user(user["id"])


# ==========================================
# PROVIDER HEALTH ROUTES
# ==========================================

@app.get("/api/providers")
def api_list_providers(_user: dict = Depends(auth.require_user)):
    return {"providers": database.list_providers()}


@app.patch("/api/providers/{domain:path}")
def api_toggle_provider(domain: str, payload: ProviderTogglePayload, _user: dict = Depends(auth.require_user)):
    existing = database.get_provider(domain)
    if not existing:
        raise HTTPException(status_code=404, detail="Provider not found.")
    fields: Dict[str, Any] = {
        "manually_unsupported": payload.manually_unsupported,
        "last_checked": datetime.now(timezone.utc).isoformat(),
    }
    if payload.manually_unsupported:
        fields["tracking_status"] = "Unsupported"
        fields["last_outage_error"] = "Manually marked as Unsupported from Engine Health Dashboard."
        fields["last_outage_time"] = datetime.now(timezone.utc).isoformat()
    else:
        fields["tracking_status"] = "Automated"
        fields["last_outage_error"] = None
        fields["last_outage_time"] = None
    updated = database.update_provider(domain, fields)
    return {"provider": updated}


# ==========================================
# MANUAL ENGINE ROUTES (SYNC & COVER ENRICH)
# ==========================================

@app.get("/api/engine/status")
def api_engine_status(user: dict = Depends(auth.require_user)):
    state = _get_user_job_state(user["id"])
    with _jobs_lock:
        return {
            "sync": dict(state["sync"]),
            "enrich": dict(state["enrich"]),
        }


@app.post("/api/engine/sync")
def api_start_sync(user: dict = Depends(auth.require_user)):
    ok, msg = _check_user_schedule(user)
    if not ok:
        raise HTTPException(status_code=403, detail=msg)
    max_syncs = int(user.get("max_syncs_per_day") or 0)
    if not user.get("is_admin") and max_syncs > 0:
        used_today = database.count_events_today(user["id"], "sync")
        if used_today >= max_syncs:
            raise HTTPException(
                status_code=429,
                detail=f"Daily sync limit reached ({used_today}/{max_syncs} today).",
            )
    user_id = user["id"]
    state = _get_user_job_state(user_id)
    with _jobs_lock:
        if state["sync"]["running"]:
            return {"started": False, "message": "Chapter sync is already running.", "sync": dict(state["sync"])}
        state["sync"].update(
            {"running": True, "done": 0, "total": 0, "found": 0, "message": "Starting chapter sync..."}
        )
    database.record_read_event(user_id, None, "sync")

    def _worker():
        def _progress(done: int, total: int, found: int, msg: str):
            with _jobs_lock:
                state["sync"].update({"done": done, "total": total, "found": found, "message": msg})

        try:
            result = scraper_engine.run_sync_for_user(user_id, progress_cb=_progress)
            checked = result["checked"]
            found = result["new_chapters"]
            if checked == 0:
                final_msg = "No auto-tracked manga to sync."
            elif found == 0:
                final_msg = f"Checked {checked} series. No new chapters yet."
            else:
                final_msg = f"Checked {checked} series. Found {found} new chapter(s)!"
            with _jobs_lock:
                state["sync"].update(
                    {
                        "running": False,
                        "done": checked,
                        "total": checked,
                        "found": found,
                        "message": final_msg,
                        "last_run": datetime.now(timezone.utc).isoformat(),
                    }
                )
        except Exception as e:
            with _jobs_lock:
                state["sync"].update(
                    {
                        "running": False,
                        "message": f"Sync error: {str(e)[:120]}",
                        "last_run": datetime.now(timezone.utc).isoformat(),
                    }
                )

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": "Chapter sync started."}


@app.post("/api/engine/enrich")
def api_start_enrich(user: dict = Depends(auth.require_user)):
    user_id = user["id"]
    state = _get_user_job_state(user_id)
    with _jobs_lock:
        if state["enrich"]["running"]:
            return {"started": False, "message": "Cover lookup is already running.", "enrich": dict(state["enrich"])}
        state["enrich"].update(
            {
                "running": True,
                "done": 0,
                "total": 0,
                "matched": 0,
                "no_match": 0,
                "message": "Starting cover lookup...",
            }
        )

    def _worker():
        def _progress(done: int, total: int, matched: int, no_match: int, msg: str):
            with _jobs_lock:
                state["enrich"].update(
                    {"done": done, "total": total, "matched": matched, "no_match": no_match, "message": msg}
                )

        try:
            result = enricher_engine.run_enricher_for_user(user_id, progress_cb=_progress)
            checked = result["checked"]
            matched = result["matched"]
            no_match = result["no_match"]
            if checked == 0:
                final_msg = "All manga covers are already up to date."
            else:
                final_msg = f"Covers complete: {matched} matched, {no_match} no match."
            with _jobs_lock:
                state["enrich"].update(
                    {
                        "running": False,
                        "done": checked,
                        "total": checked,
                        "matched": matched,
                        "no_match": no_match,
                        "message": final_msg,
                        "last_run": datetime.now(timezone.utc).isoformat(),
                    }
                )
        except Exception as e:
            with _jobs_lock:
                state["enrich"].update(
                    {
                        "running": False,
                        "message": f"Cover lookup error: {str(e)[:120]}",
                        "last_run": datetime.now(timezone.utc).isoformat(),
                    }
                )

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": "Cover lookup started."}


# ==========================================
# ADMIN ROUTES
# ==========================================

@app.get("/api/admin/users")
def api_admin_list_users(_admin: dict = Depends(auth.require_admin)):
    return {
        "users": database.list_users_with_stats(),
        "allow_registration": auth.is_registration_allowed(),
        "http_proxy": database.get_setting("http_proxy") or "",
        "check_fractional_chapters": scraper_engine.is_fractional_check_enabled(),
    }


@app.post("/api/admin/users")
def api_admin_create_user(payload: AdminCreateUserPayload, _admin: dict = Depends(auth.require_admin)):
    username = payload.username.strip()
    if len(username) < 2 or len(username) > 64:
        raise HTTPException(status_code=400, detail="Username must be between 2 and 64 characters.")
    if len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="Password must be at least 4 characters.")
    if database.get_user_by_username(username):
        raise HTTPException(status_code=409, detail="That username already exists.")
    pw_hash = auth.hash_password(payload.password)
    created = database.create_user(username, pw_hash, is_admin=payload.is_admin)
    return {"ok": True, "user": created}


@app.patch("/api/admin/users/{target_user_id}")
def api_admin_update_user(
    target_user_id: str,
    payload: AdminUpdateUserPayload,
    admin: dict = Depends(auth.require_admin),
):
    target = database.get_user_by_id(target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    fields: Dict[str, Any] = {}
    if payload.username is not None:
        new_name = payload.username.strip()
        if len(new_name) < 2 or len(new_name) > 64:
            raise HTTPException(status_code=400, detail="Username must be between 2 and 64 characters.")
        existing = database.get_user_by_username(new_name)
        if existing and existing["id"] != target_user_id:
            raise HTTPException(status_code=409, detail="That username is already taken.")
        fields["username"] = new_name

    if payload.password is not None and payload.password != "":
        if len(payload.password) < 4:
            raise HTTPException(status_code=400, detail="Password must be at least 4 characters.")
        fields["password_hash"] = auth.hash_password(payload.password)

    if payload.is_admin is not None:
        if target_user_id == admin["id"] and not payload.is_admin:
            raise HTTPException(status_code=400, detail="You cannot remove your own admin privileges.")
        fields["is_admin"] = payload.is_admin

    updated = database.update_user_fields(target_user_id, fields)
    return {
        "ok": True,
        "user": {
            "id": updated["id"],
            "username": updated["username"],
            "is_admin": updated["is_admin"],
            "created_at": updated["created_at"],
        },
    }


@app.delete("/api/admin/users/{target_user_id}")
def api_admin_delete_user(target_user_id: str, admin: dict = Depends(auth.require_admin)):
    if target_user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
    deleted = database.delete_user(target_user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"ok": True}


@app.patch("/api/admin/settings")
def api_admin_update_settings(payload: AdminSettingsPayload, _admin: dict = Depends(auth.require_admin)):
    if payload.allow_registration is not None:
        database.set_setting("allow_registration", "true" if payload.allow_registration else "false")
    if payload.http_proxy is not None:
        database.set_setting("http_proxy", payload.http_proxy.strip())
    if payload.check_fractional_chapters is not None:
        database.set_setting(
            "check_fractional_chapters",
            "true" if payload.check_fractional_chapters else "false",
        )
    return {
        "ok": True,
        "allow_registration": auth.is_registration_allowed(),
        "http_proxy": database.get_setting("http_proxy") or "",
        "check_fractional_chapters": scraper_engine.is_fractional_check_enabled(),
    }


@app.get("/api/admin/backup")
def api_admin_backup(_admin: dict = Depends(auth.require_admin)):
    """Creates a consistent ZIP backup of mangaflow.db and all cached cover images."""
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp:
        snap_path = os.path.join(tmp, "mangaflow.db")
        src = sqlite3.connect(database.get_db_path(), timeout=30.0)
        dst = sqlite3.connect(snap_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap_path, arcname="mangaflow.db")
            covers_dir = covers.get_covers_dir()
            if os.path.isdir(covers_dir):
                for fname in os.listdir(covers_dir):
                    fpath = os.path.join(covers_dir, fname)
                    if os.path.isfile(fpath):
                        zf.write(fpath, arcname=f"covers/{fname}")

    buf.seek(0)
    date_tag = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="mangaflow-backup-{date_tag}.zip"'},
    )


@app.post("/api/admin/restore")
async def api_admin_restore(file: UploadFile = File(...), _admin: dict = Depends(auth.require_admin)):
    """Restores mangaflow.db (and optional covers/) from an uploaded .zip or .db backup."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    with tempfile.TemporaryDirectory() as tmp:
        candidate_db = os.path.join(tmp, "candidate.db")
        extracted_covers = os.path.join(tmp, "covers")
        os.makedirs(extracted_covers, exist_ok=True)

        if zipfile.is_zipfile(io.BytesIO(raw)):
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                names = zf.namelist()
                db_member = next((n for n in names if os.path.basename(n) == "mangaflow.db"), None)
                if not db_member:
                    raise HTTPException(status_code=400, detail="ZIP archive does not contain mangaflow.db.")
                with open(candidate_db, "wb") as f:
                    f.write(zf.read(db_member))
                for n in names:
                    if n.startswith("covers/") and not n.endswith("/"):
                        safe = os.path.basename(n)
                        if safe:
                            with open(os.path.join(extracted_covers, safe), "wb") as cf:
                                cf.write(zf.read(n))
        else:
            with open(candidate_db, "wb") as f:
                f.write(raw)

        # Validate SQLite integrity & required tables
        try:
            check_conn = sqlite3.connect(candidate_db)
            tables = {
                r[0]
                for r in check_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            check_conn.close()
        except Exception:
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid SQLite database.")

        if "users" not in tables or "user_library" not in tables:
            raise HTTPException(status_code=400, detail="Database is missing required MangaFlow tables.")

        # Atomically restore DB using SQLite backup API
        src = sqlite3.connect(candidate_db)
        dst = sqlite3.connect(database.get_db_path(), timeout=30.0)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        # Copy extracted covers if any
        covers_dir = covers.get_covers_dir()
        for fname in os.listdir(extracted_covers):
            shutil.copy2(os.path.join(extracted_covers, fname), os.path.join(covers_dir, fname))

        database.init_db()

    return {"ok": True, "message": "Backup restored successfully."}


# ==========================================
# BULK DOMAIN SWAP ROUTES
# ==========================================

def _clean_domain(raw: str) -> str:
    d = (raw or "").strip().lower()
    if "://" in d:
        d = urlparse(d).netloc
    d = d.split("/")[0].strip()
    if d.startswith("www."):
        d = d[4:]
    return d


def _replace_url_domain(url: str, old_domain: str, new_domain: str) -> Optional[str]:
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        bare = host[4:] if host.startswith("www.") else host
        if bare != old_domain:
            return None
        new_netloc = f"www.{new_domain}" if host.startswith("www.") else new_domain
        return parsed._replace(netloc=new_netloc).geturl()
    except Exception:
        return None


@app.post("/api/providers/swap-domain/preview")
def api_swap_domain_preview(payload: DomainSwapPayload, user: dict = Depends(auth.require_user)):
    old_d = _clean_domain(payload.old_domain)
    new_d = _clean_domain(payload.new_domain)
    if not old_d or not new_d:
        raise HTTPException(status_code=400, detail="Both old domain and new domain are required.")
    if old_d == new_d:
        raise HTTPException(status_code=400, detail="New domain must be different from old domain.")

    items = database.list_user_library(user["id"])
    matches = []
    for m in items:
        replaced = _replace_url_domain(m.get("manga_url") or "", old_d, new_d)
        if replaced:
            matches.append(
                {
                    "id": m["id"],
                    "manga_title": m["manga_title"],
                    "old_url": m["manga_url"],
                    "new_url": replaced,
                }
            )
    return {"old_domain": old_d, "new_domain": new_d, "count": len(matches), "matches": matches}


@app.post("/api/providers/swap-domain")
def api_swap_domain_apply(payload: DomainSwapPayload, user: dict = Depends(auth.require_user)):
    old_d = _clean_domain(payload.old_domain)
    new_d = _clean_domain(payload.new_domain)
    if not old_d or not new_d:
        raise HTTPException(status_code=400, detail="Both old domain and new domain are required.")
    if old_d == new_d:
        raise HTTPException(status_code=400, detail="New domain must be different from old domain.")

    items = database.list_user_library(user["id"])
    updated_count = 0
    for m in items:
        replaced = _replace_url_domain(m.get("manga_url") or "", old_d, new_d)
        if replaced:
            cur_ch = float(m.get("current_chapter") or 1)
            fields: Dict[str, Any] = {"manga_url": replaced}
            if payload.reset_status:
                fields.update(
                    {
                        "latest_chapter": cur_ch,
                        "has_new_chapter": False,
                        "new_chapter_url": None,
                    }
                )
            database.update_manga(user["id"], m["id"], fields)
            updated_count += 1

    if updated_count > 0:
        database.upsert_provider(new_d, "Automated")
        if payload.reset_status:
            database.update_provider(
                new_d,
                {
                    "manually_unsupported": False,
                    "last_outage_error": None,
                    "last_outage_time": None,
                    "tracking_status": "Automated",
                },
            )

    return {"ok": True, "old_domain": old_d, "new_domain": new_d, "updated": updated_count}


# ==========================================
# ZERO-CLICK BROWSER EXTENSION ROUTES
# ==========================================

def _ensure_user_token(user: dict) -> str:
    tok = user.get("api_token")
    if tok:
        return tok
    new_tok = "mf_" + secrets.token_urlsafe(24)
    database.update_user_fields(user["id"], {"api_token": new_tok})
    return new_tok


@app.get("/api/extension/settings")
def api_extension_get(user: dict = Depends(auth.require_user)):
    token = _ensure_user_token(user)
    return {
        "enabled": bool(user.get("extension_enabled")),
        "api_token": token,
    }


@app.patch("/api/extension/settings")
def api_extension_patch(payload: ExtensionSettingsPayload, user: dict = Depends(auth.require_user)):
    fields: Dict[str, Any] = {}
    if payload.enabled is not None:
        fields["extension_enabled"] = payload.enabled
    if payload.regenerate_token or not user.get("api_token"):
        fields["api_token"] = "mf_" + secrets.token_urlsafe(24)
    updated = database.update_user_fields(user["id"], fields)
    return {
        "ok": True,
        "enabled": bool(updated.get("extension_enabled")),
        "api_token": updated.get("api_token"),
    }


@app.get("/api/extension/download")
def api_extension_download(request: Request, origin: Optional[str] = None, user: dict = Depends(auth.require_user)):
    """Generates a ready-to-load MV3 browser extension ZIP pre-configured for this server."""
    token = _ensure_user_token(user)
    server_url = (origin or str(request.base_url)).rstrip("/")

    manifest_json = json.dumps(
        {
            "manifest_version": 3,
            "name": "MangaFlow Auto-Tracker",
            "version": "1.0.0",
            "description": "Silently syncs your manga chapter progress to your self-hosted MangaFlow server.",
            "permissions": ["tabs", "storage"],
            "host_permissions": ["<all_urls>"],
            "background": {"service_worker": "background.js"},
            "action": {"default_popup": "popup.html"},
        },
        indent=2,
    )

    background_js = f"""const DEFAULT_SERVER = {json.dumps(server_url)};
const DEFAULT_TOKEN = {json.dumps(token)};

chrome.runtime.onInstalled.addListener(() => {{
    chrome.storage.local.get(['mfServer', 'mfToken', 'mfPaused'], (res) => {{
        if (!res.mfServer) chrome.storage.local.set({{ mfServer: DEFAULT_SERVER }});
        if (!res.mfToken) chrome.storage.local.set({{ mfToken: DEFAULT_TOKEN }});
        if (typeof res.mfPaused === 'undefined') chrome.storage.local.set({{ mfPaused: false }});
    }});
}});

const lastSentByTab = {{}};

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {{
    if (changeInfo.status !== 'complete' || !tab.url || !tab.url.startsWith('http')) return;
    if (!/(?:chapter|ch|ep)[-_\\/]\\d+/i.test(tab.url)) return;
    if (lastSentByTab[tabId] === tab.url) return;
    lastSentByTab[tabId] = tab.url;

    chrome.storage.local.get(['mfServer', 'mfToken', 'mfPaused'], (cfg) => {{
        if (cfg.mfPaused) return;
        const server = (cfg.mfServer || DEFAULT_SERVER).replace(/\\/+$/, '');
        const tok = cfg.mfToken || DEFAULT_TOKEN;
        if (!server || !tok) return;

        fetch(server + '/api/extension/track', {{
            method: 'POST',
            headers: {{
                'Content-Type': 'application/json',
                'X-MangaFlow-Token': tok
            }},
            body: JSON.stringify({{ url: tab.url, title: tab.title || '' }})
        }}).catch(() => {{}});
    }});
}});
"""

    popup_html = """<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  body { width: 280px; margin: 0; padding: 16px; background: #141414; color: #eee; font-family: 'Segoe UI', system-ui, sans-serif; }
  h3 { margin: 0 0 8px 0; font-size: 16px; }
  h3 span { color: #d35400; }
  p { margin: 0 0 12px 0; font-size: 12px; color: #aaa; line-height: 1.4; }
  label { display: block; font-size: 11px; text-transform: uppercase; color: #888; font-weight: 700; margin-bottom: 4px; }
  input { width: 100%; box-sizing: border-box; padding: 8px; border-radius: 6px; border: 1px solid #333; background: #000; color: #fff; margin-bottom: 10px; font-size: 12px; }
  button { width: 100%; padding: 9px; border: none; border-radius: 6px; font-weight: 700; cursor: pointer; font-size: 12px; margin-bottom: 8px; }
  .save { background: #d35400; color: #fff; }
  .toggle { background: #2c3e50; color: #fff; }
  #msg { font-size: 11px; color: #2ecc71; text-align: center; min-height: 16px; }
</style>
</head>
<body>
  <h3>Manga<span>Flow</span> Auto-Tracker</h3>
  <p>Automatically updates your chapter progress when you read series already in your MangaFlow library.</p>
  <button id="toggleBtn" class="toggle">Loading...</button>
  <label>Server URL</label>
  <input id="server" type="text">
  <label>API Token</label>
  <input id="token" type="password">
  <button id="saveBtn" class="save">Save Settings</button>
  <div id="msg"></div>
  <script src="popup.js"></script>
</body>
</html>
"""

    popup_js = """function renderToggle(paused) {
    const btn = document.getElementById('toggleBtn');
    btn.textContent = paused ? 'Auto-Tracking: PAUSED (Click to Resume)' : 'Auto-Tracking: ACTIVE (Click to Pause)';
    btn.style.background = paused ? '#d63638' : '#27ae60';
}

chrome.storage.local.get(['mfServer', 'mfToken', 'mfPaused'], (cfg) => {
    document.getElementById('server').value = cfg.mfServer || '';
    document.getElementById('token').value = cfg.mfToken || '';
    renderToggle(!!cfg.mfPaused);
});

document.getElementById('toggleBtn').onclick = () => {
    chrome.storage.local.get(['mfPaused'], (cfg) => {
        const next = !cfg.mfPaused;
        chrome.storage.local.set({ mfPaused: next }, () => renderToggle(next));
    });
};

document.getElementById('saveBtn').onclick = () => {
    const mfServer = document.getElementById('server').value.trim().replace(/\\/+$/, '');
    const mfToken = document.getElementById('token').value.trim();
    chrome.storage.local.set({ mfServer, mfToken }, () => {
        document.getElementById('msg').textContent = 'Saved!';
        setTimeout(() => { document.getElementById('msg').textContent = ''; }, 2000);
    });
};
"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mangaflow-extension/manifest.json", manifest_json)
        zf.writestr("mangaflow-extension/background.js", background_js)
        zf.writestr("mangaflow-extension/popup.html", popup_html)
        zf.writestr("mangaflow-extension/popup.js", popup_js)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="mangaflow-extension.zip"'},
    )


@app.post("/api/extension/track")
def api_extension_track(
    payload: ExtensionTrackPayload,
    x_mangaflow_token: Optional[str] = Header(default=None),
):
    if not x_mangaflow_token:
        raise HTTPException(status_code=401, detail="Missing X-MangaFlow-Token header.")
    user = database.get_user_by_api_token(x_mangaflow_token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid API token.")
    if not user.get("extension_enabled"):
        raise HTTPException(status_code=403, detail="Browser extension auto-tracking is turned off for this account.")

    url = (payload.url or "").strip()
    _prefix, chapter_num, _suffix = scraper_engine.extract_url_components(url)
    if chapter_num is None:
        m = re.search(r"(?:chapter|ch|ep)[-_]?(\d+(?:\.\d+)?)", url, re.IGNORECASE)
        chapter_num = float(m.group(1)) if m else None
    if chapter_num is None:
        return {"matched": False, "reason": "No chapter number found in URL."}

    norm_incoming = _normalize_series_url(url)
    items = database.list_user_library(user["id"])
    matched_entry = None
    for item in items:
        if norm_incoming and _normalize_series_url(item.get("manga_url") or "") == norm_incoming:
            matched_entry = item
            break

    if not matched_entry:
        return {"matched": False, "reason": "Series not in library."}

    current_ch = float(matched_entry.get("current_chapter") or 0)
    if chapter_num <= current_ch:
        return {"matched": True, "updated": False, "manga_title": matched_entry["manga_title"], "chapter": current_ch}

    database.update_manga(
        user["id"],
        matched_entry["id"],
        {
            "current_chapter": chapter_num,
            "latest_chapter": chapter_num,
            "manga_url": url,
            "has_new_chapter": False,
            "new_chapter_url": None,
        },
    )
    database.record_chapter_history(user["id"], matched_entry["id"], chapter_num)
    database.record_read_event(user["id"], matched_entry["id"], "read")
    return {
        "matched": True,
        "updated": True,
        "manga_title": matched_entry["manga_title"],
        "chapter": chapter_num,
    }


# ==========================================
# DISCOVER RECOMMENDATIONS ROUTES
# ==========================================

_discover_running: Dict[str, bool] = {}


@app.get("/api/discover")
def api_discover_get(user: dict = Depends(auth.require_user)):
    cached = database.get_discover_cache(user["id"])
    return {
        "running": bool(_discover_running.get(user["id"], False)),
        "items": cached["items"] if cached else [],
        "updated_at": cached["updated_at"] if cached else None,
    }


@app.post("/api/discover/refresh")
def api_discover_refresh(user: dict = Depends(auth.require_user)):
    uid = user["id"]
    if _discover_running.get(uid):
        return {"started": False, "message": "Recommendations are already refreshing."}
    _discover_running[uid] = True

    def _worker():
        try:
            discover_engine.generate_recommendations_for_user(uid)
        finally:
            _discover_running[uid] = False

    threading.Thread(target=_worker, daemon=True).start()
    return {"started": True, "message": "Generating personalized recommendations..."}


@app.post("/api/discover/add")
def api_discover_add(payload: DiscoverAddPayload, user: dict = Depends(auth.require_user)):
    """
    Smart '+ Plan to Read' from Discover:
    Checks all healthy Automated providers from Engine Health using URL patterns
    learned from the user's library. If Chapter 1 is found, adds that working URL.
    Otherwise falls back to the AniList URL and marks anilist.co Unsupported so
    the red 'Unsupported (Find New)' badge guides the user to pick a reading source.
    """
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title is required.")

    found_url, found_domain = discover_engine.find_chapter_one_on_healthy_providers(user["id"], title)
    if found_url:
        target_url = found_url
        auto_track = True
    else:
        target_url = payload.mal_url.strip()
        auto_track = False
        # Ensure the fallback info domain shows the red 'Unsupported (Find New)' badge in Library
        fallback_dom = urlparse(target_url).netloc.replace("www.", "").lower()
        if fallback_dom:
            database.upsert_provider(fallback_dom, "Unsupported")
            database.update_provider(
                fallback_dom,
                {
                    "tracking_status": "Unsupported",
                    "last_outage_error": "Info page placeholder (not a manga reader). Click to swap to a healthy reading provider.",
                },
            )

    created = database.insert_manga_items(
        user["id"],
        [
            {
                "manga_title": title,
                "manga_url": target_url,
                "cover_image_url": payload.cover_url or None,
                "current_chapter": 1,
                "latest_chapter": 1,
                "reading_status": "plan_to_read",
                "auto_check_enabled": auto_track,
            }
        ],
    )
    if created and created[0].get("cover_image_url"):
        _cache_cover_async(user["id"], created[0]["id"], created[0]["cover_image_url"])

    return {
        "ok": True,
        "matched_provider": found_domain,
        "manga_url": target_url,
        "item": created[0] if created else None,
    }


# ==========================================
# RELEASE CADENCE CALENDAR ROUTE
# ==========================================

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@app.get("/api/calendar")
def api_calendar_get(user: dict = Depends(auth.require_user)):
    items = database.list_user_library(user["id"])
    history_map = database.get_chapter_history_for_user(user["id"])
    now = datetime.now(timezone.utc)

    due_soon = []
    upcoming = []
    hiatus = []
    learning = []
    weekly_grid: Dict[str, List[Dict[str, Any]]] = {day: [] for day in WEEKDAYS}

    for m in items:
        if not m.get("auto_check_enabled") and m["id"] not in history_map and not m.get("release_day"):
            continue
        hist = history_map.get(m["id"], [])
        manual_day = m.get("release_day") if m.get("release_day") in WEEKDAYS else None
        base_info = {
            "id": m["id"],
            "manga_title": m["manga_title"],
            "cover_image_url": m.get("cover_image_url"),
            "current_chapter": m.get("current_chapter") or 1,
            "manga_url": m.get("manga_url"),
            "history_count": len(hist),
            "release_day": manual_day,
        }

        if len(hist) < 2:
            last_dt = hist[-1]["detected_at"] if hist else None
            base_info["last_release"] = last_dt
            if manual_day:
                base_info["common_weekday"] = manual_day
                base_info["avg_interval_days"] = 7.0
                base_info["source"] = "Pinned"
                weekly_grid[manual_day].append(base_info)
            else:
                base_info["note"] = (
                    "1 release recorded. Sync 1 more chapter or pin a release day."
                    if len(hist) == 1
                    else "Pin a release day to place on the weekly calendar, or sync chapters to auto-learn."
                )
                learning.append(base_info)
            continue

        dates = []
        for h in hist:
            try:
                dates.append(datetime.fromisoformat(h["detected_at"].replace("Z", "+00:00")))
            except Exception:
                pass
        if len(dates) < 2:
            if manual_day:
                base_info["common_weekday"] = manual_day
                base_info["source"] = "Pinned"
                weekly_grid[manual_day].append(base_info)
            else:
                learning.append(base_info)
            continue

        intervals = []
        for i in range(1, len(dates)):
            diff_days = (dates[i] - dates[i - 1]).total_seconds() / 86400.0
            if diff_days >= 0.5:
                intervals.append(diff_days)

        if not intervals:
            if manual_day:
                base_info["common_weekday"] = manual_day
                base_info["source"] = "Pinned"
                weekly_grid[manual_day].append(base_info)
            else:
                base_info["note"] = "Recent updates were logged on the same day. Waiting for next cycle."
                learning.append(base_info)
            continue

        avg_days = round(sum(intervals) / len(intervals), 1)
        last_dt = dates[-1]
        days_since = (now - last_dt).total_seconds() / 86400.0
        next_dt = last_dt + timedelta(days=avg_days)
        days_until = round((next_dt - now).total_seconds() / 86400.0, 1)

        weekday_counts = Counter(d.weekday() for d in dates)
        common_day = manual_day or WEEKDAYS[weekday_counts.most_common(1)[0][0]]

        base_info.update(
            {
                "avg_interval_days": avg_days,
                "common_weekday": common_day,
                "last_release": last_dt.isoformat(),
                "next_expected": next_dt.isoformat(),
                "days_until": days_until,
                "days_since_last": round(days_since, 1),
                "source": "Pinned" if manual_day else "Auto-Learned",
            }
        )

        if days_since > max(45.0, avg_days * 3.0):
            hiatus.append(base_info)
        else:
            weekly_grid[common_day].append(base_info)
            if days_until <= 7.0:
                due_soon.append(base_info)
            else:
                upcoming.append(base_info)

    due_soon.sort(key=lambda x: x["days_until"])
    upcoming.sort(key=lambda x: x["days_until"])
    hiatus.sort(key=lambda x: x["days_since_last"], reverse=True)

    return {
        "today": WEEKDAYS[now.weekday()],
        "weekly_grid": weekly_grid,
        "due_soon": due_soon,
        "upcoming": upcoming,
        "hiatus": hiatus,
        "learning": learning,
    }


# ==========================================
# ADMIN USER INSPECTOR & PARENTAL CONTROLS
# ==========================================

@app.get("/api/admin/users/{target_user_id}/inspect")
def api_admin_inspect_user(target_user_id: str, _admin: dict = Depends(auth.require_admin)):
    target = database.get_user_by_id(target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    library = database.list_user_library(target_user_id)
    stats = _compute_stats_for_user(target_user_id)
    return {
        "user": {
            "id": target["id"],
            "username": target["username"],
            "is_admin": target["is_admin"],
            "created_at": target["created_at"],
            "max_syncs_per_day": target["max_syncs_per_day"],
            "schedule_enabled": target["schedule_enabled"],
            "allowed_days": target["allowed_days"],
            "allowed_start_time": target["allowed_start_time"],
            "allowed_end_time": target["allowed_end_time"],
            "blocked_domains": target["blocked_domains"],
        },
        "stats": stats,
        "library": library,
    }


@app.patch("/api/admin/users/{target_user_id}/controls")
def api_admin_update_controls(
    target_user_id: str,
    payload: AdminUserControlsPayload,
    _admin: dict = Depends(auth.require_admin),
):
    target = database.get_user_by_id(target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    fields: Dict[str, Any] = {}
    if payload.max_syncs_per_day is not None:
        fields["max_syncs_per_day"] = max(0, int(payload.max_syncs_per_day))
    if payload.schedule_enabled is not None:
        fields["schedule_enabled"] = payload.schedule_enabled
    if payload.allowed_days is not None:
        fields["allowed_days"] = [d for d in payload.allowed_days if d in WEEKDAYS]
    if payload.allowed_start_time is not None:
        fields["allowed_start_time"] = payload.allowed_start_time.strip() or "00:00"
    if payload.allowed_end_time is not None:
        fields["allowed_end_time"] = payload.allowed_end_time.strip() or "23:59"
    if payload.blocked_domains is not None:
        cleaned = []
        for d in payload.blocked_domains:
            cd = _clean_domain(d)
            if cd and cd not in cleaned:
                cleaned.append(cd)
        fields["blocked_domains"] = cleaned
    updated = database.update_user_fields(target_user_id, fields)
    return {"ok": True, "user": {k: updated[k] for k in ("id", "username", "max_syncs_per_day", "schedule_enabled", "allowed_days", "allowed_start_time", "allowed_end_time", "blocked_domains")}}


@app.patch("/api/admin/users/{target_user_id}/manga/{manga_id}")
def api_admin_restrict_manga(
    target_user_id: str,
    manga_id: str,
    payload: AdminMangaRestrictPayload,
    _admin: dict = Depends(auth.require_admin),
):
    updated = database.update_manga(target_user_id, manga_id, {"is_restricted": payload.is_restricted})
    if not updated:
        raise HTTPException(status_code=404, detail="Manga not found.")
    return {"ok": True, "item": updated}


@app.delete("/api/admin/users/{target_user_id}/manga/{manga_id}")
def api_admin_delete_user_manga(
    target_user_id: str,
    manga_id: str,
    _admin: dict = Depends(auth.require_admin),
):
    deleted = database.delete_manga(target_user_id, manga_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Manga not found.")
    covers.delete_cached_cover(manga_id)
    return {"ok": True}


@app.delete("/api/admin/users/{target_user_id}/domain/{domain:path}")
def api_admin_delete_user_domain(
    target_user_id: str,
    domain: str,
    _admin: dict = Depends(auth.require_admin),
):
    cleaned = _clean_domain(domain)
    count = database.delete_user_manga_by_domain(target_user_id, cleaned)
    return {"ok": True, "domain": cleaned, "deleted": count}
