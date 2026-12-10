import argparse
import json
import os
import re
import time
from datetime import date, datetime, timezone
from itertools import zip_longest

from bs4 import BeautifulSoup
from curl_cffi import requests

from catalog_utils import (
    IMDB_CACHE_PATH,
    PAGES_BASE_URL,
    cleanup_unused_posters,
    format_date_tr,
    generate_episode_poster,
    load_json,
    normalize_title,
    parse_season_episode,
    parse_short_date_tr,
    prepend_episode_description,
    save_json,
    tmdb_get,
    warn_source_empty,
)

CATALOG_PATH = "catalog/series/son_eklenen_diziler.json"
SERIES_STATE_PATH = "state/series_state.json"
MIN_YEAR = 2021
MAX_ITEMS = 500
FILMMODU_PAGES = 3  # 1. sayfa + 2 kez "Daha Fazla Göster"
DIZILLA_MAX_SERIES = 30


def _merge_scraped_series(results, by_key, item):
    """Deduplicate scraped series by normalized title, preserving earliest rank and max episode."""
    key = normalize_title(item["title"])
    if not key:
        return
    ep = (item["season"] or 0, item["episode"] or 0)
    bc = item.get("batch_count") or 1
    if key not in by_key:
        by_key[key] = item
        results.append(item)
        return

    existing = by_key[key]
    prev_ep = (existing["season"] or 0, existing["episode"] or 0)
    if ep > prev_ep:
        existing["season"] = item["season"]
        existing["episode"] = item["episode"]
        existing["batch_count"] = bc
        if item["added_date"]:
            existing["added_date"] = item["added_date"]
    elif ep == prev_ep:
        existing["batch_count"] = max(existing.get("batch_count") or 1, bc)
    if not existing.get("year") and item.get("year"):
        existing["year"] = item["year"]
    if not existing.get("imdb_hint") and item.get("imdb_hint"):
        existing["imdb_hint"] = item["imdb_hint"]


def scrape_filmmodu_series():
    """Scrape latest dubbed series episodes from Filmmodu."""
    session = requests.Session(impersonate="chrome124")
    base_url = "https://filmmodu.cc/yabanci-dizi-izle-hd"
    headers = {
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": base_url,
        "Origin": "https://filmmodu.cc",
    }

    results, by_key = [], {}
    try:
        r1 = session.get(base_url, headers=headers, timeout=25)
        if r1.status_code != 200:
            print(f"[UYARI] Filmmodu Dizi -> HTTP {r1.status_code}")
            warn_source_empty("Filmmodu (Dizi)")
            return []

        soup1 = BeautifulSoup(r1.text, "html.parser")
        meta = soup1.find("meta", attrs={"name": "csrf-token"})
        csrf = meta["content"] if meta else ""

        def parse_cards(soup):
            for a in soup.select("a.yd-mini"):
                if not a.find(attrs={"aria-label": "Türkçe Dublaj"}):
                    continue
                ad_el = a.select_one("b.yd-mini-ad")
                if not ad_el:
                    continue
                title = ad_el.get_text(strip=True)
                bolum_el = a.select_one(".yd-mini-bolum")
                bolum_text = bolum_el.get_text(" ", strip=True) if bolum_el else ""
                ep = parse_season_episode(bolum_text, a.get("href", ""))
                time_el = a.find("time")
                added_date = format_date_tr(
                    time_el.get("datetime") if time_el else ""
                )
                item = {
                    "title": title,
                    "year": None,
                    "season": ep[0] if ep else None,
                    "episode": ep[1] if ep else None,
                    "batch_count": 1,
                    "added_date": added_date,
                    "source": "filmmodu",
                }
                _merge_scraped_series(results, by_key, item)

        parse_cards(soup1)

        if csrf:
            post_headers = {
                **headers,
                "X-Requested-With": "XMLHttpRequest",
                "X-CSRF-TOKEN": csrf,
            }
            for page in range(2, FILMMODU_PAGES + 1):
                r_more = session.post(
                    "https://filmmodu.cc/diziler/bolum-veri",
                    headers=post_headers,
                    data={"sayfa": str(page)},
                    timeout=20,
                )
                if r_more.status_code == 200:
                    parse_cards(BeautifulSoup(r_more.text, "html.parser"))
                time.sleep(0.3)
    except Exception as e:
        print(f"[HATA] Filmmodu Dizi -> {e}")

    print(f"Filmmodu (Dizi - Dublaj): {len(results)} benzersiz dizi bulundu")
    if not results:
        warn_source_empty("Filmmodu (Dizi)")
    return results


