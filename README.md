# Armenia & Indonesia News Bot (`@ArmeniaUpdateID`)

An automated, zero-cost Python 3.11 Telegram news bot powered by **Google Gemini** and **GitHub Actions**—built for Indonesians living in Armenia.

## What It Does

Runs **three independently toggleable news pipelines** in [config.yaml](config.yaml):

1. **🇦🇲 Armenia General News (`general`)** — Aggregates `News.am`, `Armenpress`, `Hetq`, and `OC Media` (politics, economy, security, diplomacy, visas/flights), filtering out sports/celebrity/archaeology fluff.
2. **🇦🇲 Armenia Crime & Public Safety (`crime`)** — Aggregates Google News Armenia crime queries and `Hetq` investigative reporting (fraud, scams, gambling/casino raids, corruption, arrests) with allegation-safe Indonesian wording (`diduga`, `menurut kepolisian`).
3. **🇮🇩 Major Indonesia News (`indonesia`)** — Aggregates `Antara News`, `CNN Indonesia`, `Tempo`, `Detik`, and `CNBC Indonesia` so Indonesians in Armenia don't miss major national news (government policy, economy/rupiah/BI, disasters, KPK/legal updates, Kemlu/WNI/passport/flights), while blocking gossip/zodiac/clickbait.

### Key Upgrades
- **1-Call Batch Gemini Triage:** Ranks up to 30 prefiltered candidates in a single Gemini request against the last 20 published headlines—eliminating cross-outlet duplicates and picking only the highest-impact stories (`importance >= 6`).
- **Full Lead-Text + Redirect Resolution:** Resolves Google News redirect wrappers and extracts clean lead paragraphs + media in a single fetch for winning articles, giving Gemini real facts instead of 1-sentence RSS snippets.
- **3-Tier Premium Visual Delivery (Never a Plain Text Wall):**
  1. **Video:** Direct `.mp4`/`.webm`/`.mov` clips are sent via `sendVideo` (with embedded YouTube/Vimeo surfaced via a **`🎬 Tonton Video`** inline button).
  2. **Source Photo:** Extracts photos from RSS enclosures, `og:image`/`twitter:image`, JSON-LD `NewsArticle.image`, and `<article><img>` tags; if Telegram cannot fetch a publisher's remote image directly, the bot downloads and uploads the image bytes itself.
  3. **Auto-Generated 1280×720 HD Editorial Poster:** If a story has neither video nor a usable source photo (and for every Daily Digest), the bot generates a dark-mode broadcast poster card (with Armenia/Indonesia top accent strip, category theme palette, bold Indonesian headline, lead excerpt, source/date stamp, and `@ArmeniaUpdateID` branding) via Pillow.
- **Broadcast-Style Telegram Layout:** Uses `<code>` category/source pills, native Telegram `<blockquote>` for the lead takeaway, clean attribution links, and inline buttons (**`📰 Baca Sumber Asli`** + **`🎬 Tonton Video`**).
- **Quiet Hours & Daily Digest:** Sends non-breaking news silently during configured night hours (`23:00–06:00` WIB), and publishes an automated evening **`🗞️ Ringkasan Berita Hari Ini`** roundup at `13:00 UTC` (`17:00 Yerevan` / `20:00 WIB`).
- **Clean Git History:** Persists `data/sent_articles.json` on a dedicated `bot-state` branch instead of cluttering `main`.

---

## Deploying to GitHub (Free on GitHub Actions)

