# Hark (private podcast generator)

Create one-off podcast episodes from a URL, raw text, or an uploaded PDF. A
background worker optionally summarizes the text, generates MP3 audio with
ElevenLabs, stores it, and exposes a token-protected RSS feed you can subscribe
to in any podcast app.

> On **Django + PostgreSQL + django-rq**. Multi-show: each `Show` is a separate
> feed with its own access token; every `Episode` belongs to one show. `Source`
> and `SourceItem` model where a show's content comes from (RSS/email/web) but
> nothing ingests them yet — this batch is data modeling, admin, and routing.

## Architecture

- **Django app** (`hark_project`, `feed`) — HTTP API, RSS, admin, audio serving.
- **django-rq worker** — runs the `process_episode` pipeline.
- **PostgreSQL** — episode persistence.
- **Redis** — RQ job queue.
- **Framework-agnostic modules** (`extractor.py`, `summarizer.py`, `tts.py`,
  `audio.py`, `storage.py`, `rss_feed.py`, `config.py`) — the actual pipeline,
  callable by the worker and unit-tested in isolation.

## API routes

| Method | Path                          | Auth             | Purpose                          |
|--------|-------------------------------|------------------|----------------------------------|
| GET    | `/health`                     | none             | Health check                     |
| GET    | `/rss?token=...`              | Master           | Legacy feed — the default show   |
| GET    | `/feeds/<slug>.xml?token=...` | Show OR Master   | A specific show's RSS feed       |
| GET    | `/audio/<id>.mp3?token=...`   | Show OR Master   | Stream a ready episode's audio   |
| POST   | `/episodes`                   | Master           | Create + enqueue an episode      |
| GET    | `/episodes`                   | Master           | List episodes                    |
| GET    | `/episodes/<id>`              | Master           | Episode detail                   |
| POST   | `/sources/<id>/fetch`         | Master           | Ingest an RSS source's entries   |
| POST   | `/shows/<id>/briefings`       | Master           | Generate a briefing for a show   |
| —      | `/admin/`                     | Django           | Django admin UI                  |
| —      | `/django-rq/`                 | Django           | RQ queue dashboard               |

Supply tokens **either** as a `?token=` query parameter **or** an
`Authorization: Bearer <token>` header.

### Tokens: Master vs. Show

- **Master Token** — `rss.secure_token` in `config.yaml`. Works everywhere: all
  shows, all episodes, the legacy `/rss` feed, and `/episodes` management.
- **Show Token** — each `Show` has its own `secure_token` (a random 32-char
  string, auto-generated, editable in the admin). It grants access to that
  show's `/feeds/<slug>.xml` feed and the audio of that show's episodes — and
  nothing else. Per-show RSS feeds embed the show's token in their `<enclosure>`
  audio URLs, so subscribers never see the master token.

`/rss` and `/episodes` are **master-only** for backward compatibility; `/rss`
returns the feed for the `default` show. Each show's episodes can also be reached
at `/feeds/<slug>.xml` using either that show's token or the master token.

## Configuration

```bash
cp config.example.yaml config.yaml   # then edit secrets
```

`config.example.yaml` documents every option. Key points:

- **`rss.secure_token`** — *required*. The app **refuses to start** if it is
  empty, a known placeholder (`changeme`, `change-me-to-a-long-random-string`),
  or shorter than 16 characters. Generate one with:
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(32))"
  ```
- **`storage.backend`** — `local` (this app streams the files) or `s3` (Storj/S3).
- **`rss.private_audio_urls`** (default `true`) — see below.
- **Postgres credentials** are **not** in `config.yaml`; they come from env vars
  (`POSTGRES_DB/USER/PASSWORD/HOST/PORT`), set in `docker-compose.yml`.

`config.yaml` holds secrets and is gitignored — do not commit it.

### How private audio URLs work

- **`true`** (default, recommended): RSS `<enclosure>` URLs point at
  `/audio/<id>.mp3?token=...`. Django validates the token, checks the episode is
  `ready`, and streams the MP3 from storage. The local media directory is **not**
  served publicly — audio is unreachable without the token. For S3/Storj this
  batch redirects to the stored object URL.
- **`false`**: RSS `<enclosure>` uses the stored public `audio_url`, and Django
  serves the media directory publicly at `/media/`. In this mode, when
  `storage.backend == "local"`, `storage.public_base_url` is required.

  > When `private_audio_urls == true` with local storage, `public_base_url` is
  > **not** required.

## Running with Docker Compose

Compose starts PostgreSQL, Redis, the Django web server (gunicorn), and the
django-rq worker. `web` and `worker` wait for `db` and `redis` to be healthy.
Migrations run automatically on `web` startup. The image includes `ffmpeg`.

```bash
cp config.example.yaml config.yaml   # set a secure rss.secure_token
docker compose up --build
```

The API is then at http://localhost:8000.

### Create a Django superuser (for /admin)

```bash
docker compose exec web python manage.py createsuperuser
```

Then log in at http://localhost:8000/admin/ to manage episodes.

## Running locally (without Docker)

Requires a local PostgreSQL, Redis, and (optionally) ffmpeg.

```bash
pip install -r requirements.txt

