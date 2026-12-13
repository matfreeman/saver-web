"""The build: it checks the collector's file, bakes it into one page, and leaks nothing else."""
import copy
import json
import os
import re
import shutil
import sys

import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import build  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "site")


def fixture():
    with open(os.path.join(FIXTURE, "leaderboard.json")) as f:
        return json.load(f)


def embedded(page):
    raw = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    return json.loads(raw)


@pytest.fixture
def built(tmp_path):
    out = tmp_path / "dist"
    data, report, size = build.build(FIXTURE, str(out))
    page = (out / "index.html").read_text()
    return out, page, data, report, size


def test_builds_one_small_page_with_the_data_inside(built):
    out, page, data, report, size = built
    assert size < build.MAX_PAGE_BYTES
    assert not re.search(r"%[A-Z_]+%", page)
    d = embedded(page)
    bi = d["balances"].index(10000)
    general = [i for i in d["order"]["10000"] if not d["accounts"][i]["for"]]
    assert d["accounts"][general[0]]["bank"] == "ING" and d["rates"][general[0]][bi][0] == 5.9
    assert len(d["order"]["10000"]) > 250                 # everything is there for search and "See all"
    assert re.search(r"[\d,]+ accounts at [\d,]+ banks", page)
    assert 'data-bal="10000" aria-pressed="true">$10,000</button>' in page
    for f in ("fonts/geist-latin-wght-normal.woff2", "fonts/OFL.txt", "favicon.svg", ".nojekyll"):
        assert (out / f).exists(), f


def test_page_names_no_database_and_loads_nothing_from_elsewhere(built):
    _, page, *_ = built
    for leak in ("supabase", "storage/v1", "product_key", "brand_id", "sb_publishable", "apikey"):
        assert leak not in page.lower()
    # every src/href in the markup is local, except the banks' own links inside the data
    markup = page.split('<script id="data"')[0]
    for url in re.findall(r'(?:src|href)="([^"]+)"', markup):
        assert not re.match(r"^(https?:)?//", url), url


def test_light_by_default_with_a_switch(built):
    _, page, *_ = built
    assert "prefers-color-scheme" not in page          # the device setting doesn't pick the theme
    assert ':root[data-theme=dark]' in page and 'id="theme"' in page
    assert '<meta name="color-scheme" content="light">' in page


def test_logos_become_local_pngs_and_missing_ones_fall_back(built):
    out, page, data, report, _ = built
    by_bank = {a["bank"]: a["logo"] for a in embedded(page)["accounts"]}
    assert by_bank["ING"] == "logos/ing.png" and (out / "logos" / "ing.png").exists()
    assert by_bank["Bank of Melbourne"] == "logos/bank-of-melbourne.png"       # JPEG in, PNG out
    assert by_bank["Rabobank"] is None                                         # file not there: name tile
    assert report["missing"] == ["logos/rabobank.png"]
    if shutil.which("rsvg-convert"):
        assert by_bank["Defence Bank"] == "logos/defence-bank.png"            # SVG drawn to PNG
    assert not list((out / "logos").glob("*.svg"))


def test_bad_links_and_logo_paths_never_reach_the_page():
    d = fixture()
    d["accounts"][0]["url"] = "javascript:alert(1)"
    d["accounts"][1]["url"] = "http://insecure.example/"
    d["accounts"][2]["logo"] = "../../etc/passwd"
    c = build.check(d)
    assert c["accounts"][0]["url"] is None and c["accounts"][1]["url"] is None
    assert c["accounts"][2]["logo"] is None


def test_text_cannot_break_out_of_the_data_script():
    d = build.check(fixture())
    d["accounts"][0]["bank"] = "</script><script>alert(1)</script>"
    page = build.render(d)
    assert "</script><script>alert(1)" not in page
    assert embedded(page)["accounts"][0]["bank"] == "</script><script>alert(1)</script>"


def _few_general(d):
    """Keep only 3 accounts most adults can open at $10,000."""
    keep = [i for i in d["order"]["10000"] if not d["accounts"][i]["for"]][:3]
    d["order"]["10000"] = keep


