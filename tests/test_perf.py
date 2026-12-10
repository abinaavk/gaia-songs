"""Performance with a large library: 20,000 tracks, list + search under 200 ms."""
import time

import pytest

import conftest

N = 20_000
BUDGET = 0.2


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("big")
    app = conftest.build_app(tmp)
    conftest.add_user(app, "u@example.com")
    conftest.seed_many(app, N)
    c = app.test_client()
    conftest.login(c, "u@example.com")
    app.extensions["gs"].db.x("ANALYZE")
    yield app, c
    app.extensions["gs"].db.close_all()


def timed(c, path, runs=3):
    best = 1e9
    for _ in range(runs):
        t = time.perf_counter()
        r = c.get(path)
        dt = time.perf_counter() - t
        assert r.status_code == 200, (path, r.get_data(as_text=True)[:200])
        best = min(best, dt)
    return best, r.get_json()


def test_library_size(big):
    app, c = big
    assert c.get("/api/tracks?limit=1").get_json()["total"] == N


@pytest.mark.parametrize("path", [
    "/api/tracks?limit=50",
    "/api/tracks?limit=50&offset=10000",
    "/api/tracks?sort=title&limit=100",
    "/api/tracks?sort=added&order=desc&limit=50",
    "/api/tracks?sort=artist&limit=50",
    "/api/tracks?genre=rock&limit=50",
    "/api/tracks?sort=duration&order=desc&limit=50",
])
def test_list_under_budget(big, path):
    app, c = big
    dt, _ = timed(c, path)
    assert dt < BUDGET, f"{path} took {dt * 1000:.0f} ms"


@pytest.mark.parametrize("path", [
    "/api/search?q=aurora",
    "/api/search?q=glacier+ember",
    "/api/search?q=track",
    "/api/search?q=band+42",
    "/api/search?q=zzzznomatch",
    "/api/tracks?q=lunar&limit=50",
    "/api/tracks?q=ivory+jade&limit=50",
])
def test_search_under_budget(big, path):
    app, c = big
    dt, _ = timed(c, path)
    assert dt < BUDGET, f"{path} took {dt * 1000:.0f} ms"


def test_search_returns_correct_results_at_scale(big):
    app, c = big
    r = c.get("/api/search?q=Track Aurora Aurora 0").get_json()
    assert r["songs"] and r["songs"][0]["title"].startswith("Track Aurora Aurora")
    assert c.get("/api/tracks?q=lunar&limit=500").get_json()["total"] > 1000


@pytest.mark.parametrize("path", ["/api/home", "/api/albums", "/api/artists?limit=100", "/api/genres"])
def test_other_listing_endpoints_reasonable(big, path):
    app, c = big
    dt, _ = timed(c, path)
    assert dt < 1.0, f"{path} took {dt * 1000:.0f} ms"


def test_query_plans_use_indexes(big):
    app, c = big
    d = app.extensions["gs"].db
    plan = " ".join(r["detail"] for r in d.q(
        "EXPLAIN QUERY PLAN SELECT t.* FROM tracks t WHERE t.status='published' AND t.deleted_at IS NULL ORDER BY t.published_at DESC LIMIT 50"))
    assert "SCAN" not in plan.replace("SCAN tracks USING INDEX", "") or "USING INDEX" in plan
