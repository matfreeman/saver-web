# saver-web

Static public site for the savings leaderboard. See README.md for how it works.

```bash
pip install -r requirements-dev.txt
python -m pytest -q
python build.py --data tests/fixtures/site --out dist
```

Rules:

- The only input is the collector's public `leaderboard.json` (and its logos). Never add a database
  key, a database URL or any call to Supabase to the page, the build or this repo; the data
  address lives in the `DATA_BASE_URL` secret.
- The page loads nothing from other sites: no CDNs, web fonts from elsewhere, analytics, trackers
  or cookies. Fonts and logos are served from this site.
- Data reaches the page only as JSON inside `<script id="data" type="application/json">` and is
  put on screen with `textContent`. Never `innerHTML` with data. Only `https://` links get through.
- This is a neutral leaderboard: no badges, awards or language that promotes a bank. Every account
  gets the same kind of row, and equal rates share a rank, so there is no special panel for #1.
- Light is the default for everyone, whatever their device is set to. The switch in the header turns
  dark mode on and remembers it on that device. Keep both themes in `src/index.html`'s CSS
  variables, and check text contrast (4.5:1) in both.
