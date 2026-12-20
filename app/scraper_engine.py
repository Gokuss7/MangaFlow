import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

from . import database

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 10
MAX_HEAD_BYTES = 16384
PER_DOMAIN_MIN_DELAY = 0.35


def _get_proxies() -> Dict[str, str]:
    proxies: Dict[str, str] = {}
    db_proxy = (database.get_setting("http_proxy") or "").strip()
    http_proxy = db_proxy or os.getenv("HTTP_PROXY", "").strip()
    https_proxy = db_proxy or os.getenv("HTTPS_PROXY", "").strip() or http_proxy
    if http_proxy:
        proxies["http"] = http_proxy
        proxies["https"] = https_proxy
    return proxies


def is_fractional_check_enabled() -> bool:
    val = database.get_setting("check_fractional_chapters")
    if val is None:
        return False
    return val.strip().lower() in ("1", "true", "yes", "on")


def _build_session(proxies: Dict[str, str]) -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(HEADERS)
    if proxies:
        session.proxies.update(proxies)
    return session


def extract_url_components(url: str):
    """
    Extracts (prefix, chapter_float, suffix) from common manga chapter URL patterns:
    1. /chapter/<ch>/<page> (e.g. demonicscans.org .../chapter/1/1 -> increments <ch>, keeps /1)
    2. /...-<ch>-manga-chapter/ or -<ch>-chapter/ (mid-slug chapter number)
    3. Terminal chapter number: /chapter-108/ OR /108.html OR /c112 OR /ch-108.php
    """
    # Pattern 1: /chapter/<ch>/<sub_id_or_page> (e.g. demonicscans.org)
    m_sub = re.search(r"(/chapter/)(\d+(?:\.\d+)?)(/\d+/?)$", url, re.IGNORECASE)
    if m_sub:
        prefix = url[: m_sub.start(2)]
        float_val = float(m_sub.group(2))
        suffix = m_sub.group(3)
        return prefix, float_val, suffix

    # Pattern 2: -<ch>-manga-chapter/ or -<ch>-chapter/ (e.g. secondliferanker.com)
    m_mid = re.search(r"(\d+(?:\.\d+)?)(-(?:manga-)?chapter/?)$", url, re.IGNORECASE)
    if m_mid:
        prefix = url[: m_mid.start(1)]
        float_val = float(m_mid.group(1))
        suffix = m_mid.group(2)
        return prefix, float_val, suffix

    # Pattern 3: Standard terminal chapter number
    match = re.search(
        r"(\d+(?:[\.\-]\d+)?)(/?(?:index\.html|\.html|\.php)?/?)$",
        url,
        re.IGNORECASE,
    )
    if not match:
        return None, None, None

    raw_num_str = match.group(1)
    suffix = match.group(2)
    prefix = url[: match.start(1)]
    float_val = float(raw_num_str.replace("-", "."))
    return prefix, float_val, suffix


def construct_url(prefix: str, number: float, suffix: str) -> str:
    num_str = str(int(number)) if number.is_integer() else str(number)
    return f"{prefix}{num_str}{suffix}"


def build_candidate_urls(prefix: str, number: float, suffix: str) -> List[str]:
    """
    Returns the primary predicted URL followed by lightweight format-drift fallbacks:
    - Zero-padded single digits (e.g., 7 -> 07)
    - Inserted 'chapter-' when the saved URL uses a bare '-<num>/' format
      (e.g., ...-dragon-tamer-6/ -> ...-dragon-tamer-chapter-07/)
    Keeps standard '/chapter-100' URLs at 1 single request for speed.
    """
    is_int = number.is_integer()
    num_str = str(int(number)) if is_int else str(number)
    padded = f"{int(number):02d}" if (is_int and 0 < int(number) < 10) else None

    candidates: List[str] = [f"{prefix}{num_str}{suffix}"]
    if padded and padded != num_str:
        candidates.append(f"{prefix}{padded}{suffix}")

    # Handle sites that drift from bare '-6/' to '-chapter-7/' or '-chapter-07/'
    lower_p = prefix.lower()
    if lower_p.endswith("-") and not re.search(r"(?:chapter|ch|ep)[-_]?$", lower_p):
        candidates.append(f"{prefix}chapter-{num_str}{suffix}")
        if padded and padded != num_str:
            candidates.append(f"{prefix}chapter-{padded}{suffix}")

    return candidates


