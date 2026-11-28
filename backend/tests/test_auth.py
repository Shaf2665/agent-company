# The owner's password, the session cookie, guess throttling and the API middleware for remote access.
# Run: python -m pytest tests/test_auth.py -n 0   (no database needed)
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
import auth  # noqa: E402

GOOD = "correct horse battery"


def test_hash_roundtrip():
    rec = auth.hash_password(GOOD)
    assert auth.verify_password(GOOD, rec)
    assert not auth.verify_password("wrong", rec)
    assert auth.hash_password(GOOD)["salt"] != rec["salt"]


def test_no_password_means_not_required(tmp_path):
    a = auth.Auth(tmp_path)
    assert not a.required() and not a.locked()


def test_write_auth_then_required(tmp_path):
    a = auth.Auth(tmp_path)
    auth.write_auth(tmp_path, "0123456789")
    assert a.required() and not a.locked()
    assert a.check_password("0123456789", "1.2.3.4") == (True, 0)


def test_unreadable_auth_locks_everything(tmp_path):
    (tmp_path / "auth.json").write_text("{")
    a = auth.Auth(tmp_path)
    assert a.required() and a.locked()
    assert a.check_password("anything", "1.2.3.4")[0] is False
    assert not a.valid_cookie("1.abc")


def test_cookie_valid_expired_tampered(tmp_path):
    auth.write_auth(tmp_path, GOOD)
    a = auth.Auth(tmp_path)
    c = a.make_cookie(now=1000)
    assert a.valid_cookie(c, now=1000 + 2592000 - 1)
    assert not a.valid_cookie(c, now=1000 + 2592001)
    flipped = c[:-1] + ("0" if c[-1] != "0" else "1")
    assert not a.valid_cookie(flipped, now=1001)
    for bad in ("", "x", "1.2.3", None):
        assert not a.valid_cookie(bad, now=1001)


def test_password_change_signs_out(tmp_path):
    auth.write_auth(tmp_path, GOOD)
    a = auth.Auth(tmp_path)
    c = a.make_cookie()
    assert a.valid_cookie(c)
    auth.write_auth(tmp_path, GOOD)
    assert not a.valid_cookie(c)


def test_throttle_schedule(tmp_path):
    auth.write_auth(tmp_path, GOOD)
    a = auth.Auth(tmp_path)
    ip = "5.6.7.8"
    assert [a.check_password("nope", ip, now=0) for _ in range(4)] == [(False, 0)] * 4
    assert a.check_password("nope", ip, now=0) == (False, 60)
    assert a.check_password(GOOD, ip, now=30) == (False, 30)   # still locked: even the right password waits
    assert a.check_password(GOOD, ip, now=61) == (True, 0)     # success resets the count
    for _ in range(4):
        assert a.check_password("nope", ip, now=100) == (False, 0)
    assert a.check_password("nope", ip, now=100) == (False, 60)
    a2 = auth.Auth(tmp_path)
    for _ in range(5):
        a2.check_password("nope", ip, now=0)
    assert a2.check_password("nope", ip, now=61) == (False, 120)  # each further failure doubles the wait


def test_throttle_is_per_ip(tmp_path):
    auth.write_auth(tmp_path, GOOD)
    a = auth.Auth(tmp_path)
    for _ in range(5):
        a.check_password("nope", "1.1.1.1", now=0)
    assert a.check_password(GOOD, "2.2.2.2", now=1) == (True, 0)


def test_global_ceiling(tmp_path):
    auth.write_auth(tmp_path, GOOD)
    a = auth.Auth(tmp_path)
    for i in range(100):
        a.check_password("nope", f"10.0.{i // 250}.{i % 250}", now=0)
    ok, wait = a.check_password(GOOD, "9.9.9.9", now=10)
    assert not ok and wait > 0


def test_imports_without_fastapi():
    code = f"import sys; sys.path.insert(0, {str(BACKEND)!r}); import auth; assert 'fastapi' not in sys.modules and 'starlette' not in sys.modules"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# ---------- the API middleware (Task 2) ----------
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

CORS = {"allow_credentials": True, "allow_origins": ["*"], "allow_methods": ["*"], "allow_headers": ["*"]}


def peer(app, ip):
    """Makes every request arrive from `ip`, as Caddy (127.0.0.1) or a direct caller would."""
    async def shim(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (ip, 5000)}
        await app(scope, receive, send)
    return shim


def make(tmp_path, monkeypatch, ip="127.0.0.1", with_browser=False):
    a = auth.Auth(tmp_path)
    monkeypatch.setattr(auth, "_shared", a)
    app = FastAPI(**auth.docs_kwargs(a))
    for path in ("/api/", "/api/agents", "/api/connector/script", "/"):
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET"])
    app.add_api_route("/api/connector/poll", lambda: {"ok": True}, methods=["POST"])
    if with_browser:
        import browser
        app.include_router(browser.router)
    else:
        app.add_api_route("/api/browser/project/x/index.html", lambda: {"ok": True}, methods=["GET"])
    app.include_router(auth.routes(a))
    auth.protect(app, a, CORS)
    return a, TestClient(peer(app, ip), base_url="https://testserver")