def scrape_hdfilmcehennemi_series():
    """Scrape latest dubbed series episodes from HDFilmCehennemi."""
    headers = {
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": "https://www.google.com/",
    }
    results, by_key = [], {}
    try:
        r = requests.get(
            "https://www.hdfilmcehennemi2.biz/dizi-izle/",
            impersonate="chrome124",
            headers=headers,
            timeout=25,
        )
        if r.status_code != 200:
            print(f"[UYARI] HDFilmCehennemi Dizi -> HTTP {r.status_code}")
            warn_source_empty("HDFilmCehennemi (Dizi)")
            return []

        m = re.search(r"episodes:\s*JSON\.parse\('([^']+)'\)", r.text)
        if not m:
            print("[UYARI] HDFilmCehennemi Dizi JSON bloğu bulunamadı")
            warn_source_empty("HDFilmCehennemi (Dizi)")
            return []

        raw_str = m.group(1).replace('"', '\\"').replace("\\'", "'")
        episodes = json.loads(json.loads(f'"{raw_str}"'))

        for ep in episodes:
            badges = ep.get("language_badges") or []
            if "tr" not in badges:
                continue
            title = (ep.get("series_title") or "").strip()
            if not title:
                continue
            year_raw = str(ep.get("series_year") or "").strip()
            year = int(year_raw) if year_raw.isdigit() else None
            season = _to_int(ep.get("season_number"))
            raw_ep = _to_int(ep.get("episode_number"))
            batch_count = _to_int(ep.get("batch_count")) or 1
            episode = (
                raw_ep + batch_count - 1
                if raw_ep is not None and batch_count > 1
                else raw_ep
            )
            added_date = format_date_tr(ep.get("air_date"))
            item = {
                "title": title,
                "year": year,
                "season": season,
                "episode": episode,
                "batch_count": batch_count,
                "added_date": added_date,
                "source": "hdfilmcehennemi",
            }
            _merge_scraped_series(results, by_key, item)
    except Exception as e:
        print(f"[HATA] HDFilmCehennemi Dizi -> {e}")

    print(f"HDFilmCehennemi (Dizi - Dublaj): {len(results)} benzersiz dizi bulundu")
    if not results:
        warn_source_empty("HDFilmCehennemi (Dizi)")
    return results


def scrape_dizilla_series():
    """Scrape latest dubbed series episodes from Dizilla /takvim."""
    headers = {
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": "https://dizilla.la/",
    }
    results, by_key = [], {}
    try:
        r = requests.get(
            "https://dizilla.la/takvim",
            impersonate="chrome124",
            headers=headers,
            timeout=25,
        )
        if r.status_code != 200:
            print(f"[UYARI] Dizilla Dizi -> HTTP {r.status_code}")
            warn_source_empty("Dizilla (Dizi)")
            return []

        chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', r.text, re.DOTALL)
        decoded_parts = []
        for c in chunks:
            try:
                decoded_parts.append(json.loads(f'"{c}"'))
            except Exception:
                pass
        joined = "".join(decoded_parts)

        dec = json.JSONDecoder()
        pos = 0
        raw_eps = []
        while True:
            i = joined.find('{"key":"episode:', pos)
            if i < 0:
                break
            try:
                obj, end = dec.raw_decode(joined, i)
                pos = end
                if (
                    obj.get("dub") is True
                    and not obj.get("draft")
                    and obj.get("origin") != "turkiye"
                ):
                    raw_eps.append(obj)
            except Exception:
                pos = i + 10

        raw_eps.sort(
            key=lambda o: str(o.get("orderAt") or o.get("releaseAt") or ""),
            reverse=True,
        )

        # Count distinct episodes dropped on the same day per (title, season, day)
        day_ep_counts = {}
        for obj in raw_eps:
            t = (obj.get("title") or "").strip()
            s = _to_int(obj.get("season"))
            e = _to_int(obj.get("episode"))
            dt_raw = str(obj.get("orderAt") or obj.get("releaseAt") or "")[:10]
            if t and s and e and dt_raw:
                k = (normalize_title(t), s, dt_raw)
                day_ep_counts.setdefault(k, set()).add(e)

        for obj in raw_eps:
            title = (obj.get("title") or "").strip()
            if not title:
                continue
            key = normalize_title(title)
            if key not in by_key and len(results) >= DIZILLA_MAX_SERIES:
                continue

            season = _to_int(obj.get("season"))
            episode = _to_int(obj.get("episode"))
            ts = str(obj.get("orderAt") or obj.get("releaseAt") or "")
            added_date = format_date_tr(ts)
            bc = len(day_ep_counts.get((key, season, ts[:10]), ())) or 1
            imdb_m = re.search(r"(tt\d{7,})", obj.get("poster") or "")

            item = {
                "title": title,
                "year": None,
                "season": season,
                "episode": episode,
                "batch_count": bc,
                "added_date": added_date,
                "imdb_hint": imdb_m.group(1) if imdb_m else "",
                "source": "dizilla",
            }
            _merge_scraped_series(results, by_key, item)
    except Exception as e:
        print(f"[HATA] Dizilla Dizi -> {e}")

    print(f"Dizilla (Dizi - Dublaj): {len(results)} benzersiz dizi bulundu")
    if not results:
        warn_source_empty("Dizilla (Dizi)")
    return results


