# Ingestion (Part 2): polite, resumable crawler and parser

Reads the help-center sitemap, keeps a manifest of every page in the `pages` table, crawls what is
pending, and writes one normalized JSON file per article to `data/articles/`.

## Run

```bash
pip install -r ingestion/requirements.txt          # from task1-knowledge-brain/
docker compose up -d db                             # from the repo root
# local run: the DB host is localhost, not "db"
set DATABASE_URL=postgresql://brain:brain@localhost:5432/brain     (Windows cmd)
export DATABASE_URL=postgresql://brain:brain@localhost:5432/brain  (macOS/Linux)

python -m ingestion.run --limit 15       # sitemap -> manifest -> crawl 15 pages
python -m ingestion.run --resume         # continue unfinished pages, skip the sitemap
python -m ingestion.run                  # full run (safe to repeat; finished pages are skipped)
python -m ingestion.run --sync-only      # update the manifest only, fetch no pages
python -m ingestion.run --limit 3 --save-raw raw_html   # keep raw HTML to make test fixtures
```
Other flags: `--retry-permanent`, `--allow-mass-removal`, `--data-dir`, `-v`.
Settings come from env: `CRAWL_CONCURRENCY` (2), `CRAWL_DELAY_SECONDS` (1.0), `CRAWL_TIMEOUT_SECONDS`,
`CRAWL_MAX_RETRIES` (4), `CRAWL_BACKOFF_BASE_SECONDS`, `CRAWL_BACKOFF_CAP_SECONDS`,
`CRAWL_MAX_PAGE_BYTES`, `CRAWL_USER_AGENT`, `CRAWL_ALLOWED_HOSTS`, `INGESTION_DATA_DIR`, `SITEMAP_URL`.

## How it behaves

- **Polite:** one request start per `CRAWL_DELAY_SECONDS` across all workers (concurrency only lets slow
  responses overlap). `robots.txt` is read first: disallowed paths are skipped, `Crawl-delay` is honored,
  a missing file means allow-all, a 403 means block-all, a 5xx stops the run (we never crawl blind).
- **Retries:** timeouts, 408, 429, 5xx are retried with exponential backoff and jitter; `Retry-After` is honored.
  404, 410, 401, 403 and other 4xx are never retried.
- **Resumable:** the manifest row is updated after every page. A killed run leaves `in_progress` rows that go
  back to `pending` on the next start. Done pages are not fetched again unless the sitemap `lastmod` changes.
  A lock stops two runs from overlapping.
- **No duplicates:** article id = hash of the URL, files are written atomically and overwritten in place.
- **Change detection:** sitemap `lastmod` decides what to refetch; `content_hash` (of the normalized text,
  not raw HTML) tells whether the content really changed. A page without `lastmod` is only refetched if unfinished.
- **Removed pages:** dropped from the sitemap -> `status=removed, active=false`, chunks hidden, JSON deleted.
  A sitemap that is empty, or would remove more than half of 10+ known pages, is refused.
- **Failures:** isolated per page. `last_error` starts with `transient:` (retried on later runs) or `permanent:`
  (retried only when `lastmod` changes or with `--retry-permanent`). A `done` page may carry `skipped: ...`
  (listing/category page or too little content), and gets no JSON.

## Article JSON

`title`, `breadcrumbs`, `sitemap_lastmod`, `content_hash`, `headings`, and `sections[]` (each with its heading path and
blocks: paragraph, list (ordered = steps), table, code, quote, image). Every image has its URL, alt text,
section and the text just before and after it, so Part 3 can describe the screenshot in context.
`injection_suspected` is a heuristic flag only; hidden elements are removed and page text is always treated as data.

## Tests

```bash
python -m pytest ingestion/tests                      # parser, sitemap, fetcher: no database needed
TEST_DATABASE_URL=postgresql://user:pw@localhost:5432/postgres python -m pytest tests ingestion/tests
```
The DB tests create and drop their own databases. `test_e2e_cli.py` runs the real CLI against a local HTTP
server, including a `kill -9` mid-run followed by `--resume`.

## Known limits

- The parser was built and tested on synthetic fixtures. The first run on the real site may need selector
  tuning (`_MAIN_SELECTORS` / `_BOILERPLATE_TOKENS` in `parser.py`). Use `--save-raw` to grab real pages.
- Images are only referenced here (URL + context). Downloading and describing them is Part 3.
- The Docker image does not include `ingestion/` yet; Part 5 (scheduler) will add it.
