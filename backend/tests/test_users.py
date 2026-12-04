# Members: accounts next to the owner's password, their sessions, and what they may not reach.
# No database. Run: python -m pytest tests/test_users.py -n 0
import auth
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

OWNER, MEMBER = "0123456789", "member-pass-1"
CORS = {"allow_credentials": True, "allow_origins": ["*"], "allow_methods": ["*"], "allow_headers": ["*"]}


def make(tmp_path, monkeypatch):
    auth.write_auth(tmp_path, OWNER)
    a = auth.Auth(tmp_path)
    monkeypatch.setattr(auth, "_shared", a)
    app = FastAPI(**auth.docs_kwargs(a))
    for path in ("/api/agents", "/api/memory", "/api/ceo/channel", "/api/providers"):
        app.add_api_route(path, lambda: {"ok": True}, methods=["GET"])
    for path in ("/api/approvals/x/decide", "/api/tasks"):
        app.add_api_route(path, lambda: {"ok": True}, methods=["POST"])
    app.include_router(auth.routes(a))
    auth.protect(app, a, CORS)
    return a, app


def client(app):
    return TestClient(app, base_url="https://localhost")


def login(c, user, pw):
    return c.post("/api/auth/login", json={"username": user, "password": pw} if user else {"password": pw})


def test_add_user_rules(tmp_path, monkeypatch):
    a, _ = make(tmp_path, monkeypatch)
    for bad in ("", "A B", "owner", "x"):
        with pytest.raises(ValueError):
            a.add_user(bad, MEMBER)
    with pytest.raises(ValueError):
        a.add_user("sam", "short")
    a.add_user("Sam", MEMBER)
    assert a.users() == ["sam"]


def test_owner_password_change_keeps_members(tmp_path, monkeypatch):
    a, _ = make(tmp_path, monkeypatch)
    a.add_user("sam", MEMBER)
    old = a.make_cookie(user="sam")
    auth.write_auth(tmp_path, "another-long-password")
    assert a.users() == ["sam"] and not a.valid_cookie(old)  # still a member, signed out


def test_member_login_and_wrong_password(tmp_path, monkeypatch):
    a, app = make(tmp_path, monkeypatch)
    a.add_user("sam", MEMBER)
    c = client(app)
    assert login(c, "sam", "nope-nope-nope").status_code == 401
    assert login(c, "ghost", MEMBER).status_code == 401
    assert login(c, "sam", OWNER).status_code == 401  # the owner's password is not a member's
    r = login(c, "sam", MEMBER)
    assert r.json() == {"ok": True, "user": "sam", "role": "member"}
    s = c.get("/api/auth/status").json()
    assert s["user"] == "sam" and s["role"] == "member"


def test_owner_login_still_works_with_and_without_name(tmp_path, monkeypatch):
    _, app = make(tmp_path, monkeypatch)
    for user in (None, "owner"):
        c = client(app)
        assert login(c, user, OWNER).json()["role"] == "owner"
        assert c.get("/api/agents").status_code == 200


def test_member_blocked_from_owner_areas(tmp_path, monkeypatch):
    a, app = make(tmp_path, monkeypatch)
    a.add_user("sam", MEMBER)
    c = client(app)
    login(c, "sam", MEMBER)
    assert c.get("/api/agents").status_code == 200 and c.post("/api/tasks").status_code == 200
    for path in ("/api/memory", "/api/ceo/channel", "/api/providers", "/api/auth/users"):
        assert c.get(path).status_code == 403, path
    assert c.post("/api/approvals/x/decide").status_code == 403
    assert c.post("/api/auth/users", json={"name": "evil", "password": MEMBER}).status_code == 403
    o = client(app)
    login(o, None, OWNER)
    assert o.get("/api/memory").status_code == 200 and o.post("/api/approvals/x/decide").status_code == 200


def test_owner_manages_users_and_removal_ends_session(tmp_path, monkeypatch):
    _, app = make(tmp_path, monkeypatch)
    o = client(app)
    login(o, None, OWNER)
    assert o.post("/api/auth/users", json={"name": "sam", "password": MEMBER}).status_code == 200
    assert o.post("/api/auth/users", json={"name": "sam", "password": "tiny"}).status_code == 400
    assert o.get("/api/auth/users").json()["users"] == [{"name": "sam", "role": "member"}]
    m = client(app)
    login(m, "sam", MEMBER)
    assert m.get("/api/agents").status_code == 200
    assert o.delete("/api/auth/users/sam").status_code == 200
    assert m.get("/api/agents").status_code == 401
    assert o.delete("/api/auth/users/sam").status_code == 404


def test_cookie_for_one_member_is_not_another(tmp_path, monkeypatch):
    a, _ = make(tmp_path, monkeypatch)
    a.add_user("sam", MEMBER)
    a.add_user("kim", MEMBER)
    forged = a.make_cookie(user="sam").replace("sam".encode().hex(), "kim".encode().hex(), 1)
    assert a.who(forged) is None
    assert a.who(a.make_cookie(user="kim")) == ("kim", "member")
    assert a.who(a.make_cookie()) == ("owner", None)
