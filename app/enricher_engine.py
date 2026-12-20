import re
import time
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional
from urllib.parse import urlparse

import requests

from . import covers, database

JIKAN_BASE = "https://api.jikan.moe/v4"
MANGADEX_BASE = "https://api.mangadex.org"
CONFIDENCE_THRESHOLD = 0.75
JIKAN_DELAY = 0.6
MANGADEX_DELAY = 0.3
MAX_RETRIES = 2
HEADERS = {"User-Agent": "MangaFlow-Local-Enricher/1.0"}

STOP_WORDS = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "is", "and", "or", "but", "not", "no",
    "my", "i", "me", "we", "he", "she", "it", "was", "were", "be", "been", "am", "are", "has", "had",
    "have", "do", "did", "does", "will", "would", "shall", "should", "can", "could", "may", "might",
    "that", "this", "with", "from", "by", "as", "its", "into", "than", "who", "whom", "after",
    "before", "manga", "manhwa", "manhua", "webtoon", "chapter", "online", "read",
}

PROVIDER_NAMES = [
    "ToonGod", "Top Manhua", "Top Manhwa", "Asura Scans", "Asura Scan",
    "HARIMANGA", "Harimanga", "Manhwa Clan", "MangaClash", "Manga Clash",
    "Flame Comics", "Flame Scans", "Reaper Scans", "Reaper Scan",
    "Zero Scans", "Luminous Scans", "Alpha Scans", "Reset Scans",
    "Drake Scans", "MM Scans", "Leviatan Scans", "Immortal Updates",
    "Void Scans", "MangaBuddy", "MangaDex", "MangaKakalot", "MangaNato",
    "MangaReader", "MangaSee", "MangaPark", "MangaFire", "Manganato",
    "Kunmanga", "KunManga", "ManhuaUS", "Manhuaus", "ReadManga",
    "Read Manga", "Online Free", "Manga Online", "1st Kiss Manga",
    "1stkissmanga", "Zinmanga", "Toonily", "Webtoon", "Tapas",
    "Mangakakalot", "Mangago", "Mangahere", "Mangainn", "Mangaowl",
    "LikeManga", "S2Manga", "Mangagreat", "EndingMaker",
    "English Scans", "Manga Online in High Quality", "MANHWATOP",
    "MANHUAUS.COM", "MANHUAFAST.NET", "Manhuazone",
]


