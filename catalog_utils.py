import json
import os
import re
from datetime import date, datetime, timezone
from io import BytesIO

from curl_cffi import requests
from PIL import Image, ImageDraw, ImageFont

PAGES_BASE_URL = "https://mhtakif.github.io/SonEklenenler"
IMDB_CACHE_PATH = "state/imdb_cache.json"
POSTERS_DIR = "posters"

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/calibrib.ttf",
]


def normalize_title(text: str) -> str:
    """Turkish-safe normalization for title comparison and cache keys."""
    if not text:
        return ""
    s = text.replace("İ", "i").replace("I", "ı").lower()
    s = re.sub(r"[^a-z0-9çğıöşü]+", " ", s)
    return " ".join(s.split())


def load_json(path: str, default):
    """Load JSON file if it exists, otherwise return default."""
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data):
    """Save JSON file with UTF-8 encoding, creating parent directories as needed."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def warn_source_empty(source_name: str):
    """Emit a GitHub Actions warning when a scraper yields 0 items."""
    print(
        f"::warning title=Kaynak Bos::{source_name} 0 sonuc dondurdu "
        "(domain veya HTML yapisi degismis olabilir)"
    )


def tmdb_get(endpoint: str, token: str, params=None):
    """Query TMDB v3 API and return parsed JSON or None on failure."""
    url = f"https://api.themoviedb.org/3{endpoint}"
    headers = {"Authorization": f"Bearer {token}", "accept": "application/json"}
    try:
        r = requests.get(url, headers=headers, params=params, timeout=15)
        return r.json() if r.status_code == 200 else None
    except Exception as e:
        print(f"[HATA] TMDB {endpoint} -> {e}")
        return None


def parse_season_episode(text: str = "", href: str = ""):
    """Extract (season, episode) tuple from Turkish text or episode URL path."""
    if text:
        m = re.search(r"(\d+)\.\s*Sezon\s+(\d+)\.\s*Bölüm", text, re.IGNORECASE)
        if m:
            return int(m.group(1)), int(m.group(2))
    if href:
        m = re.search(r"/sezon-(\d+)/bolum-(\d+)", href, re.IGNORECASE)
        if m:
            return int(m.group(1)), int(m.group(2))
        m = re.search(r"-(\d+)-sezon-(\d+)-bolum", href, re.IGNORECASE)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


_TR_MONTHS = {
    "oca": 1,
    "şub": 2,
    "mar": 3,
    "nis": 4,
    "may": 5,
    "haz": 6,
    "tem": 7,
    "ağu": 8,
    "eyl": 9,
    "eki": 10,
    "kas": 11,
    "ara": 12,
}


def parse_short_date_tr(text: str, today: date | None = None) -> str:
    """Parse short Turkish dates like '6 Ara' into DD.MM.YYYY, inferring year."""
    if not text or not isinstance(text, str):
        return ""
    m = re.search(r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)", text.strip())
    if not m:
        return ""
    day = int(m.group(1))
    mon_key = m.group(2).replace("İ", "i").replace("I", "ı").lower()[:3]
    month = _TR_MONTHS.get(mon_key)
    if not month or not (1 <= day <= 31):
        return ""
    ref = today or datetime.now(timezone.utc).date()
    year = ref.year - 1 if (month, day) > (ref.month, ref.day) else ref.year
    return f"{day:02d}.{month:02d}.{year}"


def format_date_tr(iso_str) -> str:
    """Convert an ISO date/datetime prefix (YYYY-MM-DD...) to DD.MM.YYYY."""
    if not iso_str or not isinstance(iso_str, str):
        return ""
    m = re.match(r"^\s*(\d{4})-(\d{2})-(\d{2})", iso_str)
    if not m:
        return ""
    year, month, day = m.group(1), m.group(2), m.group(3)
    return f"{day}.{month}.{year}"


def prepend_episode_description(
    description: str,
    season: int,
    episode: int,
    date_str: str = "",
    full_season: bool = False,
) -> str:
    """Prepend latest episode badge line to series description idempotently."""
    clean_desc = re.sub(r"^🆕[^\n]*\n*", "", description or "").lstrip()
    if full_season:
        header = f"🆕 {season}. Sezon Tüm Bölümler ({episode} Bölüm) Türkçe Dublaj"
    else:
        header = f"🆕 {season}. Sezon {episode}. Bölüm Türkçe Dublaj"
    if date_str:
        header += f" · {date_str}"
    return f"{header}\n\n{clean_desc}" if clean_desc else header


def load_bold_font(size: int):
    """Load the first available Turkish-capable bold TrueType font."""
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    print("[UYARI] Türkçe uyumlu bold font bulunamadı, varsayılan font kullanılıyor")
    return ImageFont.load_default()


def generate_episode_poster(
    tmdb_poster_url: str,
    imdb_id: str,
    season: int,
    episode: int,
    out_dir: str = POSTERS_DIR,
    out_filename: str | None = None,
    full_season: bool = False,
) -> str | None:
    """Download TMDB poster and overlay a top 'S.Sezon E.Bölüm' or 'Tüm Sezon' banner."""
    if not tmdb_poster_url:
        return None
    try:
        r = requests.get(tmdb_poster_url, timeout=20)
        if r.status_code != 200 or not r.content:
            print(f"[UYARI] Poster indirilemedi ({r.status_code}): {tmdb_poster_url}")
            return None
        img = Image.open(BytesIO(r.content)).convert("RGBA")
    except Exception as e:
        print(f"[UYARI] Poster açılırken hata ({tmdb_poster_url}): {e}")
        return None

    w, h = img.size
    if w != 500:
        new_h = max(1, round(h * (500 / w)))
        img = img.resize((500, new_h), Image.Resampling.LANCZOS)
        w, h = img.size

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    bar_h = max(76, int(h * 0.115))
    stripe_h = 4
    content_h = bar_h - stripe_h

    # Solid dark banner background at top + crisp accent stripe below it
    draw.rectangle([(0, 0), (w, content_h)], fill=(12, 14, 22, 236))
    stripe_color = (245, 158, 11, 255) if full_season else (229, 9, 20, 255)
    draw.rectangle([(0, content_h), (w, bar_h)], fill=stripe_color)

    # Soft downward gradient fade below the stripe
    fade_h = 36
    fade_end = min(h, bar_h + fade_h)
    for y_pos in range(bar_h, fade_end):
        ratio = 1.0 - (y_pos - bar_h) / max(1, fade_h)
        alpha = int(155 * ratio)
        draw.line([(0, y_pos), (w, y_pos)], fill=(12, 14, 22, alpha))

    if full_season:
        label = "Tüm Sezon" if season == 1 else f"{season}.Sezon · Tüm"
    else:
        label = f"{season}.Sezon {episode}.Bölüm"

    max_text_w = w - 36
    font = load_bold_font(42)
    bbox = draw.textbbox((0, 0), label, font=font)
    for size in range(42, 21, -2):
        font = load_bold_font(size)
        bbox = draw.textbbox((0, 0), label, font=font)
        if (bbox[2] - bbox[0]) <= max_text_w:
            break

    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    x = (w - text_w) / 2 - bbox[0]
    y = (content_h - text_h) / 2 - bbox[1]

    draw.text((x + 2, y + 2), label, font=font, fill=(0, 0, 0, 220))
    draw.text((x, y), label, font=font, fill=(255, 255, 255, 255))

    combined = Image.alpha_composite(img, overlay).convert("RGB")
    suffix = "_full" if full_season else ""
    filename = out_filename or f"{imdb_id}_S{season:02d}E{episode:02d}{suffix}.jpg"
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, filename)
    combined.save(out_path, format="JPEG", quality=85, optimize=True)
    return filename


def cleanup_unused_posters(active_poster_urls: set[str], posters_dir: str = POSTERS_DIR):
    """Remove generated poster images in posters_dir no longer referenced by the catalog."""
    prefix = f"{PAGES_BASE_URL}/posters/"
    active_files = {
        url[len(prefix):]
        for url in active_poster_urls
        if isinstance(url, str) and url.startswith(prefix)
    }
    if not os.path.isdir(posters_dir):
        return
    for name in os.listdir(posters_dir):
        # Kalitesi Yükselenler (yeni_kalite_2023) posterleri (tt..._tN.jpg / tt..._tN_vM.jpg)
        # private repodaki sistem tarafından yönetilir; burada silinmemeli.
        if re.fullmatch(r"tt\d+_t[1-6](?:_v\d+)?\.jpg", name):
            continue
        if name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and name not in active_files:
            os.remove(os.path.join(posters_dir, name))
