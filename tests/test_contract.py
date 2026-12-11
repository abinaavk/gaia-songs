"""Every API path the web app calls exists on the server, with the method the app uses.

The frontend is scanned for '/api/...' string literals. `${...}` parts stand for one or more characters, and a
query string is ignored. Calls written as get(...), post(...), put(...), patch(...) or del(...) are also checked
for the HTTP method. Paths the app builds from a base plus a suffix are covered by the flow tests instead.
"""
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "frontend" / "src"
LIT = re.compile(r"[`'\"](/api/[^`'\"]*)")
CALL = re.compile(r"\b(get|post|put|patch|del)\(\s*[`'\"](/api/[^`'\"]*)")
METHOD = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "del": "DELETE"}


def _frontend_refs():
    paths, calls = set(), set()
    for f in sorted(SRC.rglob("*.js*")):
        if ".test." in f.name:
            continue
        text = f.read_text(encoding="utf-8")
        paths.update(m.group(1) for m in LIT.finditer(text))
        calls.update((METHOD[m.group(1)], m.group(2)) for m in CALL.finditer(text))
    return paths, calls


def _norm(p):
    p = re.sub(r"\$\{qs\(.*$", "", p)
    p = re.sub(r"\$\{[^}]*\}", "\x00", p).split("?")[0]     # a template part stands for one or more characters
    return p.rstrip("/") or p


def _seg_ok(front, rule):
    if "<" in rule:
        return True
    if "\x00" in front:
        rx = "^" + ".+".join(re.escape(x) for x in front.split("\x00")) + "$"
        return re.match(rx, rule) is not None
    return front == rule


def _rules_for(app, path):
    segs = _norm(path).split("/")
    return [r for r in app.url_map.iter_rules()
            if len(r.rule.split("/")) == len(segs) and all(_seg_ok(a, b) for a, b in zip(segs, r.rule.split("/")))]


def test_frontend_scan_finds_calls():
    paths, calls = _frontend_refs()
    assert len(paths) > 60 and len(calls) > 40


def test_every_frontend_api_path_exists(app):
    paths, _ = _frontend_refs()
    missing = sorted(p for p in paths if not _rules_for(app, p))
    assert not missing, f"frontend calls paths the server does not have: {missing}"


def test_every_frontend_call_uses_an_allowed_method(app):
    _, calls = _frontend_refs()
    wrong = sorted((m, p) for m, p in calls if not any(m in r.methods for r in _rules_for(app, p)))
    assert not wrong, f"frontend uses a method the server does not accept: {wrong}"


@pytest.mark.parametrize("path", ["/api/home", "/api/search?q=x", "/api/playlists", "/api/likes", "/api/settings",
                                  "/api/player/state", "/api/genres", "/api/albums", "/api/artists", "/api/tracks"])
def test_listener_reads_answer_json(user_client, path):
    r = user_client.get(path)
    assert r.status_code == 200 and r.is_json, (path, r.status_code)
