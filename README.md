# saver-web

The public website for the savings leaderboard: one static page showing the highest savings rates
in Australia, rebuilt every morning from the collector's public data file.

It is deliberately independent of the collector ([savings-data-engine](https://github.com/matfreeman/savings-data-engine),
private). Its only input is the public `leaderboard.json` the collector writes after each run,
plus the bank logos next to it. The page never talks to a database: the build bakes the day's
data into `index.html`, so visitors' browsers only ever load this site's own files.

## How it works

```
collector (private) ──▶ public bucket: leaderboard.json + logos/ ──▶ build.py ──▶ dist/ ──▶ GitHub Pages
```

- `src/index.html`: the page ("Top Savings Accounts"). Opens on the top 20 for a $10,000 balance
  (the top 8 on phones), carried on to the end of a tie, since equal rates share a rank; "Show all"
  shows every account, the search box finds a bank or account with its real rank, "Who's opening it"
  adds accounts limited to young people, seniors or members of a group, and "No monthly conditions"
  keeps only accounts that pay their rate whatever you do. Any row opens to show how its rate is made
  up, what it pays at every balance, who can open it and any welcome offer. "Compare with my rate"
  is off by default; the visitor's rate is never stored or put in the address. On phones, compare,
  filters and search sit behind one button. The view is kept in the address
  (`?balance=50000&who=senior&free=1&q=ing&all=1`) so it can be shared. Light by default; a switch
  in the header turns on dark mode and remembers the choice on that device.
  Plain HTML, CSS and a little JavaScript; no framework, no cookies, no tracking, no third-party requests.
- `build.py`: fetches the file, checks it (version, numbers in range, only `https://` links,
  at least 5 accounts at $10,000), turns logos into trimmed PNGs (SVG is drawn with `rsvg-convert`),
  and writes `dist/`. If the file fails its checks, the build stops and the live site stays as it was.
- `.github/workflows/deploy.yml`: tests, builds and deploys on every push and on a schedule that
  follows the collector's runs. `keepalive.yml` makes a small commit once a month, because GitHub
  turns off schedules in public repositories after 60 days without activity.
- The "Updated" label is worked out in the visitor's browser from the data's timestamp, so it stays
  true between builds; after 48 hours without new data it says "Last updated <date>".

## Setup

1. **Settings → Pages → Build and deployment → Source: GitHub Actions.**
2. **Settings → Secrets and variables → Actions → New repository secret**:
   `DATA_BASE_URL` = `https://<project-ref>.supabase.co/storage/v1/object/public/site/`
   (kept as a secret only so the database's address isn't printed in this public repo).
3. Run **Build and deploy** from the Actions tab, or push to `main`.

## Development

```bash
pip install -r requirements-dev.txt      # and rsvg-convert for SVG logos (librsvg2-bin)
python -m pytest -q
python build.py --data tests/fixtures/site --out dist && python -m http.server -d dist
```

`tests/fixtures/site/` is a real day's file (10 December 2026) with a few logos.

## Changing things

- The site name is `SITE_NAME` in `build.py`.
- Bank and account names are fixed in the collector (`display_names.yaml`), not here.
- Moving to Cloudflare later: point a Workers project with static assets at `dist/` (same build
  command), add the same secret there, and move the custom domain.