def scrape_diziyou_series():
    """Scrape latest dubbed series episodes from Diziyou /son-eklenenler/."""
    headers = {
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": "https://www.google.com/",
    }
    results, by_key = [], {}
    try:
        r = requests.get(
            "https://www.diziyou.love/son-eklenenler/",
            impersonate="chrome124",
            headers=headers,
            timeout=25,
        )
        if r.status_code != 200:
            print(f"[UYARI] Diziyou Dizi -> HTTP {r.status_code}")
            warn_source_empty("Diziyou (Dizi)")
            return []

        soup = BeautifulSoup(r.text, "html.parser")
        for card in soup.select("div.listepisodes"):
            dil_imgs = card.select(".dil-afis img")
            is_dub = any(
                "dublaj" in (img.get("alt") or "").lower()
                or "dub" in (img.get("src") or "").lower()
                for img in dil_imgs
            )
            if not is_dub:
                continue

            a = card.find("a", href=True)
            if not a:
                continue

            name_el = card.select_one("#dizi-ismi")
            title = name_el.get_text(" ", strip=True) if name_el else ""
            if not title:
                raw_attr = a.get("title") or a.get("aria-label") or ""
                title = re.sub(r"\s+\d+\.\s*Sezon.*$", "", raw_attr).strip()
            if not title:
                continue

            ep_text = a.get("title") or card.get_text(" ", strip=True)
            ep = parse_season_episode(ep_text, a.get("href", ""))
            date_el = card.select_one(".bolum-ust")
            added_date = parse_short_date_tr(
                date_el.get_text(" ", strip=True) if date_el else ""
            )

            item = {
                "title": title,
                "year": None,
                "season": ep[0] if ep else None,
                "episode": ep[1] if ep else None,
                "batch_count": 1,
                "added_date": added_date,
                "source": "diziyou",
            }
            _merge_scraped_series(results, by_key, item)
    except Exception as e:
        print(f"[HATA] Diziyou Dizi -> {e}")

    print(f"Diziyou (Dizi - Dublaj): {len(results)} benzersiz dizi bulundu")
    if not results:
        warn_source_empty("Diziyou (Dizi)")
    return results


