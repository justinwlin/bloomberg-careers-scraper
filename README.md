# Bloomberg Careers Scraper

Scrape currently-live [Bloomberg careers](https://bloomberg.avature.net/careers)
postings to CSV, using a real headless browser so it gets past the site's bot
defense. Package-managed with [uv](https://docs.astral.sh/uv/) — clone and run, no
manual venv or dependency juggling.

## Why a browser (and not `requests`)

`bloomberg.avature.net` sits behind a **PerimeterX / HUMAN bot-defense WAF**. Plain
`requests`/`curl` traffic — which never runs the WAF's JavaScript challenge and
carries no valid `_px*` token — is rejected with **HTTP 406/403** no matter the IP or
headers, and a burst puts your IP in a multi-minute penalty box. Datacenter/cloud IPs
(AWS/GCP/etc.) are blocked from the first request.

This tool drives a real **Chromium via Playwright**, which runs the challenge and
carries a valid token, so requests pass. Instead of guessing job IDs it paginates the
site's own **Search Jobs** listing — the reliable, polite way to enumerate every live
posting.

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (installs Python and
  dependencies for you)

## Quick start

```bash
git clone https://github.com/justinwlin/bloomberg-careers-scraper
cd bloomberg-careers-scraper

# 1. install deps into an isolated env (uv reads pyproject.toml / uv.lock)
uv sync

# 2. one-time: download the Chromium build Playwright drives
uv run playwright install chromium

# 3. scrape the live listing -> CSV
uv run bloomberg-careers --out jobs.csv
```

That prints a summary and the live ID range, e.g.:

```
Live jobs: 406  |  ID range: 12444..21039  ->  jobs.csv
```

`jobs.csv` columns: `job_id, title, url`.

A sample of real output — a snapshot of all 406 currently-live postings — is checked
in at [`data/bloomberg_live_jobs.csv`](data/bloomberg_live_jobs.csv).

## Usage

```bash
# filter by keyword / location, slow down between requests
uv run bloomberg-careers --keywords "software engineer" --location "New York" --delay 1.5

# show the browser window (debugging)
uv run bloomberg-careers --headed
```

### Finding unlisted / "Private" reqs

The public listing is authoritative for *listed* jobs. To hunt postings that exist
but aren't in the public search, use `--discover-unlisted`. It harvests the listing,
then linear-scans the **auto-bounded** ID gap `[min_live .. max_live]` (+ optional
`--margin`) and reports IDs that load a real job page but aren't listed:

```bash
uv run bloomberg-careers --discover-unlisted --unlisted-out unlisted.csv --delay 1.0 --margin 100

# narrow the window and cap probes for a quick pass
uv run bloomberg-careers --discover-unlisted --range 20000 21039 --max-probes 500
```

> A full unlisted scan is thousands of sequential page loads (~1/sec) and can take
> a couple of hours. Use `--range` / `--max-probes` to bound it.

**Why linear, not binary search.** The "is this ID a live job" signal is *not*
monotonic — live IDs are sparse (~5% of the range) and interleaved with expired ones
— and an expired job, a never-assigned ID, and an out-of-range ID all return the
identical `/careers/Error` page. There is no observable boundary to bisect, so binary
search cannot work; bounding the scan by the listing's `min..max` (instead of a blind
`10000..99999` sweep) is the useful optimization instead.

## Options

| Flag | Default | Description |
|------|---------|-------------|
| `--out` | `bloomberg_live_jobs.csv` | live-jobs CSV path |
| `--keywords` | — | keyword filter |
| `--location` | — | location filter |
| `--delay` | `1.2` | seconds between requests (keep ≥1 to avoid rate limits) |
| `--max-pages` | `100` | safety cap on listing pages |
| `--headed` | off | show the browser window |
| `--discover-unlisted` | off | scan the bounded ID gap for unlisted reqs |
| `--unlisted-out` | `unlisted_jobs.csv` | unlisted-jobs CSV path |
| `--margin` | `0` | probe N ids above `max_live` |
| `--range START END` | auto | override the scan window |
| `--max-probes` | — | cap ids probed |

## Notes

- Be respectful: this hits a live site. The defaults (real browser, ~1 req/sec) are
  deliberately gentle. Don't lower `--delay` far below 1s.
- For scraping etiquette, review the site's `robots.txt` and terms; use responsibly.

## License

MIT