def _read_partial_body(response, max_bytes: int = MAX_HEAD_BYTES) -> bytes:
    chunks = []
    total = 0
    for chunk in response.iter_content(chunk_size=4096):
        if not chunk:
            continue
        chunks.append(chunk)
        total += len(chunk)
        if total >= max_bytes:
            break
    return b"".join(chunks)[:max_bytes]


def validate_chapter_content(partial_bytes: bytes, resp_headers, expected_chapter: float):
    """
    Validates that an HTTP 200 response actually contains the expected chapter
    and is not a soft 404 (index page served with 200 status), using only the
    first 16KB streamed from the response.
    """
    try:
        partial_body = partial_bytes.decode("utf-8", errors="ignore").lower()
    except Exception:
        return True, "Could not read body, assuming valid"

    chapter_str = (
        str(int(expected_chapter))
        if expected_chapter == int(expected_chapter)
        else str(expected_chapter)
    )

    # STAGE 1: Canonical / OG:URL Check
    canonical_match = re.search(
        r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\'>]*)["\']',
        partial_body,
    ) or re.search(
        r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\'>]*)["\']',
        partial_body,
    )
    if canonical_match:
        canonical_url = canonical_match.group(1)
        if chapter_str in canonical_url:
            return True, "Canonical URL contains chapter number"
        return False, f"Canonical URL '{canonical_url}' does not contain chapter {chapter_str}"

    # STAGE 2: Title Tag Check
    title_match = re.search(r"<title>(.*?)</title>", partial_body)
    if title_match:
        title_text = title_match.group(1)
        if re.search(rf"(?:chapter|ch\.?|ep\.?)\s*{re.escape(chapter_str)}", title_text, re.IGNORECASE):
            return True, "Title contains chapter reference"
        if chapter_str in title_text:
            return True, "Title contains chapter number"
        return False, f"Title '{title_text[:80]}' does not contain chapter {chapter_str}"

    # STAGE 3: Content-Length Heuristic
    content_length = resp_headers.get("Content-Length")
    if content_length:
        try:
            if int(content_length) < 15000:
                return False, f"Suspiciously small page ({content_length} bytes)"
        except ValueError:
            pass
    elif len(partial_bytes) < 4096:
        return False, f"Suspiciously small page ({len(partial_bytes)} bytes)"

    return True, "No metadata found but page size is reasonable"


def ping_chapter(session: requests.Session, target_url: str, expected_chapter: Optional[float] = None):
    """
    Returns (is_healthy, found, error_str, resolved_url).
    Handles legitimate 301/302 slug-rename redirects (e.g., /old-slug/chapter-295 ->
    /new-slug/chapter-295) as long as the final URL still points to expected_chapter.
    """
    try:
        with session.get(
            target_url,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            allow_redirects=True,
            stream=True,
        ) as req:
            status = req.status_code
            final_url = req.url

            if status in (403, 429):
                return False, False, f"HTTP {status} - Cloudflare/Permission Blocked", None
            if status >= 500:
                return False, False, f"HTTP {status} - Provider Server Offline", None
            if status == 404:
                return True, False, None, None

            target_path = target_url.split("://")[-1].rstrip("/")
            final_path = final_url.split("://")[-1].rstrip("/")

            path_ok = target_path == final_path
            if not path_ok and status == 200 and expected_chapter is not None:
                # Allow redirect if the destination URL still ends with the exact expected chapter number
                # (handles providers renaming a manga's URL slug via 301/302 redirect)
                _fp, final_ch, _fs = extract_url_components(final_url)
                if final_ch is not None and float(final_ch) == float(expected_chapter):
                    path_ok = True

            if status == 200 and path_ok:
                if expected_chapter is not None:
                    partial_bytes = _read_partial_body(req, MAX_HEAD_BYTES)
                    is_valid, _reason = validate_chapter_content(partial_bytes, req.headers, expected_chapter)
                    if not is_valid:
                        return True, False, None, None
                return True, True, None, final_url

            return True, False, None, None
    except requests.exceptions.Timeout:
        return False, False, "Connection Timeout (Server Offline)", None
    except requests.exceptions.ConnectionError:
        return False, False, "DNS/Connection Error (Server Offline)", None
    except Exception as e:
        return False, False, f"Unknown Error: {str(e)[:40]}", None


