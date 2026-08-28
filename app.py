"""ClipAble slice UI+API. Deliberately one ugly page — the design pass comes after
step 1 proves acquisition works. Run: py -m uvicorn app:app --reload --port 8000"""
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse, JSONResponse, Response
import base64
import json
import os
import secrets
from urllib.parse import parse_qsl

from core import db, create_job, get_job

app = FastAPI(title="ClipAble")

PASSWORD = os.environ.get("CLIPABLE_PASSWORD", "")


@app.middleware("http")
async def require_password(request, call_next):
    """A password is mandatory. No host-based exemption — a tunnel makes every
    remote request arrive from 127.0.0.1, so "trust localhost" would wave the whole
    internet through the moment a proxy sits in front. Local dev sets the variable
    too; that costs one env var and removes an entire class of mistake.
    """
    if not PASSWORD:
        return Response("CLIPABLE_PASSWORD is not set; refusing to serve",
                        status_code=503)
    header = request.headers.get("authorization", "")
    supplied = ""
    if header.startswith("Basic "):
        try:
            supplied = base64.b64decode(header[6:]).decode("utf-8", "replace").partition(":")[2]
        except Exception:
            supplied = ""
    if not secrets.compare_digest(supplied, PASSWORD):
        return Response("unauthorized", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="ClipAble"'})
    return await call_next(request)


PAGE = """<!doctype html><meta charset=utf-8><title>ClipAble</title>
<style>body{font:15px system-ui;max-width:820px;margin:40px auto;padding:0 16px}
input,button{font:inherit;padding:8px}input[name=url]{width:100%%}
table{width:100%%;border-collapse:collapse;margin-top:24px}td,th{text-align:left;padding:6px;border-bottom:1px solid #ddd}
.failed{color:#b00}.done{color:#070}.err{font-size:12px;color:#b00}
.warn{font-size:12px;color:#a15c00;background:#fff6e5;padding:4px 6px;border-radius:4px;margin:2px 0}
.clip{padding:7px 0;border-bottom:1px solid #eee}.clip a{margin-right:12px;font-size:16px}
.meta{color:#777;font-size:12px}.t{font-size:13px;margin-top:2px}
@media(max-width:600px){body{margin:12px auto}td,th{padding:4px;font-size:13px}
input,button,select{font-size:16px}}</style>
<meta name=viewport content="width=device-width,initial-scale=1">
<h2>ClipAble</h2>
<form method=post action=/jobs>
<p><input name=url placeholder="https://www.youtube.com/watch?v=..." required></p>
<p>engine <select name=engine>
<option value=clipinn>clipinn — scored viral clips, 9:16, subtitles</option>
<option value=raw>raw — plain time range</option></select>
start <input name=start_s value=0 size=6> end <input name=end_s value=30 size=6> s
<button>Clip</button></p>
<p><label><input type=checkbox name=notify_details value=1> Telegram: include titles, captions and hashtags</label></p>
<p style="color:#666;font-size:13px">raw uses the start/end seconds. clipinn ignores them and picks its own moments.</p></form>
<table><thead><tr><th>#<th>url<th>engine<th>status<th>clips</tr></thead>
<tbody id=rows>%s</tbody></table>
<script>
// Refresh only the rows. A full page reload every 3s wiped whatever you were typing
// and threw away scroll position — unusable on a phone. Poll only while something is
// actually in flight, and back off when the tab is hidden.
async function tick() {
  if (document.hidden) return;
  try {
    const r = await fetch('/rows', {cache: 'no-store'});
    if (r.ok) document.getElementById('rows').innerHTML = await r.text();
  } catch (e) { /* a dropped poll is not worth interrupting the page for */ }
}
setInterval(tick, 3000);
</script>"""

def _title_flag(c):
    """A generated title that asserts something the clip never said must not look
    ready to post. Unchecked is shown too — silence would read as approval."""
    if c.get("title_supported") is False:
        return f'<div class=warn><b>title not supported by the clip</b> — {c.get("title_problem","")}</div>'
    if c.get("title_supported") is None and "title_supported" in c:
        return '<div class=warn>title unverified</div>'
    return ""


def row(j):
    err = f'<div class=err>{(j["error"] or "")[:200]}</div>' if j["error"] else ""
    clips = json.loads(j["clips_json"]) if j["clips_json"] else []
    links = "".join(
        f'<div class=clip>'
        f'<a href="/download/{j["id"]}/{i}?inline=1">&#9654; play</a> '
        f'<a href="/download/{j["id"]}/{i}">&#11015; save</a> '
        f'<span class=meta>{c.get("duration_s") or "?"}s'
        f'{" · score " + str(c["score"]) if c.get("score") else ""}</span>'
        f'{"<div class=t>" + c["title"] + "</div>" if c.get("title") else ""}'
        f'{_title_flag(c)}</div>'
        for i, c in enumerate(clips))
    if j["status"] == "paused":
        links += '<div class=err>needs a scoring decision (no LLM key)</div>'
    return (f'<tr><td>{j["id"]}<td>{j["url"][:48]}{err}<td>{j["engine"]}'
            f'<td class={j["status"]}>{j["status"]}<td>{links}</tr>')


@app.get("/", response_class=HTMLResponse)
def index():
    jobs = db().execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 25").fetchall()
    return PAGE % "".join(row(j) for j in jobs)

@app.get("/rows", response_class=HTMLResponse)
def rows():
    jobs = db().execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 25").fetchall()
    return "".join(row(j) for j in jobs)


@app.post("/jobs")
async def submit(request: Request):
    # ponytail: parse the urlencoded body directly. Both Form(...) and request.form()
    # hard-require python-multipart, a dependency earned only when file uploads exist.
    f = dict(parse_qsl((await request.body()).decode()))
    url = (f.get("url") or "").strip()
    if not url:
        return JSONResponse({"error": "url required"}, status_code=400)
    end = f.get("end_s")
    create_job(url, float(f.get("start_s") or 0), float(end) if end else None,
               engine=f.get("engine") or "raw",
               notify_details=bool(f.get("notify_details")))
    return RedirectResponse("/", status_code=303)

@app.get("/jobs/{job_id}")
def status(job_id: int):
    j = get_job(job_id)
    return JSONResponse(dict(j) if j else {"error": "not found"}, status_code=200 if j else 404)

@app.get("/download/{job_id}/{idx}")
def download(job_id: int, idx: int, inline: int = 0):
    """inline=1 plays in the browser; otherwise it downloads.

    On a phone, an attachment lands in Files and stops there. Playing it inline lets
    you long-press and save straight to Photos, which is what you actually want.
    """
    j = get_job(job_id)
    clips = json.loads(j["clips_json"]) if j and j["clips_json"] else []
    if idx >= len(clips) or not clips[idx].get("file"):
        return JSONResponse({"error": "not ready"}, status_code=404)
    path = clips[idx]["file"]
    if inline:
        return FileResponse(path, media_type="video/mp4")
    return FileResponse(path, filename=f"clipable-{job_id}-{idx+1}.mp4")

@app.get("/healthz")
def healthz():
    c = db()
    q = c.execute("SELECT status,COUNT(*) n FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in q}
