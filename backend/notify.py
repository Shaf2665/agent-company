"""Email notifications for things that need the owner (escalations, merge approvals). Off unless configured.

Settings in backend/.env: NOTIFY_SMTP_HOST, NOTIFY_SMTP_PORT (587), NOTIFY_SMTP_USER, NOTIFY_SMTP_PASSWORD,
NOTIFY_FROM, NOTIFY_TO, NOTIFY_SMTP_SECURITY (starttls | ssl | none; default starttls), NOTIFY_APP_URL (link in the mail).
Standard library only. Each approval is mailed once; a failed send is retried a few times, then given up.
"""
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

log = logging.getLogger("agentos.notify")
TYPES = ("escalation", "merge", "requirement_done", "project_proposal")
MAX_TRIES = 3


def config():
    """The mail settings, or None when notifications are off or incomplete."""
    host, to = os.environ.get("NOTIFY_SMTP_HOST", "").strip(), os.environ.get("NOTIFY_TO", "").strip()
    if not host or not to:
        return None
    user = os.environ.get("NOTIFY_SMTP_USER", "").strip()
    return {"host": host, "port": int(os.environ.get("NOTIFY_SMTP_PORT") or 587), "user": user,
            "password": os.environ.get("NOTIFY_SMTP_PASSWORD", ""), "from": os.environ.get("NOTIFY_FROM", "").strip() or user or "agentos@localhost",
            "to": [x.strip() for x in to.split(",") if x.strip()],
            "security": (os.environ.get("NOTIFY_SMTP_SECURITY") or "starttls").lower(),
            "url": os.environ.get("NOTIFY_APP_URL", "").strip().rstrip("/")}


def build(cfg, ap):
    """The email for one approval."""
    kind = {"escalation": "needs your decision", "merge": "waiting for your merge approval",
            "requirement_done": "finished and needs your sign-off", "project_proposal": "proposes a new project"}.get(ap.get("type"), "needs you")
    msg = EmailMessage()
    msg["Subject"] = f"[AgentOS] {ap.get('title', 'Approval')}"[:200].replace("\r", " ").replace("\n", " ")
    msg["From"], msg["To"] = cfg["from"], ", ".join(cfg["to"])
    link = f"\n\nOpen it: {cfg['url']}/approvals" if cfg["url"] else ""
    msg.set_content(f"{ap.get('title', 'An approval')} is {kind}.\n\n{(ap.get('detail') or '')[:1500]}{link}\n")
    return msg


def send(cfg, msg):
    """Sends one message. Raises on failure."""
    ctx = ssl.create_default_context()
    if cfg["security"] == "ssl":
        s = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=20, context=ctx)
    else:
        s = smtplib.SMTP(cfg["host"], cfg["port"], timeout=20)
    with s:
        if cfg["security"] == "starttls":
            s.starttls(context=ctx)
        if cfg["user"]:
            s.login(cfg["user"], cfg["password"])
        s.send_message(msg)


async def notify_pending(db):
    """Mails every pending approval that has not been mailed. Returns how many were sent."""
    import asyncio
    cfg = config()
    if not cfg:
        return 0
    sent = 0
    q = {"status": "pending", "type": {"$in": list(TYPES)}, "notified": {"$ne": True}, "notify_tries": {"$not": {"$gte": MAX_TRIES}}}
    for ap in await db.approvals.find(q, {"_id": 0}).limit(20).to_list(20):
        try:
            await asyncio.to_thread(send, cfg, build(cfg, ap))
            await db.approvals.update_one({"id": ap["id"]}, {"$set": {"notified": True}})
            sent += 1
        except Exception as e:  # never raises into the scheduler; the password is never logged
            log.warning("notification for approval %s failed: %s", ap["id"], type(e).__name__)
            await db.approvals.update_one({"id": ap["id"]}, {"$inc": {"notify_tries": 1}})
    return sent
