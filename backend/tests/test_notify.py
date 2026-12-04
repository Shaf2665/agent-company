# Email notifications for approvals: off by default, one mail per approval, failures never raise. No database or network.
# Run: python -m pytest tests/test_notify.py -n 0
import asyncio

import notify

SETTINGS = {"NOTIFY_SMTP_HOST": "smtp.example.com", "NOTIFY_TO": "me@example.com, you@example.com", "NOTIFY_SMTP_USER": "bot@example.com",
            "NOTIFY_SMTP_PASSWORD": "s3cret-pass", "NOTIFY_APP_URL": "http://localhost:8001/"}


def configure(monkeypatch, **extra):
    for k in list(SETTINGS) + ["NOTIFY_FROM", "NOTIFY_SMTP_PORT", "NOTIFY_SMTP_SECURITY"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in {**SETTINGS, **extra}.items():
        monkeypatch.setenv(k, v)


class FakeCursor:
    def __init__(self, docs): self.docs = docs
    def limit(self, n): return self
    async def to_list(self, n): return self.docs


class FakeApprovals:
    def __init__(self, docs): self.docs, self.updates = docs, []
    def find(self, q, proj=None): return FakeCursor(self.docs)
    async def update_one(self, q, op): self.updates.append((q["id"], op))


class FakeDb:
    def __init__(self, docs): self.approvals = FakeApprovals(docs)


def test_off_without_settings(monkeypatch):
    for k in SETTINGS:
        monkeypatch.delenv(k, raising=False)
    assert notify.config() is None
    assert asyncio.run(notify.notify_pending(FakeDb([{"id": "a"}]))) == 0


def test_config_needs_host_and_recipient(monkeypatch):
    configure(monkeypatch)
    monkeypatch.delenv("NOTIFY_TO")
    assert notify.config() is None


def test_config_parses_recipients_and_defaults(monkeypatch):
    configure(monkeypatch)
    c = notify.config()
    assert c["to"] == ["me@example.com", "you@example.com"] and c["port"] == 587 and c["security"] == "starttls"
    assert c["from"] == "bot@example.com" and c["url"] == "http://localhost:8001"


def test_message_has_title_detail_and_link(monkeypatch):
    configure(monkeypatch)
    m = notify.build(notify.config(), {"type": "escalation", "title": "Dev needs\nyou", "detail": "Which database?"})
    assert "\n" not in m["Subject"] and m["Subject"].startswith("[AgentOS]")
    body = m.get_content()
    assert "Which database?" in body and "http://localhost:8001/approvals" in body and "needs your decision" in body


def test_each_approval_is_mailed_once_and_failures_count(monkeypatch):
    configure(monkeypatch)
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, msg: sent.append(msg) if "ok" in msg["Subject"] else (_ for _ in ()).throw(OSError("down")))
    db = FakeDb([{"id": "1", "type": "merge", "title": "ok one"}, {"id": "2", "type": "merge", "title": "bad one"}])
    assert asyncio.run(notify.notify_pending(db)) == 1 and len(sent) == 1
    assert ("1", {"$set": {"notified": True}}) in db.approvals.updates
    assert ("2", {"$inc": {"notify_tries": 1}}) in db.approvals.updates
