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
from fastapi import FastAPI, WebSocket  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

CORS = {"allow_credentials": True, "allow_origins": ["*"], "allow_methods": ["*"], "allow_headers": ["*"]}


def peer(app, ip):
    """Makes every request arrive from `ip`, as Caddy (127.0.0.1) or a direct caller would."""
    async def shim(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, "client": (ip, 5000)}
        await app(scope, receive, send)
    return shim


def make(tmp_path, monkeypatch, ip="127.0.0.1", with_browser=False, base_url="https://localhost"):
    a = auth.Auth(tmp_path)
    monkeypatch.setattr(auth, "_shared", a)
    app = FastAPI(**auth.docs_kwargs(a))
    for path in ("/api/", "/api/agents", "/api/connector/script", "/"):
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET"])
    app.add_api_route("/api/connector/poll", lambda: {"ok": True}, methods=["POST"])
    app.add_api_route("/api/things", lambda: {"ok": True}, methods=["POST"])
    if with_browser:
        import browser
        app.include_router(browser.router)
    else:
        app.add_api_route("/api/browser/project/x/index.html", lambda: {"ok": True}, methods=["GET"])
    app.include_router(auth.routes(a))
    auth.protect(app, a, CORS)
    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.close()
    app.add_api_websocket_route("/api/cli/signin/{vendor}", ws)
    return a, TestClient(peer(app, ip), base_url=base_url)