@pytest.mark.parametrize("breakage", [
    lambda d: d.update(version=1),
    _few_general,
    lambda d: d["order"].pop("5000"),
    lambda d: d["rates"][d["order"]["10000"][0]][2].__setitem__(0, 55.0),
    lambda d: d["order"]["10000"].append(9999),
    lambda d: d["order"]["10000"].append(d["order"]["10000"][0]),
    lambda d: d["rates"].pop(),
    lambda d: d["accounts"][0].update(bank=""),
    lambda d: d["accounts"][0].update({"for": ["vip"]}),
    lambda d: d.pop("counts"),
])
def test_a_broken_file_stops_the_build(breakage):
    d = fixture()
    breakage(d)
    with pytest.raises(build.BadData):
        build.check(d)


def test_a_bad_file_leaves_the_previous_build_alone(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIXTURE, src)
    d = fixture()
    d["version"] = 99
    (src / "leaderboard.json").write_text(json.dumps(d))
    out = tmp_path / "dist"
    out.mkdir()
    (out / "index.html").write_text("yesterday")
    with pytest.raises(build.BadData):
        build.build(str(src), str(out))
    assert (out / "index.html").read_text() == "yesterday"


def test_order_may_not_name_an_account_without_a_rate_there():
    d = fixture()
    i = d["order"]["10000"][0]
    d["rates"][i][d["balances"].index(10000)] = None
    with pytest.raises(build.BadData):
        build.check(d)


def test_fixture_matches_the_collector_format():
    d = fixture()
    assert set(d) == {"version", "updated_at", "counts", "balances", "accounts", "rates", "order"}
    c = build.check(copy.deepcopy(d))
    assert c["balances"] == [1000, 5000, 10000, 25000, 50000, 100000, 250000]
    assert {g for a in c["accounts"] for g in a["for"]} == {"young", "student", "senior", "group"}


def _script(page):
    """The page's own JavaScript (the data script left out)."""
    return page.split('<script id="data"')[1].split("</script>", 1)[1]


def test_the_site_is_called_top_savings_accounts(built):
    _, page, *_ = built
    assert build.SITE_NAME == "Top Savings Accounts"
    assert "<title>Top Savings Accounts: highest savings rates in Australia</title>" in page
    assert page.count("<span>Top Savings Accounts</span>") == 2            # header and footer
    assert '<span class="l1">Aussie Saver Accounts</span> <span class="l2">Ranked</span>' in page
    assert '<meta property="og:title" content="Aussie Saver Accounts Ranked">' in page


def test_compare_is_off_by_default_and_the_rate_is_never_kept(built):
    _, page, *_ = built
    assert '<input class="sw-input" id="compare" type="checkbox" role="switch">' in page   # not checked
    assert '<div id="yours-box" hidden>' in page
    script = _script(page)
    assert re.findall(r'localStorage\.setItem\("(\w+)"', page) == ["theme"]
    address = script.split("function writeURL", 1)[1].split("function update", 1)[0]
    assert "compare" not in address and "yours" not in address


def test_features_left_out_until_the_owner_decides(built):
    _, page, *_ = built
    for gone in ("Get rate updates", 'type="email"', "Subscribe", "Copy link", "glow"):
        assert gone not in page, gone


def test_no_promises_that_would_rule_out_earning_from_it_later(built):
    """The owner may earn from the site one day, so the page makes no promise against that."""
    _, page, *_ = built
    words = page.split('<script id="data"')[0].lower()
    for promise in ("affiliated", "independent", "referral", "nothing else", "ranked by rate only"):
        assert promise not in words, promise


def test_nothing_points_to_another_site_outside_the_data(built):
    _, page, *_ = built
    outside = page.split('<script id="data"')[0] + _script(page)
    assert not re.search(r"https?://|//fonts|googleapis|gstatic", outside)
    assert "fonts/geist-latin-wght-normal.woff2" in outside


def test_data_reaches_the_screen_only_as_text(built):
    _, page, *_ = built
    script = _script(page)
    assert "innerHTML" not in script and "outerHTML" not in script and "document.write" not in script
    # the only markup written by script is the page's own fixed icons
    assert re.findall(r"insertAdjacentHTML\(\"beforeend\", (\w+)\)", script) == ["svg"]
    calls = re.findall(r"(?<!function )\bicon\([^;]*?, (\w+)\)", script)
    assert calls and set(calls) <= {"ARROW", "CHEV", "TICK", "RING"}