def scrape_setfilmizle_series():
    """Scrape latest dubbed series from Setfilmizle (multi-season count safeguarded)."""
    headers = {
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": "https://www.google.com/",
    }
    results, by_key = [], {}
    seen_hrefs = set()
    try:
        r = requests.get(
            "https://www.setfilmizle.ltd/turkce-dublaj-diziler/",
            impersonate="chrome124",
            headers=headers,
            timeout=25,
        )
        if r.status_code != 200:
            print(f"[UYARI] Setfilmizle Dizi -> HTTP {r.status_code}")
            warn_source_empty("Setfilmizle (Dizi)")
            return []

        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if (
                href in seen_hrefs
                or "/dizi/" not in href
                or href.rstrip("/").endswith("/dizi")
            ):
                continue
            text = " ".join(a.get_text(" | ", strip=True).split())
            if "Yıl" not in text:
                continue
            seen_hrefs.add(href)

            parts = [p.strip() for p in text.split("|")]
            title = ""
            if "IMDb" in parts:
                idx = parts.index("IMDb")
                if idx >= 1:
                    title = parts[idx - 1]
            if not title:
                continue

            def _int_after(label):
                if label in parts:
                    i = parts.index(label)
                    if i + 1 < len(parts) and parts[i + 1].isdigit():
                        return int(parts[i + 1])
                return None

            year = _int_after("Yıl")
            if year and year < MIN_YEAR:
                continue

            raw_season = _int_after("Sezon")
            raw_bolum = _int_after("Bölüm")
            # Setfilmizle lists total series episodes when Sezon > 1, so only trust Sezon == 1
            if raw_season == 1 and raw_bolum:
                season, episode = 1, raw_bolum
            else:
                season, episode = None, None

            item = {
                "title": title,
                "year": year,
                "season": season,
                "episode": episode,
                "batch_count": 1,
                "added_date": "",
                "source": "setfilmizle",
            }
            _merge_scraped_series(results, by_key, item)
    except Exception as e:
        print(f"[HATA] Setfilmizle Dizi -> {e}")

    print(f"Setfilmizle (Dizi - Dublaj): {len(results)} benzersiz dizi bulundu")
    if not results:
        warn_source_empty("Setfilmizle (Dizi)")
    return results


