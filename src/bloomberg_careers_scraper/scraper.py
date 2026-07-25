#!/usr/bin/env python3
"""
Bloomberg careers scraper (browser-based).

`bloomberg.avature.net` is behind a PerimeterX / HUMAN bot-defense WAF. Raw
`requests`/`curl` traffic (no JS challenge, no valid `_px*` token) is rejected with
HTTP 406/403 regardless of IP or headers, and a burst puts the source IP in a
multi-minute penalty box. Datacenter/cloud IPs are blocked outright.

This scraper drives a real (headless) Chromium via Playwright, which runs the WAF's
JS challenge and carries a valid token, so requests pass.

Two modes
---------
1. Default: paginate the site's own **Search Jobs** listing and dump every
   currently-live posting to CSV. Authoritative; no ID guessing. Also reports the
   live ID range (min..max) — the "smart default" range, so you never guess.

2. ``--discover-unlisted``: harvest the listing, then linear-scan the bounded ID gap
   ``[min_live .. max_live]`` (+ optional ``--margin``) probing each JobDetail page,
   and report IDs that load a real job page but are NOT in the public listing
   (unlisted / "Private" reqs). Auto-bounded so no dead ID space is scanned.

Why linear and not binary search: the "is this ID a live job" signal is NOT
monotonic — live IDs are sparse and interleaved with expired ones — and an expired
job, a never-assigned ID, and an out-of-range ID all return the identical
``/careers/Error`` page, so there is no observable boundary to bisect.
"""
import argparse
import csv
import re
import sys
import urllib.parse

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sys.exit("Playwright is not installed. Run:  uv sync  (deps are declared in pyproject.toml)")

BASE = "https://bloomberg.avature.net/careers/SearchJobs/"
DETAIL = "https://bloomberg.avature.net/careers/JobDetail"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Safari/605.1.15")
PER_PAGE = 12

# Extract {id,title,url} for every JobDetail link on the current listing page.
EXTRACT_JS = r"""
() => {
  const map = {};
  document.querySelectorAll('a').forEach(a => {
    const m = a.href && a.href.match(/\/careers\/JobDetail\/([^/]+)\/(\d+)/);
    if (!m) return;
    const id = m[2];
    const card = a.closest('li,article,div');
    let title = null;
    if (card) {
      const h = card.querySelector('h1,h2,h3,h4');
      if (h) title = h.textContent.trim().replace(/\s+/g, ' ');
    }
    if (!title) title = decodeURIComponent(m[1]).replace(/-/g, ' ');
    map[id] = {id, title, url: 'https://bloomberg.avature.net/careers/JobDetail/' + m[1] + '/' + id};
  });
  return Object.values(map);
}
"""

BROWSER_MISSING_HINT = (
    "\nChromium is not installed for Playwright. Run:\n"
    "    uv run playwright install chromium\n"
)


def build_listing_url(offset, keywords, location):
    params = {"jobRecordsPerPage": PER_PAGE, "jobOffset": offset}
    if keywords:
        params["keywords"] = keywords
    if location:
        params["Location"] = location
    return BASE + "?" + urllib.parse.urlencode(params)