### 1. Rotate / Create Credentials & Add Bot to Both Destinations
- **Telegram Bot Token:** Open `@BotFather` in Telegram → create a bot (or `/revoke` if an older token was ever exposed).
- **Add Bot to Channel (`@ArmeniaUpdateID`):** Add the bot as an **Admin** with **Post Messages** permission.
- **Add Bot to Group Topic (`@OrangIndonesiadiArmenia` → `News Update ID-AM`, topic `2351`):** Add the bot to `@OrangIndonesiadiArmenia` as an **Admin** (or member with permission to send messages, photos, and videos in topics). Both destinations are pre-configured under `telegram_targets` in [config.yaml](config.yaml).
- **Gemini API Key:** Generate an API key in [Google AI Studio](https://aistudio.google.com/apikey).

### 2. Push to Your GitHub Repository
Create a new repository on GitHub (e.g., `armenia-news-bot`), then push from this folder:

```bash
git init
git branch -M main
git add .
git commit -m "Initial Armenia & Indonesia News Bot"
git remote add origin https://github.com/<YOUR_GITHUB_USERNAME>/armenia-news-bot.git
git push -u origin main
```

*(Note: `.gitignore` automatically excludes `.env`, `.venv/`, `*.rar`, and `*.zip` so secrets and backup archives are never uploaded.)*

### 3. Add GitHub Actions Secrets
Go to your GitHub repo → **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret Name | Required | Example |
| :--- | :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Yes | `123456789:ABCdef...` |
| `TELEGRAM_CHAT_ID` | Yes | `@ArmeniaUpdateID` |
| `GEMINI_API_KEY` | Yes | `AIzaSy...` |
| `TELEGRAM_ADMIN_CHAT_ID` | Optional | Your personal Telegram numeric chat ID for crash/quota alerts |

### 4. Test Manually Before Letting the Schedule Run
1. Go to the **Actions** tab in your GitHub repository → select **Armenia & Indonesia News Bot**.
2. Click **Run workflow**, set `dry_run: true`, and click **Run workflow**.
3. Check the logs to preview formatted posts without sending anything to Telegram.
4. Once happy, run again with `dry_run: false` (and let the automatic every-2-hours news schedule + evening daily digest take over!).

---

## Local Development & Commands

```bash
# Create virtual environment and install dependencies
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# Copy .env.example -> .env and fill in your keys
cp .env.example .env

# Run the full test suite (unit + Hypothesis property tests)
pytest -v

# Dry-run all pipelines (Armenia General + Crime + Indonesia)
python main.py --dry-run

# Dry-run only the Indonesia pipeline
python main.py --dry-run --pipeline indonesia

# Preview the Daily Digest
python main.py --digest --dry-run
```

## Customizing Settings

Edit [config.yaml](config.yaml) to:
- Switch `gemini_model` (e.g., `"gemini-2.5-flash"` or `"gemini-3-flash-preview"`).
- Enable/disable individual pipelines (`general`, `crime`, `indonesia`) or adjust `max_publish` / `feed_urls` / `keywords`.
- Tune `triage.min_importance`, `quiet_hours`, `image.include_video`, or `footer.text`.

### Curated eyewitness videos from Indonesia and Armenia

Add one entry per approved clip to `data/citizen_videos.json`. The regular news
run finishes the existing RSS and poster pipeline first, then sends at
most one extra curated clip. RSS and poster limits still apply to RSS stories.
Keep the queue empty when no clip is ready.

```json
[
  {
    "country": "AM",
    "recorded_at": "2026-12-03T09:15:00+04:00",
    "location": "Yerevan, Armenia",
    "headline": "Judul berita dalam bahasa Indonesia",
    "summary": "Jelaskan kejadian, dampaknya, dan informasi praktis untuk pembaca.",
    "credit": "Nama atau akun perekam",
    "source_url": "https://example.org/original-post",
    "video_url": "https://example.org/approved-clip.mp4",
    "reuse_approved": false
  }
]
```

Use `AM` for Armenia and `ID` for Indonesia. Enter the recording time
with its UTC offset. Replace the example URLs with the original post and a
direct HTTPS URL for an approved MP4 that Telegram can fetch. Set
`reuse_approved` to `true` after verifying the location, time, source, and
permission to republish. Clips older than 48 hours and clips already sent
for the same source URL are skipped. Keep media URLs publicly readable and
free of credentials. The Telegram sender retries eligible failures using
its existing retry policy. A failed video does not fall back to a text post.

For a preview run `python main.py --dry-run --pipeline all`.
