import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from . import database, enricher_engine, scraper_engine

ANILIST_URL = "https://graphql.anilist.co"
HEADERS = {
    "User-Agent": "MangaFlow-Local-Discover/1.0",
    "Content-Type": "application/json",
    "Accept": "application/json",
}

ANILIST_SEED_QUERY = """
query ($search: String) {
  Media(search: $search, type: MANGA, sort: SEARCH_MATCH) {
    id
    title { romaji english }
    recommendations(perPage: 10, sort: RATING_DESC) {
      nodes {
        rating
        mediaRecommendation {
          id
          title { romaji english }
          coverImage { large medium }
          siteUrl
          averageScore
          genres
        }
      }
    }
  }
}
"""

ANILIST_DISCOVER_QUERY = """
query ($page: Int, $genres: [String], $country: CountryCode) {
  Page(page: $page, perPage: 25) {
    media(
      type: MANGA
      genre_in: $genres
      countryOfOrigin: $country
      sort: [POPULARITY_DESC, SCORE_DESC]
      isAdult: false
    ) {
      id
      title { romaji english }
      coverImage { large medium }
      siteUrl
      averageScore
      genres
    }
  }
}
"""

VALID_ANILIST_GENRES = {
    "action": "Action",
    "adventure": "Adventure",
    "comedy": "Comedy",
    "drama": "Drama",
    "fantasy": "Fantasy",
    "horror": "Horror",
    "mystery": "Mystery",
    "psychological": "Psychological",
    "romance": "Romance",
    "sci-fi": "Sci-Fi",
    "slice of life": "Slice of Life",
    "sports": "Sports",
    "supernatural": "Supernatural",
    "thriller": "Thriller",
}


def _anilist_post(query: str, variables: dict) -> Optional[dict]:
    try:
        resp = requests.post(
            ANILIST_URL,
            json={"query": query, "variables": variables},
            headers=HEADERS,
            timeout=12,
        )
        time.sleep(0.25)
        if resp.status_code == 200:
            return resp.json().get("data")
        return None
    except Exception:
        return None


def generate_recommendations_for_user(user_id: str) -> List[Dict]:
    """
    Generates fast, personalized manga/manhwa recommendations using AniList's
    free public GraphQL API (no API key required).
    """
    library = database.list_user_library(user_id)
    existing_titles = {
        enricher_engine.clean_title(m.get("manga_title", "")).lower()
        for m in library
        if m.get("manga_title")
    }

    # Remember previously shown recommendations so Refresh brings fresh titles
    prev_cache = database.get_discover_cache(user_id)
    previous_ids = {int(x["mal_id"]) for x in (prev_cache["items"] if prev_cache else []) if x.get("mal_id")}

    # Collect user's top genres from tags
    genre_counts: Dict[str, int] = {}
    for m in library:
        for t in m.get("tags") or []:
            mapped = VALID_ANILIST_GENRES.get(t.strip().lower())
            if mapped:
                genre_counts[mapped] = genre_counts.get(mapped, 0) + 1
    top_genres = [k for k, _v in sorted(genre_counts.items(), key=lambda kv: kv[1], reverse=True)][:4]

    # Sample fresh random seeds from Favorites + Reading/High-Chapter series so each refresh varies
    favorites = [m for m in library if m.get("is_favorite")]
    reading_or_high = sorted(
        [m for m in library if not m.get("is_favorite")],
        key=lambda x: (1 if x.get("reading_status") == "reading" else 0, float(x.get("current_chapter") or 0)),
        reverse=True,
    )
    seed_pool = favorites[:12] + reading_or_high[:25]
    random.shuffle(seed_pool)
    seeds = seed_pool[:6]

    rec_map: Dict[int, Dict] = {}

    # Stage 1: Direct AniList recommendations for sampled favorite / top series
    for seed in seeds:
        seed_title = enricher_engine.clean_title(seed.get("manga_title", ""))
        if not seed_title or len(seed_title) < 2:
            continue
        data = _anilist_post(ANILIST_SEED_QUERY, {"search": seed_title})
        media = (data or {}).get("Media")
        if not media:
            continue
        nodes = (media.get("recommendations") or {}).get("nodes") or []
        for node in nodes:
            rec = node.get("mediaRecommendation")
            if not rec:
                continue
            rec_id = rec.get("id")
            titles = rec.get("title") or {}
            rec_title = (titles.get("english") or titles.get("romaji") or "").strip()
            if not rec_id or not rec_title:
                continue
            if (
                enricher_engine.clean_title(rec_title).lower() in existing_titles
                or enricher_engine.clean_title(titles.get("romaji") or "").lower() in existing_titles
            ):
                continue

            cover_obj = rec.get("coverImage") or {}
            cover = cover_obj.get("large") or cover_obj.get("medium") or ""
            votes = max(int(node.get("rating") or 1), 1)
            site_url = rec.get("siteUrl") or f"https://anilist.co/manga/{rec_id}"

            if rec_id not in rec_map:
                rec_map[rec_id] = {
                    "mal_id": rec_id,
                    "title": rec_title,
                    "cover_url": cover,
                    "mal_url": site_url,
                    "votes": votes,
                    "because_of": [seed_title],
                }
            else:
                rec_map[rec_id]["votes"] += votes
                if seed_title not in rec_map[rec_id]["because_of"]:
                    rec_map[rec_id]["because_of"].append(seed_title)

    # Prefer brand-new recommendations that were NOT in the previous batch
    fresh_recs = [r for r in rec_map.values() if r["mal_id"] not in previous_ids]
    fresh_recs.sort(key=lambda x: (len(x["because_of"]), x["votes"]), reverse=True)
    ranked = fresh_recs[:24]

    # Stage 2: Top up with popular Manhwa / genre picks from a randomized page if fewer than 16 fresh recs
    if len(ranked) < 16:
        existing_ids = {r["mal_id"] for r in ranked}
        rand_page = random.randint(1, 5)
        fallback_queries = []
        if top_genres:
            picked_genres = random.sample(top_genres, min(2, len(top_genres)))
            fallback_queries.append(
                ({"page": rand_page, "genres": picked_genres, "country": "KR"}, f"Top Manhwa ({', '.join(picked_genres)})")
            )
            fallback_queries.append(
                ({"page": rand_page, "genres": picked_genres}, f"Matches your tags ({', '.join(picked_genres)})")
            )
        fallback_queries.append(({"page": rand_page, "country": "KR"}, "Popular Manhwa"))
        fallback_queries.append(({"page": random.randint(1, 6)}, "Popular Manga"))

        for vars_dict, reason in fallback_queries:
            if len(ranked) >= 24:
                break
            data = _anilist_post(ANILIST_DISCOVER_QUERY, vars_dict)
            items = ((data or {}).get("Page") or {}).get("media") or []
            random.shuffle(items)
            for entry in items:
                rec_id = entry.get("id")
                titles = entry.get("title") or {}
                rec_title = (titles.get("english") or titles.get("romaji") or "").strip()
                if not rec_id or not rec_title or rec_id in existing_ids or rec_id in previous_ids:
                    continue
                if (
                    enricher_engine.clean_title(rec_title).lower() in existing_titles
                    or enricher_engine.clean_title(titles.get("romaji") or "").lower() in existing_titles
                ):
                    continue
                cover_obj = entry.get("coverImage") or {}
                cover = cover_obj.get("large") or cover_obj.get("medium") or ""
                existing_ids.add(rec_id)
                ranked.append(
                    {
                        "mal_id": rec_id,
                        "title": rec_title,
                        "cover_url": cover,
                        "mal_url": entry.get("siteUrl") or f"https://anilist.co/manga/{rec_id}",
                        "votes": int(entry.get("averageScore") or 75),
                        "because_of": [reason],
                    }
                )
                if len(ranked) >= 24:
                    break

    # Final fallback: if still sparse, allow older recs from Stage 1
    if len(ranked) < 12:
        existing_ids = {r["mal_id"] for r in ranked}
        for r in rec_map.values():
            if r["mal_id"] not in existing_ids:
                ranked.append(r)
                existing_ids.add(r["mal_id"])
            if len(ranked) >= 24:
                break

    database.set_discover_cache(user_id, ranked)
    return ranked