def clean_title(raw_title: str) -> str:
    title = raw_title.strip()
    title = re.sub(r"^(?:Chapter|Ch\.?)\s*\d+(?:\.\d+)?\s*[-\u2013\u2014]\s*", "", title, flags=re.IGNORECASE)
    title = re.sub(r"^Read\s+(?:Online\s+)?", "", title, flags=re.IGNORECASE)
    pp = "|".join(re.escape(p) for p in sorted(PROVIDER_NAMES, key=len, reverse=True))
    title = re.sub(rf"\s*[-\u2013\u2014|]\s*(?:{pp})\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*[-\u2013\u2014]?\s*(?:Chapter|Ch\.?|Episode|Ep\.?)\s*\d+(?:\.\d+)?.*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*\([^)]*\)\s*", " ", title)
    title = re.sub(r"\s+(?:Online|Manga|Manhwa|Manhua|Webtoon|Raw|English|Eng)\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(rf"\s*[-\u2013\u2014]?\s*(?:{pp})\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s*[-\u2013\u2014]+\s*$", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title


def extract_title_from_url(manga_url: str) -> Optional[str]:
    if not manga_url:
        return None
    try:
        path = urlparse(manga_url).path
        path = re.sub(r"/chapter[-_]?\d+.*$", "", path, flags=re.IGNORECASE)
        segments = [s for s in path.split("/") if s and s not in ("manga", "manhwa", "manhua", "webtoon", "read")]
        if not segments:
            return None
        slug = segments[-1]
        slug = re.sub(r"[-_][a-f0-9]{5,}$", "", slug)
        slug = re.sub(r"[-_](manhwa|manga|manhua|webtoon|raw|english)$", "", slug, flags=re.IGNORECASE)
        title = slug.replace("-", " ").replace("_", " ").strip().title()
        return title if len(title) >= 3 else None
    except Exception:
        return None


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def get_significant_words(text: str):
    words = set(re.findall(r"[a-z]+", text.lower()))
    return {w for w in words if w not in STOP_WORDS and len(w) > 2}


def word_overlap_valid(search_title: str, matched_title: str) -> bool:
    sw = get_significant_words(search_title)
    mw = get_significant_words(matched_title)
    if not sw:
        return True
    return len(sw & mw) > 0


def query_jikan(title: str, retry_count: int = 0):
    try:
        resp = requests.get(
            f"{JIKAN_BASE}/manga",
            params={"q": title, "limit": 5, "order_by": "popularity", "sort": "asc"},
            headers=HEADERS,
            timeout=15,
        )
        if resp.status_code == 429:
            if retry_count < MAX_RETRIES:
                time.sleep(3 * (retry_count + 1))
                return query_jikan(title, retry_count + 1)
            return []
        if resp.status_code != 200:
            return []
        return resp.json().get("data", [])
    except Exception:
        return []


def match_jikan(cleaned_title: str):
    results = query_jikan(cleaned_title)
    time.sleep(JIKAN_DELAY)
    if not results:
        return None, 0.0, None, None

    best_match, best_score = None, 0.0
    for result in results:
        candidates = []
        if result.get("title"):
            candidates.append(result["title"])
        if result.get("title_english"):
            candidates.append(result["title_english"])
        for syn in result.get("title_synonyms", []):
            candidates.append(syn)
        for tobj in result.get("titles", []):
            t = tobj.get("title", "")
            if t and t not in candidates:
                candidates.append(t)
        for c in candidates:
            score = similarity(cleaned_title, c)
            if score > best_score and word_overlap_valid(cleaned_title, c):
                best_score = score
                best_match = result

    if not best_match or best_score < CONFIDENCE_THRESHOLD:
        return None, best_score, None, None

    imgs = best_match.get("images", {}).get("jpg", {})
    cover = imgs.get("large_image_url") or imgs.get("image_url")
    total = best_match.get("chapters")
    return best_match.get("title", "Unknown"), best_score, cover, total


def query_mangadex(title: str, retry_count: int = 0):
    try:
        resp = requests.get(
            f"{MANGADEX_BASE}/manga",
            params={
                "title": title,
                "limit": 5,
                "includes[]": "cover_art",
                "order[relevance]": "desc",
                "contentRating[]": ["safe", "suggestive", "erotica"],
            },
            headers=HEADERS,
            timeout=15,
        )
        if resp.status_code == 429:
            if retry_count < MAX_RETRIES:
                time.sleep(2 * (retry_count + 1))
                return query_mangadex(title, retry_count + 1)
            return []
        if resp.status_code != 200:
            return []
        return resp.json().get("data", [])
    except Exception:
        return []


def match_mangadex(cleaned_title: str):
    results = query_mangadex(cleaned_title)
    time.sleep(MANGADEX_DELAY)
    if not results:
        return None, 0.0, None, None, None

    best_match, best_score = None, 0.0
    for result in results:
        attrs = result.get("attributes", {})
        candidates = []
        main_title = attrs.get("title", {})
        for _lang, t in main_title.items():
            if t:
                candidates.append(t)
        for alt in attrs.get("altTitles", []):
            for _lang, t in alt.items():
                if t and t not in candidates:
                    candidates.append(t)
        for c in candidates:
            score = similarity(cleaned_title, c)
            if score > best_score and word_overlap_valid(cleaned_title, c):
                best_score = score
                best_match = result

    if not best_match or best_score < CONFIDENCE_THRESHOLD:
        return None, best_score, None, None, None

    attrs = best_match.get("attributes", {})
    last_ch = attrs.get("lastChapter", "")
    total = int(last_ch) if last_ch and last_ch.isdigit() else None

    mal_id = None
    links = attrs.get("links", {}) or {}
    if links.get("mal"):
        mal_id = links["mal"]

    main_title = attrs.get("title", {})
    matched_name = (
        main_title.get("en")
        or main_title.get("ja-ro")
        or (list(main_title.values())[0] if main_title else "Unknown")
    )
    return matched_name, best_score, None, total, mal_id


def get_cover_by_mal_id(mal_id: str) -> Optional[str]:
    try:
        resp = requests.get(f"{JIKAN_BASE}/manga/{mal_id}", headers=HEADERS, timeout=15)
        time.sleep(JIKAN_DELAY)
        if resp.status_code != 200:
            return None
        data = resp.json().get("data", {})
        imgs = data.get("images", {}).get("jpg", {})
        return imgs.get("large_image_url") or imgs.get("image_url")
    except Exception:
        return None


def search_both_apis(cleaned_title: str):
    jikan_name, jikan_score, jikan_cover, jikan_total = match_jikan(cleaned_title)
    mdex_name, mdex_score, _mdex_cover, mdex_total, mdex_mal_id = match_mangadex(cleaned_title)

    winner_name, winner_score, winner_total, source = None, 0.0, None, None
    if jikan_score >= mdex_score and jikan_name:
        winner_name, winner_score, winner_total, source = jikan_name, jikan_score, jikan_total, "Jikan"
    elif mdex_name:
        winner_name, winner_score, winner_total, source = mdex_name, mdex_score, mdex_total, "MangaDex"
    elif jikan_name:
        winner_name, winner_score, winner_total, source = jikan_name, jikan_score, jikan_total, "Jikan"

    if not winner_name:
        return None, 0.0, None, None, None

    cover = jikan_cover
    if not cover and mdex_mal_id:
        cover = get_cover_by_mal_id(mdex_mal_id)

    total = winner_total
    if total is None and source == "Jikan" and mdex_total:
        total = mdex_total
    elif total is None and source == "MangaDex" and jikan_total:
        total = jikan_total

    return winner_name, winner_score, cover, total, source


def run_enricher_for_user(
    user_id: str,
    progress_cb: Optional[Callable[[int, int, int, int, str], None]] = None,
) -> Dict[str, int]:
    """
    Runs the dual-API cover & metadata enricher for all entries missing covers
    in the given user's library, and caches any external cover URLs locally on disk.
    """
    all_entries = database.list_user_library(user_id)

    # First, cache any existing external cover URLs locally on the NAS
    external_to_cache = [
        e
        for e in all_entries
        if e.get("cover_image_url") and not covers.is_local_cover(e.get("cover_image_url"))
    ]
    for e in external_to_cache:
        local_path = covers.cache_cover_image(e["id"], e["cover_image_url"])
        if local_path:
            database.update_manga(user_id, e["id"], {"cover_image_url": local_path})

    entries_to_enrich = [
        e
        for e in all_entries
        if not e.get("cover_image_url")
        and e.get("enrichment_status") not in ("done", "no_match", "matched_no_cover")
    ]

    title_groups: Dict[str, dict] = {}
    for entry in entries_to_enrich:
        raw_title = entry.get("manga_title", "")
        cleaned = clean_title(raw_title)
        url_title = extract_title_from_url(entry.get("manga_url", ""))
        if not cleaned or len(cleaned) < 2:
            if url_title:
                cleaned = url_title
            else:
                continue
        key = cleaned.lower()
        if key not in title_groups:
            title_groups[key] = {
                "cleaned": cleaned,
                "url_title": url_title,
                "entries": [],
            }
        title_groups[key]["entries"].append(entry)

    total = len(title_groups)
    done = 0
    matched = 0
    no_match = 0

    if progress_cb:
        progress_cb(0, total, 0, 0, "Starting cover lookup...")

    if total == 0:
        if progress_cb:
            progress_cb(0, 0, 0, 0, "All covers are already up to date.")
        return {"checked": 0, "matched": 0, "no_match": 0}

    for _key, group in title_groups.items():
        cleaned_title = group["cleaned"]
        url_title = group["url_title"]
        entries: List[dict] = group["entries"]

        name, _score, cover, total_ch, _source = search_both_apis(cleaned_title)
        if not name and url_title and url_title.lower() != cleaned_title.lower():
            name, _score, cover, total_ch, _source = search_both_apis(url_title)

        if not name:
            for entry in entries:
                database.update_manga(user_id, entry["id"], {"enrichment_status": "no_match"})
            no_match += 1
        else:
            for entry in entries:
                update_data = {}
                if not entry.get("cover_image_url") and cover:
                    cached = covers.cache_cover_image(entry["id"], cover)
                    update_data["cover_image_url"] = cached or cover
                if entry.get("total_chapters") is None and total_ch is not None:
                    update_data["total_chapters"] = total_ch
                if cover or entry.get("cover_image_url"):
                    update_data["enrichment_status"] = "done"
                else:
                    update_data["enrichment_status"] = "matched_no_cover"
                database.update_manga(user_id, entry["id"], update_data)
            matched += 1

        done += 1
        if progress_cb:
            progress_cb(done, total, matched, no_match, f"Fetching covers {done} / {total}...")

    return {"checked": total, "matched": matched, "no_match": no_match}
