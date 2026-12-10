"""The build: it checks the collector's file, bakes it into one page, and leaks nothing else."""
import copy
import json
import os
import re
import shutil
import sys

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
    assert re.search(r"We check \d+ accounts at \d+ banks", page)
    assert '<option value="10000" selected>$10,000</option>' in page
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