def _slugify(title: str) -> str:
    cleaned = enricher_engine.clean_title(title).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    return slug


def _learn_domain_templates(user_id: str, healthy_domains: List[str]) -> Dict[str, List[str]]:
    """
    Learns chapter-1 URL templates for each healthy provider domain using
    real example URLs already saved in the user's library.
    """
    templates: Dict[str, List[str]] = {d: [] for d in healthy_domains}
    library = database.list_user_library(user_id)

    for m in library:
        url = (m.get("manga_url") or "").strip()
        title = (m.get("manga_title") or "").strip()
        if not url or not title:
            continue
        parsed = urlparse(url)
        domain = parsed.netloc.replace("www.", "").lower()
        if domain not in templates:
            continue

        prefix, _ch, suffix = scraper_engine.extract_url_components(url)
        if prefix is None:
            continue
        ch1_url = scraper_engine.construct_url(prefix, 1.0, suffix)
        example_slug = _slugify(title)
        if not example_slug or len(example_slug) < 3:
            continue

        # Direct slug substitution inside the example Chapter-1 URL
        idx = ch1_url.lower().find(example_slug)
        if idx != -1:
            tpl = ch1_url[:idx] + "{slug}" + ch1_url[idx + len(example_slug) :]
            if tpl not in templates[domain]:
                templates[domain].append(tpl)

    # Add common fallback templates for any healthy domain without an exact example match
    for d in healthy_domains:
        if not templates[d]:
            templates[d] = [
                f"https://{d}/manga/{{slug}}/chapter-1/",
                f"https://{d}/{{slug}}-chapter-1/",
                f"https://{d}/series/{{slug}}/chapter-1/",
            ]
    return templates


def find_chapter_one_on_healthy_providers(user_id: str, title: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Tests candidate Chapter-1 URLs across all healthy Automated providers from
    Engine Health using learned URL patterns from the user's library.
    Returns (matched_url, matched_domain) or (None, None).
    """
    slug = _slugify(title)
    if not slug:
        return None, None

    providers = database.list_providers()
    healthy_domains = [
        p["domain"]
        for p in providers
        if p.get("tracking_status") == "Automated"
        and not p.get("last_outage_error")
        and not p.get("manually_unsupported")
    ]
    if not healthy_domains:
        return None, None

    templates_by_domain = _learn_domain_templates(user_id, healthy_domains)
    candidates: List[Tuple[str, str]] = []
    for domain, tpls in templates_by_domain.items():
        for tpl in tpls[:2]:
            candidates.append((domain, tpl.replace("{slug}", slug)))

    if not candidates:
        return None, None

    proxies = scraper_engine._get_proxies()
    session = scraper_engine._build_session(proxies)
    try:
        def _check(item: Tuple[str, str]):
            dom, url = item
            is_healthy, found, _err, resolved = scraper_engine.ping_chapter(session, url, expected_chapter=1.0)
            if is_healthy and found:
                return (resolved or url), dom
            return None, None

        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = [executor.submit(_check, c) for c in candidates]
            for fut in as_completed(futures):
                try:
                    found_url, found_dom = fut.result()
                    if found_url:
                        return found_url, found_dom
                except Exception:
                    pass
    finally:
        session.close()

    return None, None