def test_open_without_password(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    for path in ("/api/", "/api/agents", "/api/connector/script", "/", "/api/browser/project/x/index.html"):
        assert c.get(path).status_code == 200, path
    s = c.get("/api/auth/status").json()
    assert s["required"] is False and s["signed_in"] is False and s["user"] is None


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
    s = c.get("/api/auth/status").json()
    assert s["required"] is True and s["signed_in"] is True and s["role"] == "owner"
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
        c2.post("/api/auth/login", json={"password": "nope"}, headers={"X-Forwarded-For": "6.6.6.6, 1.1.1.1"})
    assert a2.check_password(GOOD, "1.1.1.1")[0] is False   # behind a proxy: the address the proxy appended is the caller
    assert a2.check_password(GOOD, "6.6.6.6") == (True, 0)  # the leftmost value is whatever the client typed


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


def _signed_in(c):
    c.post("/api/auth/login", json={"password": GOOD})
    value = c.cookies.get(auth.Auth.COOKIE)
    c.cookies.clear()
    return value


def test_cookie_name_is_host_prefixed(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    auth.write_auth(tmp_path, GOOD)
    r = c.post("/api/auth/login", json={"password": GOOD})
    assert r.headers["set-cookie"].startswith("__Host-aos_session=")   # no other sslip.io site can set or overwrite it


def test_cross_site_requests_refused(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    auth.write_auth(tmp_path, GOOD)
    cookie = {"Cookie": f"{auth.Auth.COOKIE}={_signed_in(c)}"}
    assert c.post("/api/things", headers={**cookie, "Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert c.post("/api/things", headers={**cookie, "Sec-Fetch-Site": "same-site"}).status_code == 403   # another *.sslip.io page
    assert c.get("/api/agents", headers={**cookie, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/things", headers={**cookie, "Origin": "https://evil.sslip.io"}).status_code == 403   # older browsers
    assert c.post("/api/things", headers={**cookie, "Origin": "https://localhost"}).status_code == 200
    assert c.post("/api/things", headers={**cookie, "Origin": "https://agents.example.com", "X-Forwarded-Host": "agents.example.com"}).status_code == 200
    assert c.post("/api/things", headers=cookie).status_code == 200   # no browser headers: scripts and connectors


def test_tossed_or_malformed_cookies(tmp_path, monkeypatch):
    _, c = make(tmp_path, monkeypatch)
    auth.write_auth(tmp_path, GOOD)
    good = _signed_in(c)
    name = auth.Auth.COOKIE
    assert c.get("/api/agents", headers={"Cookie": f"{name}=junk; {name}={good}"}).status_code == 200
    for bad in ("².x", "1.é", "9" * 400 + ".abc", ".", "x.y.z"):
        assert c.get("/api/agents", headers={"Cookie": f"{name}={bad}".encode("utf-8")}).status_code == 401, bad
    assert c.get("/api/auth/status", headers={"Cookie": f"{name}={good}; {name}=junk"}).json()["signed_in"] is True


def test_preview_key_route(tmp_path, monkeypatch):
    import browser
    import storage

    class Files:
        async def find_one(self, *args, **kwargs):
            return {"storage_path": "p", "content_type": "text/css"}

    class Db:
        files = Files()

    async def get_object(path):
        return b"body{}", "text/css"

    monkeypatch.setattr(browser, "db", lambda: Db())
    monkeypatch.setattr(storage, "get_object", get_object)
    a, c = make(tmp_path, monkeypatch, with_browser=True)
    assert c.get("/api/browser/p/anything/p1/app.css").status_code == 200   # no password: open, as before
    auth.write_auth(tmp_path, GOOD)
    key = a.preview_key("p1")
    sealed = {"Sec-Fetch-Site": "cross-site"}   # what a sealed page's own requests look like
    r = c.get(f"/api/browser/p/{key}/p1/app.css", headers=sealed)
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
    refused = (401, 403)
    assert c.get(f"/api/browser/p/{key}/p2/app.css", headers=sealed).status_code in refused    # the key is per project
    assert c.get("/api/browser/p/guess/p1/app.css", headers=sealed).status_code in refused
    assert c.get("/api/browser/p/guess/p1/app.css").status_code == 401
    assert c.post(f"/api/browser/p/{key}/p1/app.css", headers=sealed).status_code in refused
    auth.write_auth(tmp_path, GOOD)
    assert c.get(f"/api/browser/p/{key}/p1/app.css", headers=sealed).status_code in refused    # a new password makes new keys


def test_screenshots_use_the_preview_key(tmp_path, monkeypatch):
    import shots
    a = auth.Auth(tmp_path)
    monkeypatch.setattr(auth, "_shared", a)
    auth.write_auth(tmp_path, GOOD)
    assert shots.drive_url("p1", "/index.html") == f"http://127.0.0.1:8001/api/browser/p/{a.preview_key('p1')}/p1/index.html"
    assert shots.drive_url("p1", "x.html").startswith(shots.INTERNAL)


def test_inspect_mode_allows_no_forms():
    import browser
    assert "allow-forms" not in browser.SANDBOX_INSPECT and "allow-scripts" not in browser.SANDBOX_INSPECT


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


# ---------- DNS rebinding: no password means loopback names only ----------
def test_loopback_host():
    for h in ("localhost", "LOCALHOST:3000", "127.0.0.1:8001", "[::1]:8001", "127.0.0.1"):
        assert auth.loopback_host(h), h
    for h in ("evil.com", "127.0.0.1.evil.com", "localhost.evil.com:8001", "", "[::2]:80"):
        assert not auth.loopback_host(h), h


def test_rebinding_refused_without_password(tmp_path, monkeypatch):
    from starlette.websockets import WebSocketDisconnect
    _, c = make(tmp_path, monkeypatch, base_url="http://evil.com:8001")
    r = c.get("/api/agents")
    assert r.status_code == 403 and r.json()["detail"] == auth.UNKNOWN_HOST
    with pytest.raises(WebSocketDisconnect) as e:
        with c.websocket_connect("/api/cli/signin/codex", headers={"host": "evil.com:8001"}) as w:
            w.receive_text()
    assert e.value.code == 4403
    with c.websocket_connect("/api/cli/signin/codex", headers={"host": "localhost:8001"}) as w:
        assert w.receive()["type"] == "websocket.close"   # reached the endpoint (which accepts, then closes)
    assert c.get("/").status_code == 200   # the dashboard files hold no data


def test_loopback_hosts_pass(tmp_path, monkeypatch):
    for base in ("http://localhost:8001", "http://127.0.0.1:8001"):
        _, c = make(tmp_path, monkeypatch, base_url=base)
        assert c.get("/api/agents").status_code == 200, base


# ---------- no password: other websites must not read the API (CORS_ORIGINS="*" let them) ----------
def test_other_sites_refused_without_password(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTOS_DEV_ORIGIN", raising=False)
    monkeypatch.setenv("CORS_ORIGINS", "*")
    _, c = make(tmp_path, monkeypatch)
    evil = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
    r = c.get("/api/agents", headers=evil)
    assert r.status_code == 403 and r.json()["detail"] == auth.CROSS_SITE
    assert c.post("/api/things", headers={"Origin": "https://evil.example"}).status_code == 403   # browsers without Sec-Fetch-Site
    # an app an agent built, on another localhost port, is "same-site" but not the dashboard
    assert c.get("/api/agents", headers={"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-site"}).status_code == 403
    assert c.get("/api/agents", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200
    assert c.get("/api/agents", headers={"Sec-Fetch-Site": "none"}).status_code == 200   # typed into the address bar
    assert c.get("/api/agents").status_code == 200   # scripts, curl, connectors
    assert c.get("/", headers=evil).status_code == 200   # the dashboard files hold no data


def test_trusted_origins_allowed_without_password(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTOS_DEV_ORIGIN", "http://localhost:3000")   # agentos start --dev
    monkeypatch.setenv("CORS_ORIGINS", "https://my.dashboard.example,*")
    _, c = make(tmp_path, monkeypatch)
    assert c.get("/api/agents", headers={"Origin": "http://localhost:3000", "Sec-Fetch-Site": "same-site"}).status_code == 200
    assert c.get("/api/agents", headers={"Origin": "https://my.dashboard.example", "Sec-Fetch-Site": "cross-site"}).status_code == 200
    assert c.get("/api/agents", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}).status_code == 403
