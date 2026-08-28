"""Telegram notification for finished jobs.

Today: one chat, yours. The seam for per-user notifications later is the jobs table's
telegram_chat_id column — a job notifies its own chat if it has one, otherwise the
default. Accounts, a connect button, and a token per user are the missing pieces, and
none of them change this function.

ponytail: urllib, not python-telegram-bot. Sending one message is one POST; a bot
FRAMEWORK is for receiving updates, which nothing here does yet.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")


def _load_env():
    """ClipAble's bot belongs to ClipAble, so its token lives in this project's .env,
    not in the machine-wide ~/.env. A key that only one project uses should not be
    readable by every script on the box.

    ponytail: six lines instead of python-dotenv. Existing environment always wins,
    so a deployment can override without editing the file.
    """
    try:
        with open(ENV_FILE, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip())
    except FileNotFoundError:
        pass


_load_env()

API = "https://api.telegram.org/bot{token}/sendMessage"
LIMIT = 4096          # Telegram's hard cap on a single message


def _escape(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def job_message(job, clips, details=False):
    """Outcome first, real evidence, run id — never 'completed successfully'."""
    n = len(clips)
    head = (f"✅ <b>ClipAble</b>: {n} clip{'s' if n != 1 else ''} ready (job {job['id']})"
            if n else f"⚠️ <b>ClipAble</b>: job {job['id']} finished with no clips")
    lines = [head, _escape(job["url"])[:120]]
    if not details:
        lines.append("\nOpen ClipAble to play or save them.")
        return "\n".join(lines)

    for i, c in enumerate(clips, 1):
        title = _escape(c.get("title") or "(untitled)")
        if c.get("title_supported") is False:
            title += "  ⚠️ not supported by the clip"
        lines += [f"\n<b>{i}. {title}</b>",
                  f"{c.get('duration_s')}s · score {c.get('score')}"]
        if c.get("caption"):
            lines.append(_escape(c["caption"])[:400])
        if c.get("hashtags"):
            lines.append(_escape(" ".join(c["hashtags"][:8])))
    return "\n".join(lines)


def send(text, chat_id=None, token=None):
    """Returns True when Telegram accepted it. Never raises — a notification that
    fails must not fail the job that already produced real clips."""
    token = token or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        print("[notify] no TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID - skipping", flush=True)
        return False
    body = urllib.parse.urlencode({
        "chat_id": chat_id, "text": text[:LIMIT],
        "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(API.format(token=token), data=body, timeout=30) as r:
            return json.load(r).get("ok", False)
    except urllib.error.HTTPError as e:
        print(f"[notify] telegram {e.code}: {e.read()[:200]}", flush=True)
    except Exception as e:
        print(f"[notify] {type(e).__name__}: {e}", flush=True)
    return False