def scrape_listing(page, keywords=None, location=None, delay=1.2, max_pages=100):
    """Paginate the public Search Jobs listing. Returns {id: {id,title,url}}."""
    jobs = {}
    total = None
    for i in range(max_pages):
        offset = i * PER_PAGE
        page.goto(build_listing_url(offset, keywords, location),
                  wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(int(delay * 1000))

        if total is None:
            m = re.search(r"([\d,]+)\s+results", page.inner_text("body"), re.I)
            if m:
                total = int(m.group(1).replace(",", ""))
                print(f"total results reported: {total}", file=sys.stderr)

        found = page.evaluate(EXTRACT_JS)
        new = sum(1 for j in found if j["id"] not in jobs)
        for j in found:
            jobs[j["id"]] = j
        print(f"page {i+1} (offset {offset}): {len(found)} on page, "
              f"{new} new, {len(jobs)} total", file=sys.stderr)

        if not found or (total is not None and offset + PER_PAGE >= total):
            break
    return jobs


def probe_id(page, jid, delay):
    """Probe a single JobDetail id (slug is ignored by the server).
    Returns (True, title) if it's a live job, else (False, None)."""
    page.goto(f"{DETAIL}/x/{jid}", wait_until="domcontentloaded", timeout=40000)
    page.wait_for_timeout(int(delay * 1000))
    if "/careers/Error" in page.url or "/careers/JobDetail/" not in page.url:
        return False, None
    # document.title holds the job title (e.g. "<Role> | Bloomberg"); strip the suffix.
    title = page.evaluate(
        "() => document.title.replace(/\\s+/g,' ')"
        ".replace(/\\s*[|\\-]\\s*Bloomberg.*$/i,'').trim()"
    )
    return True, title or f"job {jid}"


def discover_unlisted(page, listing, delay=1.0, margin=0, rng=None, max_probes=None):
    """Linear-scan the bounded ID gap for live jobs absent from the public listing."""
    listed_ids = {int(k) for k in listing}
    if rng:
        lo, hi = rng
    else:
        lo, hi = min(listed_ids), max(listed_ids) + margin
    candidates = [i for i in range(lo, hi + 1) if i not in listed_ids]
    if max_probes is not None:
        candidates = candidates[:max_probes]
    print(f"scanning {len(candidates)} ids in [{lo}..{hi}] "
          f"(skipping {len(listed_ids)} already-listed)", file=sys.stderr)

    unlisted, probed = [], 0
    for jid in candidates:
        probed += 1
        try:
            live, title = probe_id(page, jid, delay)
        except Exception as e:
            print(f"  {jid}: ERR {type(e).__name__}", file=sys.stderr)
            continue
        if live:
            unlisted.append({"id": str(jid), "title": title, "url": f"{DETAIL}/x/{jid}"})
            print(f"  UNLISTED {jid}: {title}", file=sys.stderr)
        if probed % 50 == 0:
            print(f"  ...{probed}/{len(candidates)} probed, "
                  f"{len(unlisted)} unlisted found", file=sys.stderr)
    return unlisted


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["job_id", "title", "url"])
        for r in rows:
            w.writerow([r["id"], r["title"], r["url"]])


def build_parser():
    ap = argparse.ArgumentParser(
        prog="bloomberg-careers",
        description="Scrape live Bloomberg careers listings via a real browser.",
    )
    ap.add_argument("--out", default="bloomberg_live_jobs.csv", help="live-jobs CSV path")
    ap.add_argument("--keywords", default=None, help="keyword filter (e.g. 'software engineer')")
    ap.add_argument("--location", default=None, help="location filter")
    ap.add_argument("--delay", type=float, default=1.2, help="seconds between requests (>=1 recommended)")
    ap.add_argument("--max-pages", type=int, default=100, help="safety cap on listing pages")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--discover-unlisted", action="store_true",
                    help="after harvesting the listing, scan the bounded ID gap for unlisted reqs")
    ap.add_argument("--unlisted-out", default="unlisted_jobs.csv", help="unlisted-jobs CSV path")
    ap.add_argument("--margin", type=int, default=0,
                    help="probe this many ids above max_live (catches very-recent unlisted reqs)")
    ap.add_argument("--range", nargs=2, type=int, metavar=("START", "END"),
                    help="override the auto-bounded scan window")
    ap.add_argument("--max-probes", type=int, default=None, help="cap number of ids probed")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=not args.headed)
        except Exception as e:
            if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                sys.exit(BROWSER_MISSING_HINT)
            raise
        page = browser.new_page(user_agent=UA)

        listing = scrape_listing(page, args.keywords, args.location, args.delay, args.max_pages)
        rows = sorted(listing.values(), key=lambda j: int(j["id"]))
        write_csv(args.out, rows)

        if rows:
            ids = [int(r["id"]) for r in rows]
            print(f"\nLive jobs: {len(rows)}  |  ID range: {min(ids)}..{max(ids)}  ->  {args.out}")
        else:
            print("\nNo live jobs found (listing empty?)")

        if args.discover_unlisted and rows:
            print("\n--- discovering unlisted reqs ---", file=sys.stderr)
            unlisted = discover_unlisted(
                page, listing, delay=args.delay, margin=args.margin,
                rng=tuple(args.range) if args.range else None,
                max_probes=args.max_probes,
            )
            write_csv(args.unlisted_out, unlisted)
            print(f"\nUnlisted jobs: {len(unlisted)}  ->  {args.unlisted_out}")

        browser.close()


if __name__ == "__main__":
    main()
