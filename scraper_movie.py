import argparse
import os
import re
import time
from datetime import datetime, timezone
from itertools import zip_longest

from bs4 import BeautifulSoup
from curl_cffi import requests

from catalog_utils import (
    IMDB_CACHE_PATH,
    load_json,
    normalize_title,
    save_json,
    tmdb_get,
    warn_source_empty,
)

CATALOG_PATH = "catalog/movie/son_eklenen_filmler.json"
MOVIE_STATE_PATH = "state/movie_state.json"
MIN_YEAR = 2021
MAX_ITEMS = 500
TOP_BUMP_LIMIT = 8
BUMP_COOLDOWN_DAYS = 3

HEADERS = {
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.google.com/",
}


def fetch_html(url):
    try:
        r = requests.get(url, impersonate="chrome124", headers=HEADERS, timeout=25)
        if r.status_code == 200:
            return r.text
        print(f"[UYARI] {url} -> HTTP {r.status_code}")
    except Exception as e:
        print(f"[HATA] {url} -> {e}")
    return None


def extract_year(parts):
    for i, p in enumerate(parts):
        m = re.fullmatch(r"(19\d{2}|20\d{2})", p.strip())
        if m:
            return int(m.group(1)), i
    return None, -1


def scrape_filmmodu():
    html = fetch_html("https://filmmodu.cc/filmizle/turkce-dublaj-filmler-izle")
    if not html:
        warn_source_empty("Filmmodu (Film)")
        return []
    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href in seen:
            continue
        text = " ".join(a.get_text(" | ", strip=True).split())
        if "dk" in text and ("Dublaj" in text or "HD" in text or "4K" in text):
            seen.add(href)
            parts = [p.strip() for p in text.split("|")]
            year, y_idx = extract_year(parts)
            if year and y_idx >= 2:
                results.append(
                    {
                        "tr_title": parts[y_idx - 2],
                        "orig_title": parts[y_idx - 1],
                        "year": year,
                        "source": "filmmodu",
                    }
                )
    print(f"Filmmodu (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("Filmmodu (Film)")
    return results


def scrape_setfilmizle():
    html = fetch_html("https://www.setfilmizle.ltd/turkce-dublaj-filmler/")
    if not html:
        warn_source_empty("Setfilmizle (Film)")
        return []
    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href in seen or "/film/" not in href or href.rstrip("/").endswith("/film"):
            continue
        text = " ".join(a.get_text(" | ", strip=True).split())
        if "Yıl" not in text:
            continue
        seen.add(href)
        parts = [p.strip() for p in text.split("|")]
        year, title = None, ""
        if "Yıl" in parts:
            idx = parts.index("Yıl")
            if idx + 1 < len(parts) and parts[idx + 1].isdigit():
                year = int(parts[idx + 1])
        if "IMDb" in parts:
            idx = parts.index("IMDb")
            if idx >= 1:
                title = parts[idx - 1]
        if title and year:
            results.append(
                {
                    "tr_title": title,
                    "orig_title": "",
                    "year": year,
                    "source": "setfilmizle",
                }
            )
    print(f"Setfilmizle (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("Setfilmizle (Film)")
    return results


def scrape_hdfilmdelisi():
    html = fetch_html("https://hdfilmdelisi1.com/film-kesfet?dil=dublaj")
    if not html:
        warn_source_empty("HDFilmDelisi (Film)")
        return []
    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href in seen or "/film/" not in href or href.rstrip("/").endswith("/film"):
            continue
        text = " ".join(a.get_text(" | ", strip=True).split())
        parts = [p.strip() for p in text.split("|")]
        year, _ = extract_year(parts)
        if year and len(parts) >= 2 and parts[0] not in ("", "★", "•"):
            seen.add(href)
            results.append(
                {
                    "tr_title": parts[0],
                    "orig_title": parts[1] if parts[1] not in ("★", "•") else "",
                    "year": year,
                    "source": "hdfilmdelisi",
                }
            )
    print(f"HDFilmDelisi (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("HDFilmDelisi (Film)")
    return results


def scrape_hdfilmcehennemi():
    html = fetch_html("https://www.hdfilmcehennemi2.biz/turkce-dublaj/")
    if not html:
        warn_source_empty("HDFilmCehennemi (Film)")
        return []
    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href in seen or any(x in href for x in ["/tur/", "/kategori/", "/dizi-izle/"]):
            continue
        text = " ".join(a.get_text(" | ", strip=True).split())
        parts = [p.strip() for p in text.split("|")]
        if len(parts) >= 4 and parts[-1] == "Film":
            year, _ = extract_year(parts)
            title = parts[-2]
            if year and title:
                seen.add(href)
                results.append(
                    {
                        "tr_title": title,
                        "orig_title": "",
                        "year": year,
                        "source": "hdfilmcehennemi",
                    }
                )
    print(f"HDFilmCehennemi (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("HDFilmCehennemi (Film)")
    return results


def scrape_fullhdfilmizlesene():
    """Scrape latest dubbed movies from FullHDFilmizlesene."""
    html = fetch_html("https://www.fullhdfilmizlesene.now/filmizle/turkce-dublaj-filmler-1")
    if not html:
        warn_source_empty("FullHDFilmizlesene (Film)")
        return []
    soup = BeautifulSoup(html, "html.parser")
    results, seen = [], set()
    for card in soup.select("li.film"):
        a = card.select_one("a.tt[href]") or card.find("a", href=True)
        if not a:
            continue
        href = a["href"]
        if href in seen:
            continue
        tr_el = card.select_one(".film-title")
        orig_el = card.select_one(".kt")
        yil_el = card.select_one(".film-yil")
        tr_title = tr_el.get_text(" ", strip=True) if tr_el else ""
        orig_title = orig_el.get_text(" ", strip=True) if orig_el else ""
        yil_raw = yil_el.get_text(strip=True) if yil_el else ""
        m = re.search(r"(19\d{2}|20\d{2})", yil_raw)
        year = int(m.group(1)) if m else None
        if tr_title and year:
            seen.add(href)
            results.append(
                {
                    "tr_title": tr_title,
                    "orig_title": orig_title,
                    "year": year,
                    "source": "fullhdfilmizlesene",
                }
            )
    print(f"FullHDFilmizlesene (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("FullHDFilmizlesene (Film)")
    return results


def scrape_webteizle():
    """Scrape latest dubbed movies from Webteizle /yeni-filmler (strictly filtered to /izle/dublaj/)."""
    urls = [
        "https://webteizle.info/yeni-filmler",
        "https://webteizle.info/yeni-filmler/2",
    ]
    results, seen = [], set()
    for idx, url in enumerate(urls):
        if idx > 0:
            time.sleep(0.3)
        html = fetch_html(url)
        if not html:
            continue
        soup = BeautifulSoup(html, "html.parser")
        for card in soup.select("div.card.golgever"):
            dub_a = card.select_one('a[href*="/izle/dublaj/"]')
            if not dub_a:
                continue
            href = dub_a["href"]
            if href in seen:
                continue
            name_el = card.select_one(".filmname")
            year_el = card.select_one(".year")
            tr_title = name_el.get_text(" ", strip=True) if name_el else ""
            year_raw = year_el.get_text(strip=True) if year_el else ""
            m = re.search(r"(19\d{2}|20\d{2})", year_raw)
            year = int(m.group(1)) if m else None

            orig_title = ""
            a_img = card.select_one("a.image")
            if a_img:
                raw_title = (a_img.get("title") or "").replace("\xa0", " ").strip()
                cleaned = re.sub(
                    r"\s*(?:1080p|720p|4K)?\s*izle\s*$",
                    "",
                    raw_title,
                    flags=re.IGNORECASE,
                ).strip()
                if " - " in cleaned:
                    candidate_orig = cleaned.split(" - ", 1)[1].strip()
                    if candidate_orig and candidate_orig.lower() != tr_title.lower():
                        orig_title = candidate_orig

            if tr_title and year:
                seen.add(href)
                results.append(
                    {
                        "tr_title": tr_title,
                        "orig_title": orig_title,
                        "year": year,
                        "source": "webteizle",
                    }
                )
    print(f"Webteizle (Film): {len(results)} bulundu")
    if not results:
        warn_source_empty("Webteizle (Film)")
    return results


def _movie_cache_keys(item):
    keys = []
    year = item["year"]
    primary = item.get("orig_title") or item.get("tr_title") or ""
    if primary:
        keys.append(f"movie|{normalize_title(primary)}|{year}")
    tr_title = item.get("tr_title") or ""
    if tr_title:
        k_tr = f"movie|{normalize_title(tr_title)}|{year}"
        if k_tr not in keys:
            keys.append(k_tr)
    return keys


def resolve_tmdb_meta(item, token, imdb_cache, existing_by_id):
    """Resolve scraped movie to Stremio meta dict using IMDb cache and TMDB API."""
    cache_keys = _movie_cache_keys(item)
    cached_tmdb_id = None
    for ck in cache_keys:
        cached = imdb_cache.get(ck)
        if isinstance(cached, dict):
            cached_id = cached.get("id")
            if cached_id and cached_id in existing_by_id:
                return dict(existing_by_id[cached_id])
            cached_tmdb_id = cached.get("tmdb_id")
            if cached_tmdb_id:
                break

    if not token:
        return None

    tmdb_id = cached_tmdb_id
    if not tmdb_id:
        queries = []
        if item["orig_title"]:
            queries.append(item["orig_title"])
        if item["tr_title"] and item["tr_title"] not in queries:
            queries.append(item["tr_title"])

        for q in queries:
            data = tmdb_get(
                "/search/movie",
                token,
                {"query": q, "year": item["year"], "language": "tr-TR"},
            )
            if data and data.get("results"):
                tmdb_id = data["results"][0]["id"]
                break
            data = tmdb_get(
                "/search/movie", token, {"query": q, "language": "tr-TR"}
            )
            if data and data.get("results"):
                for res in data["results"][:3]:
                    rel = res.get("release_date", "")[:4]
                    if rel.isdigit() and abs(int(rel) - item["year"]) <= 1:
                        tmdb_id = res["id"]
                        break
            if tmdb_id:
                break

    if not tmdb_id:
        return None

    details = tmdb_get(
        f"/movie/{tmdb_id}",
        token,
        {"append_to_response": "external_ids", "language": "tr-TR"},
    )
    if not details:
        return None

    imdb_id = details.get("imdb_id") or details.get("external_ids", {}).get("imdb_id")
    if not imdb_id or not imdb_id.startswith("tt"):
        return None

    release_year_str = (details.get("release_date") or str(item["year"]))[:4]
    if release_year_str.isdigit() and int(release_year_str) < MIN_YEAR:
        return None

    meta = {
        "id": imdb_id,
        "type": "movie",
        "name": details.get("title") or item["tr_title"],
        "releaseInfo": release_year_str,
        "imdbRating": f"{details.get('vote_average', 0):.1f}",
        "genres": [g["name"] for g in details.get("genres", [])],
        "description": details.get("overview") or "",
    }
    if details.get("poster_path"):
        meta["poster"] = f"https://image.tmdb.org/t/p/w500{details['poster_path']}"
    if details.get("backdrop_path"):
        meta["background"] = (
            f"https://image.tmdb.org/t/p/original{details['backdrop_path']}"
        )
    if details.get("runtime"):
        meta["runtime"] = f"{details['runtime']} dk"

    cache_val = {"id": imdb_id, "tmdb_id": tmdb_id}
    for ck in cache_keys:
        imdb_cache[ck] = cache_val
    time.sleep(0.15)
    return meta


def _parse_iso_utc(ts: str):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def process_movie_catalog(
    site_lists,
    existing_metas,
    movie_state,
    imdb_cache,
    token="",
    dry_run=False,
    now=None,
):
    """Merge scraped movies, promote new and front-page re-entered movies, update state."""
    now_dt = now or datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    existing_by_id = {m["id"]: m for m in existing_metas}

    prev_sources = movie_state.get("sources") or {}
    prev_all_ids = set().union(*prev_sources.values()) if prev_sources else set()
    last_seen = movie_state.setdefault("last_seen", {})
    initialized = bool(movie_state.get("initialized"))

    annotated_lists = []
    for lst in site_lists:
        ann = []
        for pos, item in enumerate(lst):
            if item and item["year"] >= MIN_YEAR:
                copy_item = dict(item)
                copy_item["pos"] = pos
                ann.append(copy_item)
        annotated_lists.append(ann)

    combined = []
    for group in zip_longest(*annotated_lists):
        for item in group:
            if item:
                combined.append(item)

    merged_by_id = {}
    ordered_ids = []
    source_resolved_ids = {}

    for item in combined:
        meta = resolve_tmdb_meta(item, token, imdb_cache, existing_by_id)
        if not meta:
            continue
        imdb_id = meta["id"]
        src = item["source"]
        pos = item["pos"]
        src_list = source_resolved_ids.setdefault(src, [])
        if imdb_id not in src_list:
            src_list.append(imdb_id)

        if imdb_id not in merged_by_id:
            merged_by_id[imdb_id] = {
                "meta": meta,
                "best_pos": pos,
                "source": src,
            }
            ordered_ids.append(imdb_id)
        else:
            if pos < merged_by_id[imdb_id]["best_pos"]:
                merged_by_id[imdb_id]["best_pos"] = pos
                merged_by_id[imdb_id]["source"] = src

    promoted_metas = []
    promoted_ids = set()

    for imdb_id in ordered_ids:
        entry = merged_by_id[imdb_id]
        meta = entry["meta"]
        best_pos = entry["best_pos"]
        src = entry["source"]

        is_new = imdb_id not in existing_by_id
        prev_seen_dt = _parse_iso_utc(last_seen.get(imdb_id, ""))
        cooldown_ok = (
            prev_seen_dt is None or (now_dt - prev_seen_dt).days >= BUMP_COOLDOWN_DAYS
        )
        is_bumped = (
            not is_new
            and initialized
            and imdb_id not in prev_all_ids
            and best_pos < TOP_BUMP_LIMIT
            and cooldown_ok
        )

        if is_new or is_bumped:
            promoted_ids.add(imdb_id)
            promoted_metas.append(meta)
            tag = "YENİ FİLM" if is_new else "GÜNCELLENEN FİLM"
            print(
                f"[{tag}] {meta['name']} ({meta['releaseInfo']}) - {imdb_id} [{src}]"
            )

    if not dry_run:
        sources_state = movie_state.setdefault("sources", {})
        for src, ids in source_resolved_ids.items():
            if ids:
                sources_state[src] = ids
        for imdb_id in ordered_ids:
            last_seen[imdb_id] = now_iso
        movie_state["initialized"] = True

    remaining_metas = [m for m in existing_metas if m["id"] not in promoted_ids]
    final_metas = (promoted_metas + remaining_metas)[:MAX_ITEMS]
    return final_metas, promoted_metas


def main():
    parser = argparse.ArgumentParser(description="Türkçe Dublaj Film Kataloğu Güncelleyici")
    parser.add_argument(
        "--dry-run", action="store_true", help="Dosyalara yazmadan test çalıştırması yap"
    )
    args = parser.parse_args()

    token = os.environ.get("TMDB_TOKEN", "").strip()
    if not token and not args.dry_run:
        raise SystemExit("TMDB_TOKEN ortam değişkeni bulunamadı!")

    site_lists = [
        scrape_filmmodu(),
        scrape_fullhdfilmizlesene(),
        scrape_webteizle(),
        scrape_setfilmizle(),
        scrape_hdfilmdelisi(),
        scrape_hdfilmcehennemi(),
    ]

    if args.dry_run:
        for lst in site_lists:
            if not lst:
                continue
            src = lst[0]["source"]
            print(f"\n--- {src} (ilk 5) ---")
            for idx, it in enumerate(lst[:5], 1):
                orig = f" / {it['orig_title']}" if it.get("orig_title") else ""
                print(f"  {idx:2d}. {it['tr_title']}{orig} ({it['year']})")
        if not token:
            print("\n[--dry-run] TMDB_TOKEN yok; TMDB çözümleme ve yazma adımı atlandı.")
            return

    existing_metas = load_json(CATALOG_PATH, {"metas": []}).get("metas", [])
    movie_state = load_json(
        MOVIE_STATE_PATH, {"initialized": False, "sources": {}, "last_seen": {}}
    )
    imdb_cache = load_json(IMDB_CACHE_PATH, {})

    final_metas, promoted_metas = process_movie_catalog(
        site_lists=site_lists,
        existing_metas=existing_metas,
        movie_state=movie_state,
        imdb_cache=imdb_cache,
        token=token,
        dry_run=args.dry_run,
    )

    if args.dry_run:
        print(
            f"\n[--dry-run] Üste çıkacak: {len(promoted_metas)} | Toplam: {len(final_metas)} (dosyaya yazılmadı)"
        )
        return

    save_json(CATALOG_PATH, {"metas": final_metas})
    save_json(MOVIE_STATE_PATH, movie_state)
    save_json(IMDB_CACHE_PATH, imdb_cache)
    print(
        f"\nFilmler tamamlandı! Üste çıkan: {len(promoted_metas)} | Toplam: {len(final_metas)}"
    )


if __name__ == "__main__":
    main()
