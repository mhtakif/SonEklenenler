# Proje Adı: WebKatalogKaynak (GitHub: mhtakif/SonEklenenler)

## 1. Proje Amacı
Stremio ve Nuvio medya oynatıcılarıyla uyumlu, **GitHub Pages** üzerinden yayınlanan statik bir **Türkçe Dublaj Son Eklenen Film & Dizi Kataloğu** eklentisi.
- **GitHub Repo:** https://github.com/mhtakif/SonEklenenler
- **Canlı Manifest:** https://mhtakif.github.io/SonEklenenler/manifest.json
- **Lokal Klasör:** `C:\Users\mhtakif\.gemini\antigravity\scratch\SonEklenenler`
- **Teknolojiler:** Python 3.11+, `curl_cffi` (`impersonate="chrome124"`), `BeautifulSoup4`, `Pillow`, TMDB API v3 (`TMDB_TOKEN` GitHub Secret), GitHub Actions (`ubuntu-latest`), GitHub Pages.

## 2. Dosya Yapısı
- `manifest.json` — Stremio/Nuvio eklenti manifesti (`resources: ["catalog"]`, `idPrefixes: ["tt"]`, 2 katalog: `son_eklenen_filmler` ve `son_eklenen_diziler`).
- `catalog_utils.py` — Ortak yardımcılar:
  - Türkçe uyumlu başlık normalizasyonu (`İ→i`, `I→ı`)
  - Sezon/bölüm ayrıştırma (`parse_season_episode`), tarih biçimlendirme (`format_date_tr`, `parse_short_date_tr`)
  - Dizi açıklamasının başına tekil (idempotent) `🆕 ... Türkçe Dublaj` satırı ekleme (`prepend_episode_description`)
  - Pillow ile posterin **üst kısmına** bant ekleme (`generate_episode_poster`): tek/yeni bölümlerde kırmızı çizgi + `X.Sezon Y.Bölüm`, tam sezonlarda altın sarısı çizgi + `Tüm Sezon` (2. sezon ve sonrası `X.Sezon · Tüm`)
  - Kullanılmayan posterleri temizleme (`cleanup_unused_posters`) ve boş kaynak için GitHub Actions `::warning::` uyarısı (`warn_source_empty`)
- `scraper_movie.py` — 6 kaynak siteden Türkçe dublaj filmleri çeker (`MIN_YEAR = 2021`, `MAX_ITEMS = 500`, `--dry-run` destekli).
- `scraper_series.py` — 3 kaynak siteden Türkçe dublaj dizileri çeker (`MIN_YEAR = 2021`, `MAX_ITEMS = 500`, `--dry-run` destekli).
- `.github/workflows/update_catalog.yml` — Her saat başı (`0 * * * *`) + manuel (`workflow_dispatch`) çalışır; `concurrency` korumalı, `fonts-dejavu-core` + `curl_cffi beautifulsoup4 pillow` kurar, `catalog/`, `state/` ve `posters/` klasörlerini `git add -A` ile commit/push eder.
- `catalog/movie/son_eklenen_filmler.json` — Aktif film kataloğu (91 film).
- `catalog/series/son_eklenen_diziler.json` — Aktif dizi kataloğu (55 dizi).
- `state/imdb_cache.json` — Başlık+yıl → IMDb/TMDB ID önbelleği (gereksiz TMDB çağrılarını önler).
- `state/series_state.json` — Her dizinin son görülen `(season, episode)`, `full_season` durumu ve **orijinal temiz `tmdb_poster` URL'si** (posterin üst üste basılmasını önler).
- `state/movie_state.json` — Kaynak bazlı ilk sayfa film ID'leri (`sources`) ve `last_seen` zaman damgaları.
- `posters/*.jpg` — Üst bantlı üretilmiş dizi posterleri (34 dosya, `tt..._SxxEyy.jpg` veya `tt..._SxxEyy_full.jpg`).

## 3. Temel Çalışma Mantığı
- **Dizilerde öne çıkarma (bump):** Bir dizi yeni eklendiyse veya önceki kayıtlı `(season, episode)` değerinden daha yeni bir dublaj bölümü geldiyse listenin en üstüne taşınır, yeni posteri üretilir, eski posteri silinir.
- **Tüm Sezon algılama (`check_is_full_season`):** HDFilmCehennemi `batch_count` bilgisi + TMDB sezon `episode_count` ve tüm bölümlerin aynı gün (`≤ 1 gün`) yayınlanma kontrolüyle otomatik `Tüm Sezon` rozeti basılır.
- **Filmlerde öne çıkarma (bump):** Yeni filmler her zaman en üste eklenir. Mevcut bir film tüm kaynakların ilk sayfasından düştükten en az 3 gün sonra (`BUMP_COOLDOWN_DAYS = 3`) herhangi bir sitenin ilk 8 sırasında (`TOP_BUMP_LIMIT = 8`) yeniden belirirse (ör. kalite güncellemesi) tekrar üste çıkar. Bir site geçici olarak `0` dönerse önceki listesi silinmez (yanlış bump oluşmaz).

## 4. Aktif Kaynak Siteler (GitHub Actions / ABD Runner'dan Doğrulandı)
**Film (6 kaynak):**
1. `filmmodu.cc/filmizle/turkce-dublaj-filmler-izle`
2. `fullhdfilmizlesene.now/filmizle/turkce-dublaj-filmler-1`
3. `webteizle.info/yeni-filmler` (1–2. sayfa, yalnızca `/izle/dublaj/` bağlantılı kartlar)
4. `setfilmizle.ltd/turkce-dublaj-filmler/`
5. `hdfilmdelisi1.com/film-kesfet?dil=dublaj`
6. `hdfilmcehennemi2.biz/turkce-dublaj/`

**Dizi (3 kaynak):**
1. `filmmodu.cc/yabanci-dizi-izle-hd` (1. sayfa + CSRF/AJAX `/diziler/bolum-veri` 2–3. sayfa)
2. `hdfilmcehennemi2.biz/dizi-izle/` (gömülü `episodes` JSON'u, `language_badges` içinde `"tr"`, `batch_count` ile son bölüm hesabı)
3. `setfilmizle.ltd/turkce-dublaj-diziler/` (not: `Sezon > 1` iken site tüm sezonların toplam bölümünü yazdığı için yalnızca `Sezon == 1` iken bölüm numarası alınır)

## 5. Elenen / Engellenen Siteler (Tekrar Denemeye Gerek Yok)
- **GitHub Actions (ABD/Azure IP) Cloudflare 403 engeli:** `dizilla.la`, `diziyou.love`, `roketdizi.life`, `ybncidizi.com` (Türkiye'den açılıyor ama GitHub runner'ından 403 dönüyor).
- **Lokal dahil Cloudflare challenge 403:** `jetfilmizle.eu`, `filmmakinesi.to`.
- **İçerik / sıralama uyumsuzluğu:** `diziboxizle.com` (altyazı ağırlıklı / hatalı sıralama), `hdfilmizle.to` (eski/güncellenmeyen içerik), `hdfilmdelisi1.com/diziler` (bölüm kartlarında dublaj ayrımı yok).

## 6. Lokal Test Komutları
```bash
python -B -m py_compile catalog_utils.py scraper_movie.py scraper_series.py
python -B scraper_movie.py --dry-run
python -B scraper_series.py --dry-run
```
*(Lokal ortamda `TMDB_TOKEN` yoksa `--dry-run` yalnızca scraping ve ayrıştırmayı test eder, dosyalara yazmaz. Tam canlı çalışma GitHub Actions üzerinden `TMDB_TOKEN` secret ile yürütülür.)*