def _to_int(val):
    try:
        return int(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def enrich_years_across_sources(site_lists):
    """Fill missing year on items when another source knows the exact series year."""
    year_by_title = {}
    for lst in site_lists:
        for item in lst:
            if item.get("year"):
                key = normalize_title(item["title"])
                year_by_title.setdefault(key, item["year"])
    for lst in site_lists:
        for item in lst:
            if not item.get("year"):
                key = normalize_title(item["title"])
                if key in year_by_title:
                    item["year"] = year_by_title[key]


def score_tv_candidate(candidate: dict, norm_title: str, year: int | None) -> float | None:
    """Score a TMDB /search/tv result; returns None if below MIN_YEAR."""
    first_air = (candidate.get("first_air_date") or "")[:4]
    cand_year = int(first_air) if first_air.isdigit() else None
    if cand_year is not None and cand_year < MIN_YEAR:
        return None
    if cand_year is None and year is None:
        return None

    score = 0.0
    cand_names = {
        normalize_title(candidate.get("name", "")),
        normalize_title(candidate.get("original_name", "")),
    }
    if norm_title in cand_names:
        score += 100.0

    if year and cand_year:
        diff = abs(cand_year - year)
        if diff == 0:
            score += 60.0
        elif diff == 1:
            score += 25.0

    if candidate.get("overview"):
        score += 15.0
    if candidate.get("poster_path"):
        score += 10.0

    score += min((candidate.get("popularity") or 0.0) / 10.0, 20.0)
    if cand_year:
        score += 2.0 * max(0, cand_year - MIN_YEAR)
    return score


def check_is_full_season(
    tmdb_id, season, episode, batch_count, token, seasons_meta=None
) -> bool:
    """Detect whether the latest drop covers a full season (batch or same-day binge release)."""
    if not season or not episode or episode < 2 or not token or not tmdb_id:
        return False

    if seasons_meta is None:
        tv_details = tmdb_get(f"/tv/{tmdb_id}", token, {"language": "tr-TR"})
        seasons_meta = (tv_details or {}).get("seasons") or []

    total_episodes = None
    for s_info in seasons_meta:
        if s_info.get("season_number") == season:
            total_episodes = _to_int(s_info.get("episode_count"))
            break

    if total_episodes is None or total_episodes < 2 or episode < total_episodes:
        return False

    if (batch_count or 1) >= total_episodes:
        return True

    season_data = tmdb_get(f"/tv/{tmdb_id}/season/{season}", token, {"language": "tr-TR"})
    ep_list = (season_data or {}).get("episodes") or []
    dates = []
    for ep_info in ep_list:
        ad = (ep_info.get("air_date") or "")[:10]
        if len(ad) == 10:
            try:
                dates.append(date.fromisoformat(ad))
            except ValueError:
                pass

    if len(dates) >= total_episodes and (max(dates) - min(dates)).days <= 1:
        return True
    return False


def resolve_tmdb_series(item, token, imdb_cache, existing_by_id):
    """Resolve scraped series to (meta, tmdb_poster_url, tmdb_id, seasons_meta) using cache and scored TMDB search."""
    norm_title = normalize_title(item["title"])
    year = item.get("year")
    cache_keys = []
    if year:
        cache_keys.append(f"series|{norm_title}|{year}")
    cache_keys.append(f"series|{norm_title}|")

    cached_entry = None
    for ck in cache_keys:
        if ck in imdb_cache:
            cached_entry = imdb_cache[ck]
            break

    cached_tmdb_id = None
    if isinstance(cached_entry, dict):
        cached_id = cached_entry.get("id")
        cached_tmdb_id = cached_entry.get("tmdb_id")
        if cached_id and cached_id in existing_by_id:
            meta = dict(existing_by_id[cached_id])
            poster = meta.get("poster", "")
            tmdb_poster = poster if poster.startswith("https://image.tmdb.org/") else ""
            return meta, tmdb_poster, cached_tmdb_id, None

    imdb_hint = item.get("imdb_hint") or ""
    if imdb_hint and imdb_hint in existing_by_id:
        meta = dict(existing_by_id[imdb_hint])
        poster = meta.get("poster", "")
        tmdb_poster = poster if poster.startswith("https://image.tmdb.org/") else ""
        return meta, tmdb_poster, cached_tmdb_id, None

    if not token:
        return None, "", None, None

    tmdb_id = cached_tmdb_id
    if not tmdb_id and imdb_hint:
        find_data = tmdb_get(
            f"/find/{imdb_hint}",
            token,
            {"external_source": "imdb_id", "language": "tr-TR"},
        )
        tv_results = (find_data or {}).get("tv_results") or []
        if tv_results:
            tmdb_id = tv_results[0].get("id")

    if not tmdb_id:
        params = {"query": item["title"], "language": "tr-TR"}
        if year:
            params["first_air_date_year"] = year
        data = tmdb_get("/search/tv", token, params)
        candidates = (data or {}).get("results") or []
        if not candidates and year:
            data = tmdb_get("/search/tv", token, {"query": item["title"], "language": "tr-TR"})
            candidates = (data or {}).get("results") or []

        best_score = -1.0
        for cand in candidates:
            s = score_tv_candidate(cand, norm_title, year)
            if s is not None and s > best_score:
                best_score = s
                tmdb_id = cand["id"]

    if not tmdb_id:
        return None, "", None, None

    details = tmdb_get(
        f"/tv/{tmdb_id}",
        token,
        {"append_to_response": "external_ids", "language": "tr-TR"},
    )
    if not details:
        return None, "", None, None

    imdb_id = details.get("external_ids", {}).get("imdb_id")
    if not imdb_id or not imdb_id.startswith("tt"):
        return None, "", None, None

    first_air = (details.get("first_air_date") or "")[:4]
    if first_air.isdigit() and int(first_air) < MIN_YEAR:
        return None, "", None, None

    tmdb_poster = (
        f"https://image.tmdb.org/t/p/w500{details['poster_path']}"
        if details.get("poster_path")
        else ""
    )

    meta = {
        "id": imdb_id,
        "type": "series",
        "name": details.get("name") or item["title"],
        "releaseInfo": first_air or (str(year) if year else ""),
        "imdbRating": f"{details.get('vote_average', 0):.1f}",
        "genres": [g["name"] for g in details.get("genres", [])],
        "description": details.get("overview") or "",
    }
    if tmdb_poster:
        meta["poster"] = tmdb_poster
    if details.get("backdrop_path"):
        meta["background"] = f"https://image.tmdb.org/t/p/original{details['backdrop_path']}"

    cache_val = {"id": imdb_id, "tmdb_id": tmdb_id}
    imdb_cache[f"series|{norm_title}|{year or ''}"] = cache_val
    if first_air:
        imdb_cache[f"series|{norm_title}|{first_air}"] = cache_val

    time.sleep(0.15)
    return meta, tmdb_poster, tmdb_id, details.get("seasons")


def _find_tmdb_poster_by_imdb(imdb_id: str, token: str) -> str:
    if not token:
        return ""
    data = tmdb_get(
        f"/find/{imdb_id}",
        token,
        {"external_source": "imdb_id", "language": "tr-TR"},
    )
    tv_results = (data or {}).get("tv_results") or []
    if tv_results and tv_results[0].get("poster_path"):
        return f"https://image.tmdb.org/t/p/w500{tv_results[0]['poster_path']}"
    return ""


def process_series_catalog(
    site_lists,
    existing_metas,
    series_state,
    imdb_cache,
    token="",
    posters_dir="posters",
    dry_run=False,
    poster_fn=generate_episode_poster,
    full_season_fn=check_is_full_season,
):
    """Merge scraped series, promote new/updated-episode shows, and generate episode posters."""
    enrich_years_across_sources(site_lists)
    existing_by_id = {m["id"]: m for m in existing_metas}

    combined = []
    for group in zip_longest(*site_lists):
        for item in group:
            if item:
                combined.append(item)

    merged_by_id = {}
    ordered_ids = []
    for item in combined:
        meta, tmdb_poster, tmdb_id, seasons_meta = resolve_tmdb_series(
            item, token, imdb_cache, existing_by_id
        )
        if not meta:
            continue
        imdb_id = meta["id"]
        ep = (item.get("season") or 0, item.get("episode") or 0)
        bc = item.get("batch_count") or 1
        if imdb_id not in merged_by_id:
            merged_by_id[imdb_id] = {
                "meta": meta,
                "tmdb_poster": tmdb_poster,
                "tmdb_id": tmdb_id,
                "seasons_meta": seasons_meta,
                "season": item.get("season"),
                "episode": item.get("episode"),
                "batch_count": bc,
                "added_date": item.get("added_date") or "",
                "source": item.get("source") or "",
            }
            ordered_ids.append(imdb_id)
        else:
            entry = merged_by_id[imdb_id]
            if not entry["tmdb_poster"] and tmdb_poster:
                entry["tmdb_poster"] = tmdb_poster
            if not entry["tmdb_id"] and tmdb_id:
                entry["tmdb_id"] = tmdb_id
            if entry["seasons_meta"] is None and seasons_meta is not None:
                entry["seasons_meta"] = seasons_meta
            prev_ep = (entry["season"] or 0, entry["episode"] or 0)
            if ep > prev_ep:
                entry["season"] = item.get("season")
                entry["episode"] = item.get("episode")
                entry["batch_count"] = bc
                if item.get("added_date"):
                    entry["added_date"] = item["added_date"]
            elif ep == prev_ep:
                entry["batch_count"] = max(entry["batch_count"], bc)

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    promoted_metas = []
    promoted_ids = set()

    for imdb_id in ordered_ids:
        entry = merged_by_id[imdb_id]
        meta = dict(entry["meta"])
        s, e = entry["season"], entry["episode"]
        curr_ep = (s or 0, e or 0)
        added_date = entry["added_date"]

        prev_state = series_state.get(imdb_id) or {}
        prev_ep = (prev_state.get("season") or 0, prev_state.get("episode") or 0)

        tmdb_poster = entry["tmdb_poster"]
        if not tmdb_poster:
            existing_poster = meta.get("poster", "")
            if existing_poster.startswith("https://image.tmdb.org/"):
                tmdb_poster = existing_poster
            elif prev_state.get("tmdb_poster"):
                tmdb_poster = prev_state["tmdb_poster"]
            elif token:
                tmdb_poster = _find_tmdb_poster_by_imdb(imdb_id, token)

        is_new = imdb_id not in existing_by_id
        is_newer_ep = curr_ep > (0, 0) and curr_ep > prev_ep
        should_check_full = curr_ep > (0, 0) and (
            is_new
            or is_newer_ep
            or (curr_ep == prev_ep and not prev_state.get("full_season"))
        )
        is_full = (
            bool(
                full_season_fn(
                    entry["tmdb_id"],
                    s,
                    e,
                    entry["batch_count"],
                    token,
                    entry["seasons_meta"],
                )
            )
            if should_check_full
            else bool(prev_state.get("full_season", False))
        )
        promoted_for_full = (
            curr_ep == prev_ep and is_full and not prev_state.get("full_season")
        )

        if is_new or is_newer_ep or promoted_for_full:
            promoted_ids.add(imdb_id)
            if curr_ep > (0, 0):
                meta["description"] = prepend_episode_description(
                    meta.get("description", ""), s, e, added_date, full_season=is_full
                )
                if tmdb_poster and not dry_run:
                    filename = poster_fn(
                        tmdb_poster,
                        imdb_id,
                        s,
                        e,
                        out_dir=posters_dir,
                        full_season=is_full,
                    )
                    if filename:
                        meta["poster"] = f"{PAGES_BASE_URL}/posters/{filename}"
            promoted_metas.append(meta)
            tag = "YENİ DİZİ" if is_new else "YENİ BÖLÜM"
            ep_label = f" S{s:02d}E{e:02d}" if curr_ep > (0, 0) else ""
            full_label = " [TÜM SEZON]" if is_full else ""
            print(
                f"[{tag}] {meta['name']}{ep_label}{full_label} ({meta.get('releaseInfo', '')}) - {imdb_id} [{entry['source']}]"
            )

        if not dry_run:
            best_ep = curr_ep if curr_ep >= prev_ep else prev_ep
            series_state[imdb_id] = {
                "season": best_ep[0] if best_ep[0] > 0 else prev_state.get("season"),
                "episode": best_ep[1] if best_ep[1] > 0 else prev_state.get("episode"),
                "full_season": is_full if curr_ep >= prev_ep else bool(prev_state.get("full_season", False)),
                "added_date": added_date or prev_state.get("added_date", ""),
                "tmdb_poster": tmdb_poster or prev_state.get("tmdb_poster", ""),
                "updated_at": now_iso,
            }

    remaining_metas = [m for m in existing_metas if m["id"] not in promoted_ids]
    final_metas = (promoted_metas + remaining_metas)[:MAX_ITEMS]
    return final_metas, promoted_metas


def main():
    parser = argparse.ArgumentParser(description="Türkçe Dublaj Dizi Kataloğu Güncelleyici")
    parser.add_argument("--dry-run", action="store_true", help="Dosyalara yazmadan test çalıştırması yap")
    args = parser.parse_args()

    token = os.environ.get("TMDB_TOKEN", "").strip()
    if not token and not args.dry_run:
        raise SystemExit("TMDB_TOKEN ortam değişkeni bulunamadı!")

    site_lists = [
        scrape_filmmodu_series(),
        scrape_dizilla_series(),
        scrape_hdfilmcehennemi_series(),
        scrape_diziyou_series(),
        scrape_setfilmizle_series(),
    ]

    if args.dry_run:
        for lst in site_lists:
            if not lst:
                continue
            src = lst[0]["source"]
            print(f"\n--- {src} (ilk 10) ---")
            for idx, it in enumerate(lst[:10], 1):
                ep = (
                    f"S{it['season']:02d}E{it['episode']:02d}"
                    if it.get("season") and it.get("episode")
                    else "S??E??"
                )
                bc = it.get("batch_count") or 1
                bc_note = f" (toplu: {bc} bölüm)" if bc > 1 else ""
                print(
                    f"  {idx:2d}. {it['title']} ({it.get('year') or '?'}) | {ep}{bc_note} | {it.get('added_date') or '-'}"
                )
        if not token:
            print("\n[--dry-run] TMDB_TOKEN yok; TMDB çözümleme ve yazma adımı atlandı.")
            return

    existing_metas = load_json(CATALOG_PATH, {"metas": []}).get("metas", [])
    series_state = load_json(SERIES_STATE_PATH, {})
    imdb_cache = load_json(IMDB_CACHE_PATH, {})

    final_metas, promoted_metas = process_series_catalog(
        site_lists=site_lists,
        existing_metas=existing_metas,
        series_state=series_state,
        imdb_cache=imdb_cache,
        token=token,
        dry_run=args.dry_run,
    )

    if args.dry_run:
        print(f"\n[--dry-run] Üste çıkacak: {len(promoted_metas)} | Toplam: {len(final_metas)} (dosyaya yazılmadı)")
        return

    cleanup_unused_posters({m.get("poster", "") for m in final_metas})
    save_json(CATALOG_PATH, {"metas": final_metas})
    save_json(SERIES_STATE_PATH, series_state)
    save_json(IMDB_CACHE_PATH, imdb_cache)
    print(f"\nDiziler tamamlandı! Üste çıkan: {len(promoted_metas)} | Toplam: {len(final_metas)}")


if __name__ == "__main__":
    main()
