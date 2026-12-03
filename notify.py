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

import requests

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
MAX_UPLOAD = 50 * 1000 * 1000   # the Bot API refuses sendVideo above 50MB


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


def clip_caption(index, total, clip):
    """Per-file caption: which clip, its score, and the line to post with it."""
    bits = [f"<b>{index}/{total}</b>"]
    if clip.get("title"):
        bits.append(_escape(clip["title"]))
    if clip.get("score") is not None:
        bits.append(f"score {clip['score']}")
    head = " · ".join(bits)
    body = _escape(clip.get("hook") or clip.get("caption") or "")
    return f"{head}\n{body}"[:1000] if body else head[:1000]


def send_clip(path, chat_id=None, token=None, caption=""):
    """Upload one rendered clip. Returns True when Telegram accepted it.

    ponytail: requests, not hand-rolled multipart. A 17MB video through urllib is a
    correct-but-unreadable block of boundary code, and requests is already installed.
    """
    token = token or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        print("[notify] no telegram credentials - skipping clip upload", flush=True)
        return False
    if not path or not os.path.exists(path):
        print(f"[notify] clip not on disk: {path}", flush=True)
        return False
    size = os.path.getsize(path)
    if size > MAX_UPLOAD:
        # The text notification still went out, so the job is not silent - it just
        # has to be collected from the site instead.
        print(f"[notify] clip too big for the Bot API "
              f"({size/1e6:.0f}MB > {MAX_UPLOAD/1e6:.0f}MB): {os.path.basename(path)}", flush=True)
        return False
    try:
        with open(path, "rb") as fh:
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendVideo",
                data={"chat_id": chat_id, "caption": (caption or "")[:1000],
                      "parse_mode": "HTML", "supports_streaming": "true"},
                files={"video": (os.path.basename(path), fh, "video/mp4")},
                timeout=600)
        if r.json().get("ok"):
            return True
        print(f"[notify] sendVideo refused: {r.text[:300]}", flush=True)
    except Exception as e:
        print(f"[notify] sendVideo {type(e).__name__}: {e}", flush=True)
    return False


def send_clips(clips, chat_id=None, token=None):
    """Upload every rendered clip for one job, in order. Returns (sent, total)."""
    ready = [c for c in clips if c.get("file")]
    sent = 0
    for i, c in enumerate(ready, 1):
        if send_clip(c["file"], chat_id=chat_id, token=token,
                     caption=clip_caption(i, len(ready), c)):
            sent += 1
    return sent, len(ready)
