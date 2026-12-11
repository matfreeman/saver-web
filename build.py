"""Build the site into dist/: one HTML page with today's data inside it, plus logos and the font.

The only input is the public leaderboard.json the collector publishes (and the logos next to it).
The page never talks to a database: everything it shows is baked in here.

    DATA_BASE_URL=https://<project>.supabase.co/storage/v1/object/public/site/ python build.py
    python build.py --data tests/fixtures/site        # from a local folder, for development
"""
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

from PIL import Image

SITE_NAME = "Top Savings Accounts"
DEFAULT_BALANCE = 10000
FILE_VERSION = 2
GROUPS = {"young", "student", "senior", "group"}
MIN_ROWS = 5                      # refuse to publish with fewer accounts most adults can open at $10,000
MAX_PAGE_BYTES = 300_000          # about 160 KB today, under 30 KB as sent (compressed)
LOGO_BOX = (320, 112)             # twice the largest tile the page draws
LOGO_PATH = re.compile(r"^logos/[a-z0-9-]+\.(png|jpg|gif|webp|svg)$")
ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")

Image.MAX_IMAGE_PIXELS = 100_000_000   # some banks publish huge logos (LCU: 12,850 x 5,217); still blocks bombs


class BadData(ValueError):
    pass


# --- input ---------------------------------------------------------------------------------------