def _run_logic(page, tmp_path, checks):
    """Run the page's ranking code (between its logic markers) in Node against the built data."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    logic = re.search(r"/\* logic:start.*?\*/(.*?)/\* logic:end \*/", page, re.S).group(1)
    data = tmp_path / "data.json"
    data.write_text(json.dumps(embedded(page)))
    js = logic + "\nconst D = JSON.parse(require('fs').readFileSync(process.argv[1], 'utf8'));\n" \
        "const L = makeLogic(D);\n" + checks
    out = subprocess.run([node, "-e", js, str(data)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_equal_rates_share_a_rank_and_the_cut_finishes_a_tie(built, tmp_path):
    _, page, *_ = built
    r = _run_logic(page, tmp_path, """
const s = {bal: "10000", who: "any", free: false, q: "", all: false};
const desk = L.view(s, 20), ph = L.view(s, 8);
const all = L.view(Object.assign({}, s, {all: true}), 20);
const name = (x) => D.accounts[x.i].bank;
console.log(JSON.stringify({
  top: desk.shown.slice(0, 3).map((x) => [name(x), x.rank, x.tie, !!x.tieUp, !!x.tieDown]),
  desk: desk.shown.length, ph: ph.shown.length, total: desk.total,
  afterDesk: all.shown[desk.shown.length] ? all.shown[desk.shown.length].rank : null,
  lastDesk: desk.shown[desk.shown.length - 1].rank,
  afterPh: all.shown[ph.shown.length] ? all.shown[ph.shown.length].rank : null,
  lastPh: ph.shown[ph.shown.length - 1].rank,
  order: all.shown.map((x) => x.i),
  search: L.view(Object.assign({}, s, {q: "rabobank premium"}), 20).shown.map((x) => [name(x), x.rank, x.tie])
}));""")
    assert r["top"] == [["ING", 1, True, False, True], ["Rabobank", 1, True, True, False], ["BOQ", 3, True, False, True]]
    assert r["desk"] >= 20 and r["ph"] >= 8
    assert r["afterDesk"] != r["lastDesk"] and r["afterPh"] != r["lastPh"]    # never stops halfway through a tie
    d = embedded(page)
    assert r["order"] == [i for i in d["order"]["10000"] if not d["accounts"][i]["for"]]   # filters never reorder
    assert r["search"] == [["Rabobank", 1, True]]                                         # search keeps the real rank


def test_filters_narrow_without_reordering(built, tmp_path):
    _, page, *_ = built
    r = _run_logic(page, tmp_path, """
const base = {bal: "10000", who: "any", free: false, q: "", all: true};
const free = L.view(Object.assign({}, base, {free: true}), 20);
const young = L.view(Object.assign({}, base, {who: "young"}), 20);
const bi = L.BI["10000"];
console.log(JSON.stringify({
  freeOk: free.shown.every((x) => !D.accounts[x.i].conditions.length && !(D.rates[x.i][bi][2] > 0)),
  freeN: free.shown.length,
  youngFor: [...new Set(young.shown.map((x) => D.accounts[x.i].for.join("+")))].sort(),
  youngOrder: young.shown.map((x) => x.i),
  open: [L.openTo({for: ["student"]}, "young"), L.openTo({for: ["young"]}, "any"), L.openTo({for: []}, "senior")],
  yours: ["0.10", "5,5", "25", "abc", "", "-1"].map(L.yours)
}));""")
    assert r["freeOk"] and r["freeN"] > 0
    assert "" in r["youngFor"] and any("young" in f for f in r["youngFor"])
    assert all("senior" not in f or "young" in f for f in r["youngFor"])
    d = embedded(page)
    assert r["youngOrder"] == [i for i in d["order"]["10000"] if i in set(r["youngOrder"])]
    assert r["open"] == [True, False, True]
    assert r["yours"] == [0.1, 5.5, None, None, None, None]