def run_sync_for_user(
    user_id: str,
    progress_cb: Optional[Callable[[int, int, int, str], None]] = None,
) -> Dict[str, int]:
    """
    Runs the optimized chapter prediction & health check engine for a single user's library.
    Uses HTTP connection pooling, 16KB streaming validation, per-domain rate limiting,
    and smart base chapter calculation.
    """
    cache_lock = threading.Lock()
    domain_cache: Dict[str, str] = {}
    outage_cache: Dict[str, str] = {}
    dead_domains = set(database.get_manually_unsupported_domains())

    # Per-domain concurrency lock & pacing timestamps (protects home NAS IP)
    domain_locks: Dict[str, threading.Lock] = {}
    domain_last_hit: Dict[str, float] = {}

    proxies = _get_proxies()
    check_fractional = is_fractional_check_enabled()
    session = _build_session(proxies)

    def _get_domain_lock(domain: str) -> threading.Lock:
        with cache_lock:
            if domain not in domain_locks:
                domain_locks[domain] = threading.Lock()
            return domain_locks[domain]

    def _pace_domain(domain: str) -> None:
        last = domain_last_hit.get(domain, 0.0)
        elapsed = time.monotonic() - last
        if elapsed < PER_DOMAIN_MIN_DELAY:
            time.sleep(PER_DOMAIN_MIN_DELAY - elapsed)
        domain_last_hit[domain] = time.monotonic()

    try:
        all_entries = database.list_user_library(user_id)
        tracked_entries = [e for e in all_entries if e.get("auto_check_enabled")]

        # Group by manga_url, skipping entries that already have an unread NEW chapter waiting
        manga_groups: Dict[str, List[dict]] = {}
        for entry in tracked_entries:
            url = (entry.get("manga_url") or "").strip()
            if not url:
                continue
            cur_ch = float(entry.get("current_chapter") or 0)
            lat_ch = float(entry.get("latest_chapter") or 0)
            if entry.get("has_new_chapter") or lat_ch > cur_ch:
                continue
            manga_groups.setdefault(url, []).append(entry)

        total_groups = len(manga_groups)
        completed_count = 0
        new_chapters_found = 0

        if progress_cb:
            progress_cb(0, total_groups, 0, "Starting chapter sync...")

        if total_groups == 0:
            if progress_cb:
                progress_cb(0, 0, 0, "No auto-tracked manga to sync.")
            return {"checked": 0, "new_chapters": 0}

        def log_provider(domain: str, status: str):
            with cache_lock:
                if domain in domain_cache and domain_cache[domain] in ("Automated", "Unsupported"):
                    return
            existing = database.get_provider(domain)
            if existing:
                if existing.get("manually_unsupported"):
                    with cache_lock:
                        domain_cache[domain] = "Unsupported"
                    return
                existing_status = existing.get("tracking_status")
                if existing_status == "Automated" and status == "Manual":
                    with cache_lock:
                        domain_cache[domain] = "Automated"
                    return
                if existing_status == "Unsupported" and status == "Automated":
                    status = "Unsupported"
            database.upsert_provider(domain, status)
            with cache_lock:
                domain_cache[domain] = status

        def mark_outage(domain: str, error_string: str):
            with cache_lock:
                dead_domains.add(domain)
                if outage_cache.get(domain) == "offline":
                    return
                # Mark immediately inside lock so concurrent threads never duplicate the homepage check
                outage_cache[domain] = "offline"

            is_unsupported = False
            try:
                with session.get(
                    f"https://{domain}",
                    timeout=(CONNECT_TIMEOUT, 8),
                    stream=True,
                ) as req:
                    status = req.status_code
                if status in (403, 429):
                    is_unsupported = True
                    error_string = (
                        f"UNSUPPORTED (HTTP {status}): Anti-bot protection blocks the engine. "
                        "Please switch to another manga provider to track this series."
                    )
            except requests.exceptions.ConnectionError:
                is_unsupported = True
                error_string = (
                    "UNSUPPORTED (DNS/Connection Error): Domain is unreachable or dead. "
                    "Please switch to another manga provider."
                )
            except Exception:
                is_unsupported = False

            update_data = {
                "last_outage_error": error_string,
                "last_outage_time": datetime.now(timezone.utc).isoformat(),
                "last_checked": datetime.now(timezone.utc).isoformat(),
            }
            if is_unsupported:
                update_data["tracking_status"] = "Unsupported"

            database.upsert_provider(domain, update_data.get("tracking_status", "Automated"))
            database.update_provider(domain, update_data)

        def heal_outage(domain: str):
            with cache_lock:
                if outage_cache.get(domain) == "online":
                    return

            existing = database.get_provider(domain)
            if existing:
                if existing.get("manually_unsupported"):
                    with cache_lock:
                        outage_cache[domain] = "offline"
                    return
                if existing.get("last_outage_error") is not None or existing.get("tracking_status") == "Unsupported":
                    database.update_provider(
                        domain,
                        {
                            "last_outage_error": None,
                            "last_outage_time": None,
                            "tracking_status": "Automated",
                            "last_checked": datetime.now(timezone.utc).isoformat(),
                        },
                    )
            with cache_lock:
                outage_cache[domain] = "online"

        def process_group(base_url: str, entries: List[dict]) -> int:
            parsed_uri = urlparse(base_url)
            domain = parsed_uri.netloc.replace("www.", "")
            if not domain:
                return 0

            with cache_lock:
                if domain in dead_domains:
                    return 0

            prefix, base_chapter, suffix = extract_url_components(base_url)
            if prefix is None:
                log_provider(domain, "Manual")
                return 0

            log_provider(domain, "Automated")

            d_lock = _get_domain_lock(domain)
            final_chapter_found = None
            final_url_found = None

            with d_lock:
                with cache_lock:
                    if domain in dead_domains:
                        return 0

                _pace_domain(domain)
                pred_ch1 = base_chapter + 1
                candidates_1 = build_candidate_urls(prefix, pred_ch1, suffix)
                found_chapter = False
                resolved_url_1 = None

                for idx, cand_url in enumerate(candidates_1):
                    if idx > 0:
                        _pace_domain(domain)
                    is_healthy, found, err_str, resolved = ping_chapter(session, cand_url, pred_ch1)
                    if not is_healthy:
                        mark_outage(domain, err_str or "Provider error")
                        return 0
                    heal_outage(domain)
                    if found:
                        found_chapter = True
                        resolved_url_1 = resolved or cand_url
                        break

                if found_chapter:
                    final_chapter_found, final_url_found = pred_ch1, resolved_url_1
                elif check_fractional:
                    _pace_domain(domain)
                    pred_ch_half = base_chapter + 0.5
                    url_half = construct_url(prefix, pred_ch_half, suffix)
                    h2, f2, e2, resolved_url_half = ping_chapter(session, url_half, pred_ch_half)
                    if not h2:
                        mark_outage(domain, e2 or "Provider error")
                        return 0
                    if f2:
                        final_chapter_found, final_url_found = pred_ch_half, (resolved_url_half or url_half)

            found_for_group = 0
            if final_chapter_found is not None:
                for entry in entries:
                    cur_ch = float(entry.get("current_chapter") or base_chapter)
                    if final_chapter_found > cur_ch:
                        database.update_manga(
                            user_id,
                            entry["id"],
                            {
                                "latest_chapter": final_chapter_found,
                                "new_chapter_url": final_url_found,
                                "has_new_chapter": True,
                            },
                        )
                        database.record_chapter_history(user_id, entry["id"], final_chapter_found)
                        found_for_group += 1

            return found_for_group

        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = {
                executor.submit(process_group, url, entries): url
                for url, entries in manga_groups.items()
            }
            for future in as_completed(futures):
                try:
                    new_chapters_found += future.result()
                except Exception:
                    pass
                completed_count += 1
                if progress_cb:
                    progress_cb(
                        completed_count,
                        total_groups,
                        new_chapters_found,
                        f"Syncing {completed_count} / {total_groups}...",
                    )

        return {"checked": total_groups, "new_chapters": new_chapters_found}
    finally:
        session.close()