def reader(source):
    """A function that returns the bytes of a path relative to the data source (URL or folder)."""
    if re.match(r"^https?://", source):
        base = source if source.endswith("/") else source + "/"

        def get(path):
            req = urllib.request.Request(urllib.parse.urljoin(base, path),
                                         headers={"User-Agent": "saver-web build", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read(5_000_000)
        return get

    def read(path):
        with open(os.path.join(source, path), "rb") as f:
            return f.read()
    return read


def _text(v, field, limit=160):
    if not isinstance(v, str) or not v.strip() or len(v) > limit:
        raise BadData(f"{field}: expected a short piece of text, got {v!r:.80}")
    return v.strip()


def _num(v, field):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 20:
        raise BadData(f"{field}: expected a rate between 0 and 20, got {v!r}")
    return round(float(v), 2)


def check(data):
    """Validate the collector's file and keep only what the page uses. Raises BadData."""
    if not isinstance(data, dict) or data.get("version") != FILE_VERSION:
        raise BadData(f"unknown file version {data.get('version') if isinstance(data, dict) else None!r}")
    balances = data.get("balances")
    if not isinstance(balances, list) or DEFAULT_BALANCE not in balances or not all(
            isinstance(b, int) and 0 < b <= 10_000_000 for b in balances):
        raise BadData("balances missing or invalid")
    counts = data.get("counts") or {}
    for k in ("banks", "accounts"):
        if not isinstance(counts.get(k), int) or counts[k] <= 0:
            raise BadData(f"counts.{k} missing")

    accounts = []
    for i, a in enumerate(data.get("accounts") or []):
        url = a.get("url")
        logo = a.get("logo")
        conds = a.get("conditions") or []
        groups = a.get("for") or []
        if not isinstance(conds, list) or len(conds) > 6:
            raise BadData(f"accounts[{i}].conditions invalid")
        if not isinstance(groups, list) or not set(groups) <= GROUPS:
            raise BadData(f"accounts[{i}].for invalid")
        period = a.get("welcome_period")
        accounts.append({
            "bank": _text(a.get("bank"), f"accounts[{i}].bank", 80),
            "product": _text(a.get("product"), f"accounts[{i}].product", 80),
            "conditions": [_text(c, f"accounts[{i}].conditions") for c in conds],
            # only plain https links reach the page
            "url": url if isinstance(url, str) and url.startswith("https://") and len(url) < 400 else None,
            "logo": logo if isinstance(logo, str) and LOGO_PATH.match(logo) else None,
            "for": sorted(set(groups)),
            "who": _text(a["who"], f"accounts[{i}].who", 80) if a.get("who") else "",
            "who_detail": _text(a["who_detail"], f"accounts[{i}].who_detail", 300) if a.get("who_detail") else "",
            "needs_everyday_account": bool(a.get("needs_everyday_account")),
            "welcome_period": _text(period, f"accounts[{i}].welcome_period", 40) if period else None,
        })

    rates = data.get("rates")
    if not isinstance(rates, list) or len(rates) != len(accounts):
        raise BadData("rates missing or not one row per account")
    clean_rates = []
    for i, row in enumerate(rates):
        if not isinstance(row, list) or len(row) != len(balances):
            raise BadData(f"rates[{i}] should have one entry per balance")
        out = []
        for j, r in enumerate(row):
            if r is None:
                out.append(None)
            elif isinstance(r, list) and len(r) == 4:
                out.append([_num(v, f"rates[{i}][{j}]") for v in r])
            else:
                raise BadData(f"rates[{i}][{j}] invalid")
        clean_rates.append(out)

    order = {}
    for j, b in enumerate(balances):
        ranked = (data.get("order") or {}).get(str(b))
        if not isinstance(ranked, list):
            raise BadData(f"order for {b} missing")
        if len(set(ranked)) != len(ranked) or not all(
                isinstance(k, int) and 0 <= k < len(accounts) and clean_rates[k][j] for k in ranked):
            raise BadData(f"order for {b} names an unknown account or one without a rate there")
        order[str(b)] = ranked
    general = [k for k in order[str(DEFAULT_BALANCE)] if not accounts[k]["for"]]
    if len(general) < MIN_ROWS:
        raise BadData(f"only {len(general)} accounts most adults can open at ${DEFAULT_BALANCE:,}")
    if not isinstance(data.get("updated_at"), str):
        raise BadData("updated_at missing")
    return {"updated_at": data["updated_at"], "counts": counts, "balances": balances,
            "accounts": accounts, "rates": clean_rates, "order": order}


# --- logos ---------------------------------------------------------------------------------------

def _trim(im):
    """Crop away transparent or near-white margins so every logo fills its tile the same way."""
    im = im.convert("RGBA")
    opaque = im.getchannel("A").point(lambda v: 255 if v > 20 else 0)
    ink = im.convert("L").point(lambda v: 255 if v < 238 else 0)          # anything not near-white
    box = Image.composite(ink, Image.new("L", im.size, 0), opaque).getbbox()
    return im.crop(box) if box else im


def logo_png(data, kind):
    """The logo as PNG bytes, or None. SVG is drawn with rsvg-convert (it never runs scripts)."""
    if kind == "svg":
        if not shutil.which("rsvg-convert"):
            return None
        try:
            out = subprocess.run(["rsvg-convert", "--height", "224", "--format", "png"], input=data,
                                 capture_output=True, timeout=30, check=True).stdout
        except (subprocess.SubprocessError, OSError):
            return None
        data = out
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:   # noqa: BLE001 - a broken image just gets the name tile
        return None
    im = _trim(im)
    im.thumbnail(LOGO_BOX, Image.LANCZOS)
    buf = io.BytesIO()
    im.quantize(colors=256, method=Image.Quantize.FASTOCTREE).save(buf, "PNG")   # logos need few colours
    return buf.getvalue()


def build_logos(accounts, read, out_dir):
    """Write each account's logo to dist/logos/ as PNG and point the account at it."""
    os.makedirs(os.path.join(out_dir, "logos"), exist_ok=True)
    done, report = {}, {"ok": 0, "missing": []}
    for a in accounts:
        src = a["logo"]
        if not src:
            continue
        if src not in done:
            name = src.split("/", 1)[1].rsplit(".", 1)[0] + ".png"
            try:
                png = logo_png(read(src), src.rsplit(".", 1)[1])
            except Exception:   # noqa: BLE001 - network or file trouble: name tile instead
                png = None
            if png:
                with open(os.path.join(out_dir, "logos", name), "wb") as f:
                    f.write(png)
                done[src] = f"logos/{name}"
                report["ok"] += 1
            else:
                done[src] = None
                report["missing"].append(src)
        a["logo"] = done[src]
    return report


# --- page ----------------------------------------------------------------------------------------

def embed(obj):
    """JSON that is safe inside <script type="application/json">."""
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def render(data):
    with open(os.path.join(SRC, "index.html"), encoding="utf-8") as f:
        page = f.read()
    balances = "".join(f'<button type="button" class="seg-btn" data-bal="{b}" '
                       f'aria-pressed="{"true" if b == DEFAULT_BALANCE else "false"}">${b:,}</button>'
                       for b in data["balances"])
    values = {"%SITE_NAME%": SITE_NAME, "%ACCOUNTS%": f"{data['counts']['accounts']:,}",
              "%BANKS%": f"{data['counts']['banks']:,}", "%BALANCES%": balances,
              "%DEFAULT_BALANCE%": str(DEFAULT_BALANCE), "%DATA%": embed(data)}
    for token, value in values.items():
        if token not in page:
            raise RuntimeError(f"{token} missing from src/index.html")
        page = page.replace(token, value)
    left = re.findall(r"%[A-Z_]+%", page.split('<script id="data"')[0])
    if left:
        raise RuntimeError(f"unfilled tokens in the page: {left}")
    return page


def build(source, out_dir):
    read = reader(source)
    data = check(json.loads(read("leaderboard.json")))
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    report = build_logos(data["accounts"], read, out_dir)
    page = render(data)
    if len(page.encode()) > MAX_PAGE_BYTES:
        raise RuntimeError(f"page is {len(page.encode()):,} bytes; the budget is {MAX_PAGE_BYTES:,}")
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    shutil.copytree(os.path.join(SRC, "fonts"), os.path.join(out_dir, "fonts"))
    shutil.copy(os.path.join(SRC, "favicon.svg"), out_dir)
    with open(os.path.join(out_dir, ".nojekyll"), "w"):
        pass
    return data, report, len(page.encode())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("DATA_BASE_URL"),
                    help="the public folder holding leaderboard.json (URL or local path)")
    ap.add_argument("--out", default="dist")
    a = ap.parse_args(argv)
    if not a.data:
        sys.exit("Set DATA_BASE_URL (the public folder with leaderboard.json) or pass --data.")
    try:
        data, report, size = build(a.data, a.out)
    except BadData as e:
        sys.exit(f"The data file failed its checks, so nothing was built and the live site is unchanged: {e}")
    bi = data["balances"].index(DEFAULT_BALANCE)
    top = next(k for k in data["order"][str(DEFAULT_BALANCE)] if not data["accounts"][k]["for"])
    print(f"built {a.out}/index.html ({size:,} bytes): data from {data['updated_at']}, "
          f"{len(data['accounts'])} accounts, top at ${DEFAULT_BALANCE:,}: {data['rates'][top][bi][0]}%; "
          f"logos {report['ok']} ok, {len(report['missing'])} missing {report['missing'] or ''}")


if __name__ == "__main__":
    main()