def test_open_without_password(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    for path in ("/api/", "/api/agents", "/api/connector/script", "/", "/api/browser/project/x/index.html"):
        assert c.get(path).status_code == 200, path
    assert c.get("/api/auth/status").json() == {"required": False, "signed_in": False}


def test_loopback_is_not_exempt(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch, ip="127.0.0.1")
    auth.write_auth(tmp_path, GOOD)
    assert c.get("/api/agents").status_code == 401
    assert c.get("/api/connector/script").status_code == 401
    assert c.get("/api/").status_code == 200
    assert c.get("/").status_code == 200
    assert c.post("/api/connector/poll").status_code == 200   # connectors carry their own token


def test_login_flow(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    auth.write_auth(tmp_path, GOOD)
    assert c.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    r = c.post("/api/auth/login", json={"password": GOOD})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    for part in ("aos_session=", "httponly", "secure", "samesite=strict", "max-age=2592000", "path=/"):
        assert part in cookie, part
    assert c.get("/api/agents").status_code == 200
    assert c.get("/api/auth/status").json() == {"required": True, "signed_in": True}
    c.post("/api/auth/logout")
    assert c.get("/api/agents").status_code == 401


def test_login_throttled_returns_429(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch, ip="8.8.8.8")
    auth.write_auth(tmp_path, GOOD)
    codes = [c.post("/api/auth/login", json={"password": "nope"}).status_code for _ in range(5)]
    assert codes == [401, 401, 401, 401, 429]
    r = c.post("/api/auth/login", json={"password": GOOD})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


def test_forwarded_for_only_from_loopback(tmp_path, monkeypatch):
    a, c = make(tmp_path, monkeypatch, ip="8.8.8.8")
    auth.write_auth(tmp_path, GOOD)
    for _ in range(5):
        c.post("/api/auth/login", json={"password": "nope"}, headers={"X-Forwarded-For": "1.1.1.1"})
    assert a.check_password(GOOD, "1.1.1.1") == (True, 0)
    assert a.check_password(GOOD, "8.8.8.8")[0] is False
    a2, c2 = make(tmp_path / "b", monkeypatch, ip="127.0.0.1")
    auth.write_auth(tmp_path / "b", GOOD)
    for _ in range(5):
        c2.post("/api/auth/login", json={"password": "nope"}, headers={"X-Forwarded-For": "1.1.1.1"})
    assert a2.check_password(GOOD, "1.1.1.1")[0] is False   # behind Caddy: the forwarded address is the caller


def test_password_set_without_restart(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    assert c.get("/api/agents").status_code == 200
    auth.write_auth(tmp_path, GOOD)
    assert c.get("/api/agents").status_code == 401


def test_no_cors_when_password_set(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    evil = {"Origin": "https://evil.example"}
    assert "access-control-allow-origin" in c.get("/api/", headers=evil).headers
    auth.write_auth(tmp_path, GOOD)
    assert "access-control-allow-origin" not in c.get("/api/", headers=evil).headers


def test_unreadable_auth_file_refuses_api(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    (tmp_path / "auth.json").write_text("")
    r = c.get("/api/agents")
    assert r.status_code == 401 and "agentos password" in r.json()["detail"]
    assert c.post("/api/connector/poll").status_code == 401
    assert c.get("/api/").status_code == 200


def test_internal_token_scope(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    auth.write_auth(tmp_path, GOOD)
    h = {auth.INTERNAL_HEADER: auth.INTERNAL_TOKEN}
    assert c.get("/api/browser/project/x/index.html", headers=h).status_code == 200
    assert c.get("/api/agents", headers=h).status_code == 401
    assert c.get("/api/browser/project/x/index.html", headers={auth.INTERNAL_HEADER: "guess"}).status_code == 401


def test_docs_off_when_password_set(tmp_path):
    a = auth.Auth(tmp_path)
    assert auth.docs_kwargs(a) == {}
    auth.write_auth(tmp_path, GOOD)
    assert auth.docs_kwargs(a) == {"docs_url": None, "redoc_url": None, "openapi_url": None}


@pytest.mark.parametrize("query", ["", "?inspect=1"])
def test_untrusted_pages_are_sealed(tmp_path, monkeypatch, query):
    import browser
    import storage

    class Files:
        async def find_one(self, *args, **kwargs):
            return {"storage_path": "p", "content_type": "text/html"}

    class Db:
        files = Files()

    async def get_object(path):
        return b"<html><head></head><body>hi</body></html>", "text/html"

    monkeypatch.setattr(browser, "db", lambda: Db())
    monkeypatch.setattr(storage, "get_object", get_object)
    _, c = make(tmp_path, monkeypatch, with_browser=True)
    assert "content-security-policy" not in c.get(f"/api/browser/project/p1/index.html{query}").headers   # local: unchanged
    auth.write_auth(tmp_path, GOOD)
    c.post("/api/auth/login", json={"password": GOOD})
    csp = c.get(f"/api/browser/project/p1/index.html{query}").headers["content-security-policy"]
    assert csp == (browser.SANDBOX_INSPECT if query else browser.SANDBOX_SEALED)
    assert not ("allow-scripts" in csp and "allow-same-origin" in csp)
