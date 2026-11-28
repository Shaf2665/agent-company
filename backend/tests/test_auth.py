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
