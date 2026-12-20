import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

DATA_DIR = os.getenv("DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "mangaflow.db")


def get_db_path() -> str:
    data_dir = os.getenv("DATA_DIR", DATA_DIR)
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "mangaflow.db")


@contextmanager
def get_conn():
    conn = sqlite3.connect(get_db_path(), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=10000;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                is_admin INTEGER DEFAULT 0,
                api_token TEXT,
                extension_enabled INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chapter_history (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                manga_id TEXT NOT NULL,
                chapter REAL NOT NULL,
                detected_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (manga_id) REFERENCES user_library(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_chapter_history_manga
                ON chapter_history(user_id, manga_id, detected_at);

            CREATE TABLE IF NOT EXISTS discover_cache (
                user_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS read_events (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                manga_id TEXT,
                event_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_read_events_user_type
                ON read_events(user_id, event_type, created_at);

            CREATE TABLE IF NOT EXISTS user_library (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                manga_title TEXT NOT NULL,
                manga_url TEXT NOT NULL,
                cover_image_url TEXT,
                current_chapter REAL DEFAULT 1,
                latest_chapter REAL DEFAULT 0,
                total_chapters INTEGER,
                has_new_chapter INTEGER DEFAULT 0,
                new_chapter_url TEXT,
                reading_status TEXT DEFAULT 'reading',
                is_favorite INTEGER DEFAULT 0,
                auto_check_enabled INTEGER DEFAULT 0,
                enrichment_status TEXT,
                tags TEXT DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_user_library_user_id
                ON user_library(user_id);

            CREATE TABLE IF NOT EXISTS tracked_providers (
                domain TEXT PRIMARY KEY,
                tracking_status TEXT NOT NULL DEFAULT 'Automated',
                last_outage_error TEXT,
                last_outage_time TEXT,
                last_checked TEXT,
                soft_404_detected INTEGER DEFAULT 0,
                manually_unsupported INTEGER DEFAULT 0
            );
            """
        )
        # Safe migration for existing databases
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "is_admin" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0")
        if "api_token" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN api_token TEXT")
        if "extension_enabled" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN extension_enabled INTEGER DEFAULT 0")
        if "max_syncs_per_day" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN max_syncs_per_day INTEGER DEFAULT 0")
        if "schedule_enabled" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN schedule_enabled INTEGER DEFAULT 0")
        if "allowed_days" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN allowed_days TEXT DEFAULT '[\"Monday\",\"Tuesday\",\"Wednesday\",\"Thursday\",\"Friday\",\"Saturday\",\"Sunday\"]'")
        if "allowed_start_time" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN allowed_start_time TEXT DEFAULT '00:00'")
        if "allowed_end_time" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN allowed_end_time TEXT DEFAULT '23:59'")
        if "blocked_domains" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN blocked_domains TEXT DEFAULT '[]'")

        lib_cols = [r["name"] for r in conn.execute("PRAGMA table_info(user_library)").fetchall()]
        if "release_day" not in lib_cols:
            conn.execute("ALTER TABLE user_library ADD COLUMN release_day TEXT")
        if "read_count" not in lib_cols:
            conn.execute("ALTER TABLE user_library ADD COLUMN read_count INTEGER DEFAULT 0")
        if "last_read_at" not in lib_cols:
            conn.execute("ALTER TABLE user_library ADD COLUMN last_read_at TEXT")
        if "is_restricted" not in lib_cols:
            conn.execute("ALTER TABLE user_library ADD COLUMN is_restricted INTEGER DEFAULT 0")

        # Ensure at least the earliest account is an admin if users exist
        admin_count = conn.execute("SELECT COUNT(*) AS c FROM users WHERE is_admin = 1").fetchone()["c"]
        if admin_count == 0:
            first_user = conn.execute(
                "SELECT id FROM users ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if first_user:
                conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (first_user["id"],))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def serialize_manga(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["has_new_chapter"] = bool(d.get("has_new_chapter"))
    d["is_favorite"] = bool(d.get("is_favorite"))
    d["auto_check_enabled"] = bool(d.get("auto_check_enabled"))
    d["is_restricted"] = bool(d.get("is_restricted"))
    d["read_count"] = int(d.get("read_count") or 0)
    raw_tags = d.get("tags")
    if isinstance(raw_tags, str):
        try:
            parsed = json.loads(raw_tags)
            d["tags"] = parsed if isinstance(parsed, list) else []
        except Exception:
            d["tags"] = []
    elif isinstance(raw_tags, list):
        d["tags"] = raw_tags
    else:
        d["tags"] = []
    return d


def serialize_provider(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["soft_404_detected"] = bool(d.get("soft_404_detected"))
    d["manually_unsupported"] = bool(d.get("manually_unsupported"))
    return d


# ==========================================
# USER QUERIES
# ==========================================

def _serialize_user(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["is_admin"] = bool(d.get("is_admin"))
    d["extension_enabled"] = bool(d.get("extension_enabled"))
    d["schedule_enabled"] = bool(d.get("schedule_enabled"))
    d["max_syncs_per_day"] = int(d.get("max_syncs_per_day") or 0)
    d["allowed_start_time"] = d.get("allowed_start_time") or "00:00"
    d["allowed_end_time"] = d.get("allowed_end_time") or "23:59"
    for jkey, default_val in [
        ("allowed_days", ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]),
        ("blocked_domains", []),
    ]:
        raw = d.get(jkey)
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                d[jkey] = parsed if isinstance(parsed, list) else default_val
            except Exception:
                d[jkey] = default_val
        elif isinstance(raw, list):
            d[jkey] = raw
        else:
            d[jkey] = default_val
    return d


def create_user(username: str, password_hash: str, is_admin: Optional[bool] = None) -> Dict[str, Any]:
    user_id = str(uuid.uuid4())
    created_at = _now_iso()
    with get_conn() as conn:
        if is_admin is None:
            existing = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
            is_admin = existing == 0
        conn.execute(
            "INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, username.strip(), password_hash, 1 if is_admin else 0, created_at),
        )
    return {
        "id": user_id,
        "username": username.strip(),
        "is_admin": bool(is_admin),
        "created_at": created_at,
    }


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
            (username.strip(),),
        ).fetchone()
        return _serialize_user(row) if row else None


def get_user_by_id(user_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _serialize_user(row) if row else None


def count_users() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"]) if row else 0


def list_users_with_stats() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.is_admin, u.created_at,
                   COUNT(l.id) AS manga_count
            FROM users u
            LEFT JOIN user_library l ON l.user_id = u.id
            GROUP BY u.id
            ORDER BY u.created_at ASC
            """
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["is_admin"] = bool(d.get("is_admin"))
            d["manga_count"] = int(d.get("manga_count") or 0)
            result.append(d)
        return result


def update_user_fields(user_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {
        "username",
        "password_hash",
        "is_admin",
        "api_token",
        "extension_enabled",
        "max_syncs_per_day",
        "schedule_enabled",
        "allowed_days",
        "allowed_start_time",
        "allowed_end_time",
        "blocked_domains",
    }
    updates = []
    values = []
    for k, v in fields.items():
        if k not in allowed:
            continue
        if k in ("is_admin", "extension_enabled", "schedule_enabled"):
            v = 1 if v else 0
        elif k == "username":
            v = str(v).strip()
        elif k in ("allowed_days", "blocked_domains"):
            v = json.dumps(v if isinstance(v, list) else [])
        elif k == "max_syncs_per_day":
            v = max(int(v or 0), 0)
        updates.append(f"{k} = ?")
        values.append(v)
    if not updates:
        return get_user_by_id(user_id)
    values.append(user_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _serialize_user(row) if row else None


def get_user_by_api_token(token: str) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE api_token = ?", (token.strip(),)).fetchone()
        return _serialize_user(row) if row else None


def record_chapter_history(user_id: str, manga_id: str, chapter: float) -> None:
    with get_conn() as conn:
        last = conn.execute(
            "SELECT chapter FROM chapter_history WHERE user_id = ? AND manga_id = ? ORDER BY detected_at DESC LIMIT 1",
            (user_id, manga_id),
        ).fetchone()
        if last and float(last["chapter"]) == float(chapter):
            return
        conn.execute(
            "INSERT INTO chapter_history (id, user_id, manga_id, chapter, detected_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), user_id, manga_id, float(chapter), _now_iso()),
        )


def get_chapter_history_for_user(user_id: str) -> Dict[str, List[Dict[str, Any]]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT manga_id, chapter, detected_at FROM chapter_history WHERE user_id = ? ORDER BY detected_at ASC",
            (user_id,),
        ).fetchall()
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(r["manga_id"], []).append(dict(r))
        return grouped


def get_discover_cache(user_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT payload, updated_at FROM discover_cache WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            return None
        try:
            return {"items": json.loads(row["payload"]), "updated_at": row["updated_at"]}
        except Exception:
            return None


def set_discover_cache(user_id: str, items: List[Dict[str, Any]]) -> str:
    now = _now_iso()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO discover_cache (user_id, payload, updated_at) VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
            (user_id, json.dumps(items), now),
        )
    return now


def delete_user(user_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return cur.rowcount > 0


def record_read_event(user_id: str, manga_id: Optional[str], event_type: str = "read") -> None:
    now = _now_iso()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO read_events (id, user_id, manga_id, event_type, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), user_id, manga_id, event_type, now),
        )
        if event_type == "read" and manga_id:
            conn.execute(
                "UPDATE user_library SET read_count = COALESCE(read_count, 0) + 1, last_read_at = ? WHERE id = ? AND user_id = ?",
                (now, manga_id, user_id),
            )


def count_events_today(user_id: str, event_type: str) -> int:
    today_prefix = datetime.now().strftime("%Y-%m-%d")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM read_events WHERE user_id = ? AND event_type = ? AND created_at >= ?",
            (user_id, event_type, today_prefix),
        ).fetchone()
        return int(row["c"]) if row else 0


def list_read_events(user_id: str, event_type: str = "read") -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT manga_id, created_at FROM read_events WHERE user_id = ? AND event_type = ? ORDER BY created_at DESC LIMIT 1000",
            (user_id, event_type),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_user_manga_by_domain(user_id: str, domain: str) -> int:
    domain = domain.strip().lower().removeprefix("www.")
    items = list_user_library(user_id)
    to_delete = []
    for m in items:
        try:
            from urllib.parse import urlparse
            d = urlparse(m.get("manga_url") or "").netloc.lower().removeprefix("www.")
            if d == domain:
                to_delete.append(m["id"])
        except Exception:
            pass
    return bulk_delete_manga(user_id, to_delete) if to_delete else 0


def get_setting(key: str) -> Optional[str]:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


# ==========================================
# LIBRARY QUERIES
# ==========================================

def list_user_library(user_id: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM user_library WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [serialize_manga(r) for r in rows]


def get_manga_by_id(user_id: str, manga_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM user_library WHERE id = ? AND user_id = ?",
            (manga_id, user_id),
        ).fetchone()
        return serialize_manga(row) if row else None


def insert_manga_items(user_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    created = []
    with get_conn() as conn:
        for item in items:
            manga_id = str(uuid.uuid4())
            created_at = _now_iso()
            tags = item.get("tags") or []
            if not isinstance(tags, list):
                tags = []
            tags_json = json.dumps([str(t).strip() for t in tags if str(t).strip()])
            conn.execute(
                """
                INSERT INTO user_library (
                    id, user_id, manga_title, manga_url, cover_image_url,
                    current_chapter, latest_chapter, total_chapters,
                    has_new_chapter, new_chapter_url, reading_status,
                    is_favorite, auto_check_enabled, enrichment_status,
                    tags, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    manga_id,
                    user_id,
                    str(item.get("manga_title", "")).strip(),
                    str(item.get("manga_url", "")).strip(),
                    item.get("cover_image_url") or None,
                    float(item.get("current_chapter") or 1),
                    float(item.get("latest_chapter") or 0),
                    item.get("total_chapters"),
                    1 if item.get("has_new_chapter") else 0,
                    item.get("new_chapter_url") or None,
                    item.get("reading_status") or "reading",
                    1 if item.get("is_favorite") else 0,
                    1 if item.get("auto_check_enabled") else 0,
                    item.get("enrichment_status") or None,
                    tags_json,
                    created_at,
                ),
            )
            created.append(manga_id)
        if not created:
            return []
        placeholders = ",".join("?" for _ in created)
        rows = conn.execute(
            f"SELECT * FROM user_library WHERE id IN ({placeholders})", created
        ).fetchall()
        return [serialize_manga(r) for r in rows]


ALLOWED_UPDATE_FIELDS = {
    "manga_title",
    "manga_url",
    "cover_image_url",
    "current_chapter",
    "latest_chapter",
    "total_chapters",
    "has_new_chapter",
    "new_chapter_url",
    "reading_status",
    "is_favorite",
    "auto_check_enabled",
    "enrichment_status",
    "tags",
    "release_day",
    "read_count",
    "last_read_at",
    "is_restricted",
}


def update_manga(user_id: str, manga_id: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    updates = []
    values = []
    for k, v in fields.items():
        if k not in ALLOWED_UPDATE_FIELDS:
            continue
        if k in ("has_new_chapter", "is_favorite", "auto_check_enabled", "is_restricted"):
            v = 1 if v else 0
        elif k == "tags":
            v = json.dumps(v if isinstance(v, list) else [])
        updates.append(f"{k} = ?")
        values.append(v)

    if not updates:
        return get_manga_by_id(user_id, manga_id)

    values.extend([manga_id, user_id])
    with get_conn() as conn:
        conn.execute(
            f"UPDATE user_library SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            values,
        )
        row = conn.execute(
            "SELECT * FROM user_library WHERE id = ? AND user_id = ?",
            (manga_id, user_id),
        ).fetchone()
        return serialize_manga(row) if row else None


def bulk_update_manga(user_id: str, ids: List[str], fields: Dict[str, Any]) -> int:
    if not ids:
        return 0
    updates = []
    values = []
    for k, v in fields.items():
        if k not in ALLOWED_UPDATE_FIELDS:
            continue
        if k in ("has_new_chapter", "is_favorite", "auto_check_enabled"):
            v = 1 if v else 0
        elif k == "tags":
            v = json.dumps(v if isinstance(v, list) else [])
        updates.append(f"{k} = ?")
        values.append(v)

    if not updates:
        return 0

    placeholders = ",".join("?" for _ in ids)
    values.extend(ids)
    values.append(user_id)
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE user_library SET {', '.join(updates)} WHERE id IN ({placeholders}) AND user_id = ?",
            values,
        )
        return cur.rowcount


def delete_manga(user_id: str, manga_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM user_library WHERE id = ? AND user_id = ?",
            (manga_id, user_id),
        )
        return cur.rowcount > 0


def bulk_delete_manga(user_id: str, ids: List[str]) -> int:
    if not ids:
        return 0
    placeholders = ",".join("?" for _ in ids)
    with get_conn() as conn:
        cur = conn.execute(
            f"DELETE FROM user_library WHERE id IN ({placeholders}) AND user_id = ?",
            [*ids, user_id],
        )
        return cur.rowcount


# ==========================================
# PROVIDER QUERIES
# ==========================================

def list_providers() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tracked_providers ORDER BY tracking_status ASC, domain ASC"
        ).fetchall()
        return [serialize_provider(r) for r in rows]


def get_provider(domain: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tracked_providers WHERE domain = ?", (domain,)
        ).fetchone()
        return serialize_provider(row) if row else None


def get_unsupported_domains() -> List[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT domain FROM tracked_providers WHERE tracking_status = 'Unsupported' OR manually_unsupported = 1"
        ).fetchall()
        return [r["domain"] for r in rows]


def get_manually_unsupported_domains() -> List[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT domain FROM tracked_providers WHERE manually_unsupported = 1"
        ).fetchall()
        return [r["domain"] for r in rows]


def upsert_provider(domain: str, tracking_status: str) -> None:
    now = _now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tracked_providers (domain, tracking_status, last_checked)
            VALUES (?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                tracking_status = excluded.tracking_status,
                last_checked = excluded.last_checked
            """,
            (domain, tracking_status, now),
        )


def update_provider(domain: str, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {
        "tracking_status",
        "last_outage_error",
        "last_outage_time",
        "last_checked",
        "soft_404_detected",
        "manually_unsupported",
    }
    updates = []
    values = []
    for k, v in fields.items():
        if k not in allowed:
            continue
        if k in ("soft_404_detected", "manually_unsupported"):
            v = 1 if v else 0
        updates.append(f"{k} = ?")
        values.append(v)
    if not updates:
        return get_provider(domain)
    values.append(domain)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE tracked_providers SET {', '.join(updates)} WHERE domain = ?",
            values,
        )
        row = conn.execute(
            "SELECT * FROM tracked_providers WHERE domain = ?", (domain,)
        ).fetchone()
        return serialize_provider(row) if row else None