# Point Django at your local Postgres:
export POSTGRES_HOST=localhost POSTGRES_DB=hark POSTGRES_USER=hark POSTGRES_PASSWORD=hark

python manage.py migrate
python manage.py createsuperuser

# Terminal 1 — worker
python manage.py rqworker default

# Terminal 2 — web
python manage.py runserver 0.0.0.0:8000
```

`ffmpeg` is optional: when present, MP3 chunks are concatenated cleanly via the
concat demuxer; otherwise the app falls back to raw byte concatenation.

## Shows

Create shows in the Django admin (`/admin/feed/show/`). Each gets a slug and an
auto-generated `secure_token`. Episodes default to the `default` show (created
automatically by the migration); pass `show_id` to target another show. Set a
show's `notification_email` to receive an emailed transcript when a briefing is
generated (see [Email](#email-ingestion--receipts)).

## Sources & briefings

A show can have `Source`s (add them in the admin under a show, or at
`/admin/feed/source/`). A source is either `rss` (a feed URL) or `email` (an
IMAP inbox). The ingestion loop is triggered manually — there is no scheduler.

### From the Django admin (recommended)

- **Sources** list → select sources → **"Fetch selected sources"**. RSS sources
  enqueue `fetch_source`; email sources enqueue `poll_email_source`.
- **Shows** list → select shows → **"Generate briefings for selected shows"**.

### From the API

```bash
MASTER=your-master-token

# Ingest a source (RSS feed or email inbox). Returns 202; the worker does it.
curl -X POST "http://localhost:8000/sources/<source_id>/fetch?token=$MASTER"

# Synthesize the show's un-briefed items into ONE briefing episode.
curl -X POST "http://localhost:8000/shows/<show_id>/briefings?token=$MASTER"
```

`generate_briefing` takes up to 10 newest un-briefed `SourceItem`s, makes a
single LLM call to merge them into one narration script, generates audio, and
creates a ready `Episode` on the show. The episode's show notes list the source
titles and links, and each ingested item is marked `is_briefed` so it isn't
reused. If there are no new items, the job exits without creating an episode.

## Email ingestion & receipts

Configure the `email` block in `config.yaml` (see `config.example.yaml`):

- **IMAP** (`imap_host`, `imap_user`, `imap_pass`, `imap_folder`) powers email
  `Source`s. `poll_email_source` connects, reads `UNSEEN` messages, turns each
  into a `SourceItem` (subject as title, body extracted — HTML is run through the
  article extractor), dedupes by `Message-ID`, and marks the message `SEEN`.
- **SMTP** (`smtp_host`, `from_address`, …) powers briefing receipts. When a
  show has a `notification_email` and SMTP is configured, finishing a briefing
  emails that address the cited sources plus the full transcript.

Both are optional and fail gracefully: an unconfigured/unreachable IMAP server
skips or fails just that job, and without SMTP the app uses Django's console
email backend (no mail sent) — neither crashes the worker or web app.

## Creating an episode

`$TOKEN` here is the **master token**. It goes in the query string or an
`Authorization: Bearer` header — **not** as a form field.

```bash
TOKEN=your-master-token

# From a URL (token as query param), into the default show
curl -X POST "http://localhost:8000/episodes?token=$TOKEN" \
  -F "title=My Episode" \
  -F "source_url=https://example.com/article" \
  -F "summarize=true"

# From raw text (token as Bearer header), into a specific show
curl -X POST http://localhost:8000/episodes \
  -H "Authorization: Bearer $TOKEN" \
  -F "source_text=Some text to narrate." \
  -F "show_id=2"

# From a PDF
curl -X POST http://localhost:8000/episodes \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@document.pdf"

# List episodes
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/episodes
```

Subscribe your podcast app to a show's feed using **that show's** token:
`http://localhost:8000/feeds/<slug>.xml?token=<show_token>`. The legacy
`http://localhost:8000/rss?token=<master_token>` still serves the default show.

## Running tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests use an in-memory SQLite database (`hark_project/test_settings.py`) and are
fully offline — OpenRouter, ElevenLabs, Redis, S3, Postgres, and outbound HTTP
are never contacted.
