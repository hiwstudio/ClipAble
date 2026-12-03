"""ClipAble web tier — Creator Soft (direction C).

Warm neutrals, one obvious action, 9:16 cards, plain language. The design decisions
that matter here: the clip is the hero (big vertical cards, not a table row), progress
speaks in sentences rather than stage names, and a title the verification gate could
not support is shown ON the clip — it is a normal state of this product, not an error.

Run: py -m uvicorn app:app --port 8000
"""
import base64
import json
import os
import secrets
import time
from urllib.parse import parse_qsl

from fastapi import FastAPI, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse, Response)

import sessions
from core import (MEDIA, clips_today, db, create_job, get_daily_limit, get_job,
                  list_users, poster, verify_user)
from engines import (SMART_ZONES, available_fonts, available_looks, available_styles,
                     clean_text_style)

app = FastAPI(title="ClipAble")

LOCAL = {"127.0.0.1", "::1", "localhost"}


@app.middleware("http")
async def require_account(request: Request, call_next):
    """Every request is attributed to an account, or refused.

    Accounts exist so people's work stays separate: what you can list, download,
    restyle or delete is scoped to what you submitted. That check lives here and in
    one query helper, never sprinkled across routes where one omission leaks
    somebody else's clips.

    Two ways in: a signed session cookie (browsers - set once at /login, good for
    60 days, survives closing the tab or backgrounding the phone) or HTTP Basic
    (curl/API use, kept only as a fallback). Basic Auth was the ONLY mechanism
    before this: it has no persistence of its own, so mobile browsers routinely
    dropped it and the site appeared to log people out on its own. It never did -
    there was simply never a real session to keep.
    """
    if request.url.path in ("/login", "/logout"):
        return await call_next(request)

    host = request.client.host if request.client else ""
    user = sessions.read_cookie(request.cookies.get(sessions.COOKIE_NAME, ""))

    if not user:
        header = request.headers.get("authorization", "")
        name = password = ""
        if header.startswith("Basic "):
            try:
                decoded = base64.b64decode(header[6:]).decode("utf-8", "replace")
                name, _, password = decoded.partition(":")
            except Exception:
                name = password = ""
        user = verify_user(name, password) if name else None

    if not user:
        # No accounts yet? Then this box is being set up, and only its own console
        # may reach it. Never open to the network just because the table is empty.
        if not any(True for _ in list_users()):
            if host in LOCAL:
                request.state.user = "setup"
                return await call_next(request)
            return Response("no accounts exist yet - create one with accounts.py",
                            status_code=503)
        # A browser navigating in gets the login page; a script/fetch call gets a
        # plain 401 it can actually handle, rather than a redirect it has to chase.
        if "text/html" in request.headers.get("accept", ""):
            return RedirectResponse(f"/login?next={request.url.path}")
        return Response("unauthorized", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="ClipAble"'})

    request.state.user = user
    return await call_next(request)


LOGIN_PAGE = """<!doctype html><meta charset=utf-8><title>ClipAble</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<link rel=preconnect href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@500;700;800&display=swap" rel=stylesheet>
<style>
:root{{--bg:#faf9f7;--surface:#fff;--line:#e7e3dc;--ink:#1c1917;--ink-2:#6f6a62;
  --ink-3:#7d766b;--accent:#f97316;--accent-ink:#c2540a;--accent-bg:#fff1e6}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
  background:var(--bg);color:var(--ink);font:500 16px 'Manrope',system-ui,sans-serif}}
form{{width:min(360px,90vw);background:var(--surface);border:1px solid var(--line);
  border-radius:16px;padding:28px;display:flex;flex-direction:column;gap:12px}}
.brand{{display:flex;align-items:center;gap:8px;font-weight:800;font-size:18px;margin-bottom:6px}}
input{{height:46px;padding:0 14px;background:var(--bg);border:1px solid var(--line);
  border-radius:10px;font:500 16px 'Manrope',system-ui,sans-serif;color:var(--ink)}}
button{{height:46px;border:0;border-radius:999px;background:var(--accent);color:#fff;
  font:700 15px 'Manrope',system-ui,sans-serif;cursor:pointer}}
.err{{color:var(--accent-ink);font-size:13.5px;background:var(--accent-bg);
  border-radius:8px;padding:8px 12px}}
.hint{{font-size:12.5px;color:var(--ink-3);text-align:center;margin-top:2px}}
</style>
<form method=post action="/login?next={next}">
  <div class=brand>
    <svg width=20 height=20 viewBox="0 0 24 24" fill=none stroke="#f97316" stroke-width=2.2 stroke-linecap=round><path d="M4 4v16l7-5 7 5V4z"/></svg>
    ClipAble
  </div>
  {error}
  <input name=name placeholder="Username" autocapitalize=off autocorrect=off required autofocus>
  <input name=password type=password placeholder="Password" required>
  <button>Log in</button>
  <p class=hint>Stays signed in on this device for 60 days.</p>
</form>"""


@app.get("/login", response_class=HTMLResponse)
def login_page(next: str = "/", error: str = ""):
    err = f'<div class=err>{esc(error)}</div>' if error else ""
    return LOGIN_PAGE.format(next=esc(next), error=err)


@app.post("/login")
async def login_submit(request: Request):
    f = dict(parse_qsl((await request.body()).decode()))
    next_path = f.get("next") or "/"
    if not next_path.startswith("/"):
        next_path = "/"           # never redirect off this site
    user = verify_user(f.get("name", ""), f.get("password", ""))
    if not user:
        from urllib.parse import quote
        return RedirectResponse(
            f"/login?next={quote(next_path)}&error=" + quote("Wrong username or password."),
            status_code=303)
    resp = RedirectResponse(next_path, status_code=303)
    resp.set_cookie(sessions.COOKIE_NAME, sessions.make_cookie(user),
                    max_age=sessions.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", secure=True)
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(sessions.COOKIE_NAME)
    return resp


PAGE = """<!doctype html><meta charset=utf-8><title>ClipAble</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<link rel=preconnect href="https://fonts.googleapis.com">
<link rel=preconnect href="https://fonts.gstatic.com" crossorigin>
<link rel=stylesheet href="https://fonts.googleapis.com/css2?family=Manrope:wght@500;600;700;800&family=IBM+Plex+Mono:wght@500&display=swap">
<style>
:root{
  --bg:#faf9f7; --surface:#fff; --subtle:#f3f1ed;
  --line:#e0ddd6;
  --ink:#1c1917; --ink-2:#6f6a62; --ink-3:#7d766b;
  --accent:#f97316; --accent-ink:#c2540a; --accent-bg:#fff1e6;
  --warn-bg:#fdf3d8; --warn-ink:#8a6410;
  --bad-bg:#fdeaea; --bad-ink:#c03434;
  --r-card:16px; --r-clip:14px;
  --dur:180ms; --ease:cubic-bezier(.2,1.2,.3,1);
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:500 15px/1.5 'Manrope',system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;font-feature-settings:"ss01"}
.mono{font-family:'IBM Plex Mono',ui-monospace,monospace;font-variant-numeric:tabular-nums}
.wrap{max-width:760px;margin:0 auto;padding:20px 20px 64px}
::selection{background:var(--accent-bg);color:var(--accent-ink)}
*{scrollbar-width:thin;scrollbar-color:var(--line) transparent}
a{color:var(--accent-ink);text-decoration:none}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}

header{display:flex;align-items:center;justify-content:space-between;margin-bottom:20px}
.brand{display:flex;align-items:center;gap:9px;font-size:17px;font-weight:800;letter-spacing:-.02em}
.tg{width:34px;height:34px;border-radius:999px;background:var(--accent-bg);
  display:flex;align-items:center;justify-content:center}

form{background:var(--surface);border-radius:var(--r-card);padding:18px;
  box-shadow:0 1px 3px rgba(28,25,23,.05);display:flex;flex-direction:column;gap:12px}
h1{font-size:21px;font-weight:800;letter-spacing:-.025em;margin:0;line-height:1.25}
input[type=url],input[type=text],select{width:100%;height:46px;padding:0 14px;
  background:var(--bg);border:1px solid var(--line);border-radius:10px;
  font:500 16px 'Manrope',system-ui,sans-serif;color:var(--ink)}
input::placeholder{color:var(--ink-3)}
button{height:46px;border:0;border-radius:999px;background:var(--accent);color:#fff;
  font:800 15px 'Manrope',system-ui,sans-serif;box-shadow:0 2px 6px rgba(249,115,22,.25);
  transition:transform var(--dur) var(--ease)}
button:active{transform:scale(.98)}
.opts{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.opts label{display:flex;align-items:center;gap:7px;font-size:13px;color:var(--ink-2);
  min-height:44px}
.opts select{width:auto;height:44px;font-size:14px}
input[type=checkbox]{width:20px;height:20px;accent-color:var(--accent)}
.hint{font-size:12.5px;color:var(--ink-3)}
details#adv{border-top:1px solid var(--line);padding-top:12px}
details#adv summary{font-size:13px;font-weight:700;color:var(--accent-ink);
  cursor:pointer;min-height:44px;display:flex;align-items:center}
details#adv summary::marker{color:var(--ink-3)}
.advbody{display:flex;flex-direction:column;gap:12px;padding-top:4px}
.row{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.row label{display:flex;flex-direction:column;gap:6px;font-size:12px;font-weight:700;
  color:var(--ink-2)}
.row select,.row input{width:100%;height:44px;padding:0 10px;background:var(--bg);
  border:1px solid var(--line);border-radius:10px;font:500 16px 'Manrope',system-ui,sans-serif;
  color:var(--ink)}
.lbl{display:block;font-size:12px;font-weight:700;color:var(--ink-2);margin-bottom:8px;
  letter-spacing:.02em}
.seg{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.seg input{position:absolute;opacity:0;pointer-events:none}
.seg label{display:flex;align-items:center;justify-content:center;min-height:44px;
  background:var(--bg);border:1px solid var(--line);border-radius:10px;cursor:pointer;
  font-size:13px;font-weight:700;color:var(--ink-2)}
.seg input:checked+label{border-color:var(--accent);background:var(--accent-bg);
  color:var(--accent-ink)}
.seg input:focus-visible+label{outline:2px solid var(--accent);outline-offset:2px}
.styleset{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.styleset input{position:absolute;opacity:0;pointer-events:none}
.styleset label{display:flex;flex-direction:column;align-items:center;gap:6px;
  padding:10px 4px;min-height:44px;background:var(--bg);border:1px solid var(--line);
  border-radius:12px;cursor:pointer;text-align:center;
  transition:border-color var(--dur) var(--ease),background var(--dur) var(--ease)}
.styleset label:active{transform:scale(.98)}
.styleset input:checked+label{border-color:var(--accent);background:var(--accent-bg)}
.styleset input:focus-visible+label{outline:2px solid var(--accent);outline-offset:2px}
.styleset .nm{font-size:11px;font-weight:700;color:var(--ink-2);line-height:1.2}
.styleset input:checked+label .nm{color:var(--accent-ink)}
.styleset svg{display:block}
.looks{display:flex;flex-direction:column;gap:10px}
.lookset{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.lookset input{position:absolute;opacity:0;pointer-events:none}
.lookset label{display:flex;flex-direction:column;align-items:center;gap:6px;
  padding:8px 6px 10px;background:var(--bg);border:1px solid var(--line);border-radius:12px;
  cursor:pointer;text-align:center}
.lookset input:checked+label{border-color:var(--accent);background:var(--accent-bg)}
.lookset input:focus-visible+label{outline:2px solid var(--accent);outline-offset:2px}
.lookset .nm{font-size:11px;font-weight:700;color:var(--ink-2);line-height:1.2}
.lookset input:checked+label .nm{color:var(--accent-ink)}
.swatch{display:flex;align-items:center;justify-content:center;width:100%;height:44px;
  border-radius:8px;background:#2a2320;font-size:21px;line-height:1;paint-order:stroke fill}
.swatch span{padding:1px 5px}
details.custom summary{font-size:13px;font-weight:700;color:var(--accent-ink);cursor:pointer;
  min-height:44px;display:flex;align-items:center;gap:6px}
.layer{margin:0 0 10px;padding:12px;border:1px solid var(--line);border-radius:12px;
  display:flex;flex-direction:column;gap:10px;min-width:0}
.layer legend{padding:0 6px;font-size:12px;font-weight:800;color:var(--ink)}
.row input[type=color]{padding:3px 4px;cursor:pointer}
.row input[type=range]{padding:0;accent-color:var(--accent)}
.checks{display:flex;flex-wrap:wrap;gap:2px 16px}
.checks label{display:flex;align-items:center;gap:7px;min-height:40px;font-size:13px;
  font-weight:600;color:var(--ink-2)}
.layer label.off{opacity:.45}

.job{margin-bottom:28px}
.working{padding:16px;background:var(--accent-bg);border-radius:var(--r-card);
  display:flex;align-items:center;gap:12px}
.spin{width:36px;height:36px;border-radius:999px;border:3px solid rgba(249,115,22,.25);
  border-top-color:var(--accent);flex-shrink:0;animation:sp 900ms linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.working b{display:block;font-size:13.5px;font-weight:800;color:var(--accent-ink)}
.working span{font-size:12px;color:#8a5a33}

.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media(min-width:620px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}}
.clip{display:flex;flex-direction:column;gap:8px}
.thumb{position:relative;aspect-ratio:9/16;border-radius:var(--r-clip);overflow:hidden;
  background:var(--subtle);box-shadow:0 1px 3px rgba(28,25,23,.05);display:block}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.play{position:absolute;inset:0;display:flex;align-items:center;justify-content:center}
.play span{width:44px;height:44px;border-radius:999px;background:rgba(255,255,255,.92);
  display:flex;align-items:center;justify-content:center;
  transition:transform var(--dur) var(--ease)}
.thumb:active .play span{transform:scale(.94)}
.dur{position:absolute;top:9px;left:9px;font-size:10px;padding:3px 6px;border-radius:6px;
  background:rgba(255,255,255,.9);color:var(--ink)}
.flag{position:absolute;bottom:9px;left:9px;right:9px;display:flex;gap:5px;
  align-items:flex-start;padding:6px 7px;background:rgba(28,25,23,.84);border-radius:8px}
.flag span{font-size:10px;color:#fbbf24;font-weight:700;line-height:1.3}
.title{font-size:12.5px;font-weight:700;line-height:1.35}
.save{height:44px;display:flex;align-items:center;justify-content:center;
  background:var(--surface);border:1px solid var(--line);border-radius:999px;
  font-size:12.5px;font-weight:800;color:var(--accent-ink)}
.plan summary{font-size:11.5px;font-weight:700;color:var(--ink-2);cursor:pointer;
  min-height:44px;display:flex;align-items:center}
.plan p{margin:0 0 8px;font-size:11.5px;line-height:1.45;color:var(--ink-2)}
.plan .tags{color:var(--accent-ink);font-weight:700}
.plan .copy{height:36px;width:100%;font-size:12px;background:var(--surface);
  border:1px solid var(--line);color:var(--accent-ink);box-shadow:none}
.acts{display:flex;gap:8px}
.acts .save{flex-grow:1}
.restyle{width:44px;height:44px;flex-shrink:0;display:flex;align-items:center;
  justify-content:center;background:var(--surface);border:1px solid var(--line);
  border-radius:999px;color:var(--accent-ink)}
.restyle:active{transform:scale(.96)}
.why{font-size:11.5px;color:var(--warn-ink);background:var(--warn-bg);
  padding:7px 9px;border-radius:8px;line-height:1.4}
.note{padding:14px 16px;border-radius:var(--r-card);font-size:13px;line-height:1.45}
.note.bad{background:var(--bad-bg);color:var(--bad-ink)}
.note.warn{background:var(--warn-bg);color:var(--warn-ink)}
.src{font-size:12px;color:var(--ink-3);margin-bottom:8px;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
.empty{text-align:center;padding:44px 20px;color:var(--ink-3);font-size:14px}
summary{display:flex;align-items:center;gap:6px;list-style:none;cursor:pointer}
summary::-webkit-details-marker{display:none}
.chev{transition:transform .15s ease;flex-shrink:0}
details[open]>summary .chev{transform:rotate(180deg)}
.rangerow{display:flex;align-items:center;gap:10px;margin-top:8px}
.rangerow .n{font-size:12.5px;color:var(--ink-3);width:44px;flex-shrink:0}
@media (prefers-reduced-motion:reduce){.spin{animation:none}*{transition:none!important}}
</style>

<div class=wrap>
<header>
  <div class=brand>
    <svg width=20 height=20 viewBox="0 0 24 24" fill=none stroke="#f97316" stroke-width=2.2 stroke-linecap=round><path d="M4 4v16l7-5 7 5V4z"/></svg>
    ClipAble
  </div>
  <div style="display:flex;align-items:center;gap:10px">
    <span style="font-size:12.5px;color:var(--ink-3)">{{ACCOUNT}}</span>
    <a href="/logout" style="font-size:12.5px;color:var(--ink-3)">Log out</a>
    <div class=tg title="Telegram notifications on">
      <svg width=16 height=16 viewBox="0 0 24 24" fill=none stroke="#c2540a" stroke-width=2.2 stroke-linecap=round stroke-linejoin=round><path d="M21 3L3 10.5l7 3 3 7z"/></svg>
    </div>
  </div>
</header>

<form method=post action=/jobs>
  <h1>What are we clipping?</h1>
  <span class=lbl>From</span>
  <div class=seg>
    <input type=radio name=source id=src-yt value=youtube checked>
    <label for=src-yt>YouTube</label>
    <input type=radio name=source id=src-tt value=tiktok>
    <label for=src-tt>TikTok</label>
  </div>
  <input type=url name=url id=clip-url placeholder="Paste a YouTube link" required>
  <div class=opts>
    <select name=engine aria-label="Clip engine">
      <option value=clipinn>Find the best moments</option>
      <option value=raw>Just cut a time range</option>
      <option value=full>Full video</option>
    </select>
    <label><input type=checkbox name=notify_details value=1> Send captions to Telegram</label>
  </div>
  <div id=styles>
    <span class=lbl>Format</span>
    <div class=seg>
      <input type=radio name=format id=fmt-v value=vertical checked>
      <label for=fmt-v>Vertical 9:16</label>
      <input type=radio name=format id=fmt-o value=original>
      <label for=fmt-o>Original size</label>
    </div>
    <div id=layouts>
      <span class=lbl style="margin-top:12px">Layout</span>
      <div class=styleset>{{STYLES}}</div>
    </div>
  </div>
  <details id=adv>
    <summary>More options<svg class=chev width=14 height=14 viewBox="0 0 24 24" fill=none stroke="currentColor" stroke-width=2.4 stroke-linecap=round stroke-linejoin=round><path d="M6 9l6 6 6-6"/></svg></summary>
    <div class=advbody>
      <div class=row>
        <label>Subtitles<select name=subtitles_pos>{{SUBS}}</select></label>
        <label>Captions<select name=captions_pos>{{CAPS}}</select></label>
      </div>
      {{LOOKS}}
      <div id=ai-opts>
        <div class=row>
          <label>Max clips<input type=number name=max_clips min=1 max=20 value=10 class=mono></label>
          <label>Quality bar<input type=number name=min_score min=0 max=10 step=0.5 value=6.5 class=mono></label>
        </div>
        <div class=row>
          <label>Shortest<input type=number name=clip_min_s min=5 max=300 value=30 class=mono></label>
          <label>Longest<input type=number name=clip_max_s min=10 max=600 value=180 class=mono></label>
        </div>
        <p class=hint style="margin:0">Length in seconds. A 60s ceiling keeps every clip inside the Shorts limit.</p>
      </div>
      <div id=range-block hidden>
        <label>Number of clips<input type=number id=range-count min=1 max=10 value=1 class=mono style="width:70px"></label>
        <div id=range-rows></div>
        <p class=hint style="margin:8px 0 0">Seconds into the video. Add more clips to cut several ranges from one link in one go.</p>
      </div>
    </div>
  </details>
  <button>Make my clips</button>
  <p class=hint style="margin:0">Usually 15&ndash;20 minutes. We&rsquo;ll message you when it&rsquo;s ready.</p>
</form>

<div id=rows>{{ROWS}}</div>
</div>

<script>
// Time range only matters to the raw engine — hide it otherwise rather than asking
// for numbers the chosen engine ignores.
const sel = document.querySelector('select[name=engine]');
const rangeBlock = document.getElementById('range-block'), aiOpts = document.getElementById('ai-opts');
const adv = document.getElementById('adv'), rangeCount = document.getElementById('range-count');
const rangeRows = document.getElementById('range-rows');
const layouts = document.getElementById('layouts');

// Every row uses the SAME field names (start_s/end_s) repeated — the server reads
// them in order and pairs them up, so no indexed naming is needed on either side.
function renderRanges(){
  const n = Math.max(1, Math.min(10, parseInt(rangeCount.value, 10) || 1));
  const prev = [...rangeRows.querySelectorAll('.rangerow')].map(row => {
    const [a, b] = row.querySelectorAll('input');
    return [a.value, b.value];
  });
  rangeRows.innerHTML = '';
  for (let i = 0; i < n; i++) {
    const [from, to] = prev[i] || [i === 0 ? '0' : '', i === 0 ? '30' : ''];
    const row = document.createElement('div');
    row.className = 'rangerow';
    row.innerHTML =
      `<span class=n>Clip ${i + 1}</span>` +
      `<label>from <input type=text name=start_s value="${from}" size=4 inputmode=numeric class=mono style="width:70px;height:40px"></label>` +
      `<label>to <input type=text name=end_s value="${to}" size=4 inputmode=numeric class=mono style="width:70px;height:40px"></label>`;
    rangeRows.appendChild(row);
  }
}
rangeCount.addEventListener('input', renderRanges);
renderRanges();

const clipUrl = document.getElementById('clip-url');
const minIn = document.querySelector('input[name=clip_min_s]');
const maxIn = document.querySelector('input[name=clip_max_s]');
function sourceSync(){
  const tt = document.getElementById('src-tt').checked;
  clipUrl.placeholder = tt ? 'Paste a TikTok link' : 'Paste a YouTube link';
  // TikToks are often under 30s. Only rewrite the YouTube defaults so a
  // person who already typed a length keeps it.
  if (tt && minIn && minIn.value === '30' && maxIn && maxIn.value === '180') {
    minIn.value = '8'; maxIn.value = '90';
  }
  if (!tt && minIn && minIn.value === '8' && maxIn && maxIn.value === '90') {
    minIn.value = '30'; maxIn.value = '180';
  }
}
document.querySelectorAll('input[name=source]').forEach(r => r.addEventListener('change', sourceSync));
sourceSync();

function sync(){
  const isRange = sel.value === 'raw';
  const isFull = sel.value === 'full';
  rangeBlock.hidden = !isRange;
  aiOpts.hidden = isRange || isFull; // AI selection knobs do not apply to manual/full edits
  if (isRange) adv.open = true;    // the fields that matter for this mode live here
}

// Format picks whether there IS a 9:16 layout to choose.
const fmt = document.querySelectorAll('input[name=format]');
function fmtSync(){
  layouts.hidden = document.getElementById('fmt-o').checked;
  autoLabel();
}
fmt.forEach(r => r.addEventListener('change', fmtSync));

// Auto placement depends on the layout: in split the video sits in the TOP half,
// so a top caption would cover it. Show what Auto will actually do.
const SMART = {{SMART}};
function currentStyle(){
  if (document.getElementById('fmt-o').checked) return 'original';
  const r = document.querySelector('input[name=style]:checked');
  return r ? r.value : 'blur';
}
function autoLabel(){
  const z = SMART[currentStyle()] || SMART.blur;
  for (const [name, key] of [['subtitles_pos','subtitles'], ['captions_pos','captions']]) {
    const opt = document.querySelector(`select[name=${name}] option[value=""]`);
    if (opt) opt.textContent = 'Auto — ' + z[key];
  }
}
document.querySelectorAll('input[name=style]').forEach(r =>
  r.addEventListener('change', autoLabel));
fmtSync();
sel.addEventListener('change', sync); sync();

// Refresh only the results. A full page reload wiped whatever was typed and threw
// away scroll position — unusable on a phone, which is how this gets used.
async function tick(){
  if (document.hidden) return;
  try {
    const r = await fetch('/rows', {cache:'no-store'});
    if (r.ok) document.getElementById('rows').innerHTML = await r.text();
  } catch (e) { /* a dropped poll is not worth interrupting the page for */ }
}
// Captions and subtitles in one zone would overlap illegibly. The engine refuses
// it; the form should never let you pick it in the first place.
const subs = document.querySelector('select[name=subtitles_pos]');
const caps = document.querySelector('select[name=captions_pos]');
function exclusive(a, b){
  for (const o of b.options)
    o.disabled = (o.value !== 'off' && o.value === a.value);
  if (b.selectedOptions[0] && b.selectedOptions[0].disabled) b.value = 'off';
}
function zones(){ exclusive(subs, caps); exclusive(caps, subs); }
subs.addEventListener('change', zones); caps.addEventListener('change', zones); zones();

// Copy is the real last step before posting. Delegated, because the rows are
// replaced wholesale every poll and a bound listener would not survive that.
document.addEventListener('click', async (e) => {
  const b = e.target.closest('.copy');
  if (!b) return;
  try {
    await navigator.clipboard.writeText(b.dataset.text);
    const was = b.textContent; b.textContent = 'Copied';
    setTimeout(() => { b.textContent = was; }, 1200);
  } catch (err) { b.textContent = 'Press and hold to copy'; }
});

setInterval(tick, 3000);
</script>"""

WARN_SVG = ('<svg width=11 height=11 viewBox="0 0 24 24" fill=none stroke="#fbbf24" '
            'stroke-width=2.5 stroke-linecap=round style="flex-shrink:0;margin-top:1px">'
            '<path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3'
            'L13.7 3.9a2 2 0 00-3.4 0z"/></svg>')

PLAY_SVG = ('<div class=play><span><svg width=17 height=17 viewBox="0 0 24 24" '
            'fill="#1c1917"><path d="M8 5v14l11-7z"/></svg></span></div>')

# Stage names are engine vocabulary. A person waiting wants to know what is happening
# to THEIR video, so each stage gets a sentence instead.
STAGE_TEXT = {
    "queued": "Waiting its turn",
    "downloading": "Fetching your video",
    "clipping": "Cutting your clip",
    "running": "Working on it",
}

def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

# Each style changes the SHAPE of the frame, so the picker draws that shape. A word
# like "blur" does not tell you the video ends up in a band with the picture doubled
# above and below it; a 9:16 diagram does, at a glance, on a phone.
# Subtitles default to the bottom because a clipping tool that produces silent,
# caption-less video is not doing the job; captions default off so the two layers
# never start out fighting for a zone.
ZONE_OPTS = (("", "Auto"), ("off", "Off"), ("top", "Top"),
             ("middle", "Middle"), ("bottom", "Bottom"))


def zone_select(selected):
    return "".join(f'<option value="{v}"{" selected" if v == selected else ""}>{n}</option>'
                   for v, n in ZONE_OPTS)


CSS_FONTS = {"Arial": "Arial, Arimo, sans-serif", "Impact": "Impact, 'Arial Narrow', sans-serif",
             "Verdana": "Verdana, sans-serif", "Georgia": "Georgia, serif"}


def _look_css(layer):
    """An approximate CSS rendering of a look's subtitle layer, for its picker tile."""
    boxed = bool(layer["bg"])
    stroke = (f"{max(1, round(layer['outline'] / 4))}px #000"
              if layer["outline"] and not boxed else "0 transparent")
    if boxed:
        r, g, b = (int(layer["bg"][i:i + 2], 16) for i in (1, 3, 5))
        background = f"rgba({r},{g},{b},{layer['bg_opacity']})"
    else:
        background = "transparent"
    family = CSS_FONTS.get(layer["font"] or "Arial", "sans-serif")
    weight = 700 if layer["bold"] else 400
    case = "uppercase" if layer["upper"] else "none"
    return (f"font-family:{family};font-weight:{weight};color:{layer['color']};"
            f"-webkit-text-stroke:{stroke};background:{background};text-transform:{case}")


def _look_tile(key, label, preset, checked):
    sub = preset["subtitles"]
    text = (f'A<span style="color:{sub["highlight"]}">a</span>'
            if sub["timing"] == "karaoke" else "Aa")
    mark = " checked" if checked else ""
    return (f'<input type=radio name=look id="lk-{key}" value="{key}"{mark}>'
            f'<label for="lk-{key}"><span class=swatch><span style="{_look_css(sub)}">{text}'
            f'</span></span><span class=nm>{esc(label)}</span></label>')


def _json_script(cls, data):
    # "<" escaped so a value can never close the script element early
    payload = json.dumps(data).replace("<", "\\u003c")
    return f"<script type=application/json class={cls}>{payload}</script>"


def look_controls(initial=None):
    """Text look picker plus a Customize panel, shared by new jobs and restyle.

    Everything travels as ONE text_style field built at submit, so the server checks a
    single object against the engine's own schema instead of a dozen loose inputs.
    """
    initial = initial or {"preset": "classic"}
    looks = available_looks()
    keys = {k for k, _, _ in looks}
    chosen = initial.get("preset") if initial.get("preset") in keys else "classic"
    fonts = "".join(f'<option value="{esc(f)}">{esc(f)}</option>' for f in available_fonts())

    def layer(key, legend, cell="<span></span>", after=""):
        return (
            f'<fieldset class=layer data-layer={key}><legend>{legend}</legend>'
            f'<div class=row><label>Font<select data-k=font>{fonts}</select></label>'
            '<label>Size<select data-k=scale><option value=s>Small</option>'
            '<option value=m>Medium</option><option value=l>Large</option></select></label></div>'
            '<div class=row><label>Text colour<input type=color data-k=color></label>'
            '<label>Box colour<input type=color data-k=bg></label></div>'
            '<div class=row><label>Box opacity'
            '<input type=range data-k=bg_opacity min=0 max=100 step=5></label>'
            f'{cell}</div>{after}'
            '<div class=checks>'
            '<label><input type=checkbox data-k=box> Box</label>'
            '<label><input type=checkbox data-k=outline> Outline</label>'
            '<label><input type=checkbox data-k=shadow> Shadow</label>'
            '<label><input type=checkbox data-k=upper> UPPERCASE</label>'
            '</div></fieldset>')

    timing = ('<label>Timing<select data-k=timing><option value=word>Word by word</option>'
              '<option value=phrase>Phrase</option><option value=karaoke>Karaoke</option>'
              '</select></label>')
    highlight = ('<div class=row><label>Karaoke highlight'
                 '<input type=color data-k=highlight></label><span></span></div>')
    tiles = "".join(_look_tile(k, label, p, k == chosen) for k, label, p in looks)
    presets = {k: {"caption": p["caption"], "subtitles": p["subtitles"]} for k, _, p in looks}
    return (
        '<div class=looks data-looks>'
        '<span class=lbl>Text look</span>'
        f'<div class=lookset>{tiles}</div>'
        '<details class=custom><summary>Customize'
        '<svg class=chev width=14 height=14 viewBox="0 0 24 24" fill=none stroke="currentColor" '
        'stroke-width=2.4 stroke-linecap=round stroke-linejoin=round>'
        '<path d="M6 9l6 6 6-6"/></svg></summary>'
        + layer("caption", "Caption")
        + layer("subtitles", "Subtitles", timing, highlight)
        + '</details>'
        '<p class="note warn contrast" hidden></p>'
        '<input type=hidden name=text_style>'
        + _json_script("look-presets", presets)
        + _json_script("look-initial", {**initial, "preset": chosen})
        + f"<script>{LOOK_JS}</script></div>")


def _text_style(raw, back="/"):
    """(json, None) for a valid look, (None, None) when none was sent, or (None, page)."""
    if not raw:
        return None, None
    try:
        return json.dumps(clean_text_style(json.loads(raw))), None
    except (ValueError, TypeError) as e:
        return None, HTMLResponse(
            f'<p style="font:16px system-ui;padding:24px">That text look couldn&rsquo;t be '
            f'used: {esc(str(e))}.<br><br><a href="{back}">Go back</a></p>', status_code=400)


def _initial_look(j):
    """The look a clip was rendered with, so restyle starts there instead of at Classic.
    Jobs made before looks existed get Classic with their old font and timing."""
    if j["text_style"]:
        try:
            return json.loads(j["text_style"])
        except ValueError:
            pass
    legacy = {"font": j["font"]} if j["font"] else {}
    return {"preset": "classic", "caption": dict(legacy),
            "subtitles": {**legacy, "timing": j["sub_style"] or "word"}}


LOOK_JS = r"""(() => {
  const root = document.currentScript.closest('[data-looks]');
  const PRESETS = JSON.parse(root.querySelector('.look-presets').textContent);
  const initial = JSON.parse(root.querySelector('.look-initial').textContent);
  const form = root.closest('form');
  const hidden = root.querySelector('input[name=text_style]');
  const warn = root.querySelector('.contrast');
  const L = {};
  root.querySelectorAll('.layer').forEach(fs => { L[fs.dataset.layer] = fs; });
  const f = (layer, k) => L[layer].querySelector(`[data-k="${k}"]`);
  let preset = PRESETS[initial.preset] ? initial.preset : 'classic';

  function lum(hex) {
    const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
      .map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function contrast(a, b) {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  }

  function fill(spec) {
    const p = PRESETS[spec.preset] || PRESETS.classic;
    for (const name of Object.keys(L)) {
      const v = {...p[name], ...(spec[name] || {})};
      const font = f(name, 'font');
      font.value = v.font || 'Arial';
      if (font.selectedIndex < 0) font.selectedIndex = 0;
      f(name, 'scale').value = v.scale || 'm';
      f(name, 'color').value = v.color.toLowerCase();
      f(name, 'bg').value = (v.bg || '#000000').toLowerCase();
      f(name, 'bg_opacity').value = Math.round((v.bg_opacity ?? 1) * 100);
      f(name, 'box').checked = !!v.bg;
      // remember the look's own widths, so switching them back on restores them
      f(name, 'outline').dataset.w = v.outline || p[name].outline || 6;
      f(name, 'outline').checked = v.outline > 0;
      f(name, 'shadow').dataset.w = v.shadow || p[name].shadow || 2;
      f(name, 'shadow').checked = v.shadow > 0;
      f(name, 'upper').checked = !!v.upper;
      if (name === 'subtitles') {
        f(name, 'timing').value = v.timing || 'word';
        f(name, 'highlight').value = (v.highlight || '#3DDC84').toLowerCase();
      }
    }
    sync();
  }

  function collect() {
    const spec = {preset};
    for (const name of Object.keys(L)) {
      const box = f(name, 'box').checked;
      const out = {
        font: f(name, 'font').value,
        scale: f(name, 'scale').value,
        color: f(name, 'color').value.toUpperCase(),
        bg: box ? f(name, 'bg').value.toUpperCase() : null,
        bg_opacity: +f(name, 'bg_opacity').value / 100,
        outline: f(name, 'outline').checked ? +f(name, 'outline').dataset.w : 0,
        shadow: f(name, 'shadow').checked ? +f(name, 'shadow').dataset.w : 0,
        upper: f(name, 'upper').checked,
      };
      if (name === 'subtitles') {
        out.timing = f(name, 'timing').value;
        out.highlight = f(name, 'highlight').value.toUpperCase();
      }
      spec[name] = out;
    }
    return spec;
  }

  function dim(el, off) { el.disabled = off; el.closest('label').classList.toggle('off', off); }

  function sync() {
    const problems = [];
    for (const name of Object.keys(L)) {
      const who = name === 'caption' ? 'Caption' : 'Subtitles';
      const box = f(name, 'box').checked;
      dim(f(name, 'bg'), !box);
      dim(f(name, 'bg_opacity'), !box);
      dim(f(name, 'outline'), box);          // a box replaces the outline
      if (name === 'subtitles') dim(f(name, 'highlight'), f(name, 'timing').value !== 'karaoke');
      if (box) {
        if (+f(name, 'bg_opacity').value >= 50 &&
            contrast(f(name, 'color').value, f(name, 'bg').value) < 3)
          problems.push(`${who}: the text and its box are too close in colour to read.`);
      } else if (!f(name, 'outline').checked) {
        problems.push(`${who}: no outline or box, so it will be hard to read on bright video.`);
      }
    }
    warn.textContent = problems.join(' ');
    warn.hidden = !problems.length;
  }

  root.querySelectorAll('input[name=look]').forEach(r => r.addEventListener('change', () => {
    preset = r.value;
    fill({preset});
  }));
  root.querySelectorAll('.layer [data-k]').forEach(el => {
    el.addEventListener('input', sync);
    el.addEventListener('change', sync);
  });
  form.addEventListener('submit', () => { hidden.value = JSON.stringify(collect()); });
  fill(initial);
})();"""


STYLE_ICONS = {
    "blur": ('<rect x="1" y="1" width="34" height="52" rx="4" fill="#efe9e2"/>'
             '<rect x="1" y="17" width="34" height="20" fill="#c9c2b8"/>'),
    "center": ('<rect x="1" y="1" width="34" height="52" rx="4" fill="#c9c2b8"/>'),
    "split": ('<rect x="1" y="1" width="34" height="52" rx="4" fill="#efe9e2"/>'
              '<rect x="1" y="1" width="34" height="26" rx="4" fill="#c9c2b8"/>'),
    "face": ('<rect x="1" y="1" width="34" height="52" rx="4" fill="#c9c2b8"/>'
             '<circle cx="18" cy="21" r="8" fill="none" stroke="#f97316" stroke-width="2.5"/>'),
}


def style_picker(selected="blur"):
    out = []
    for name, label, desc in available_styles():
        if name == "original":
            continue        # offered as a format, not as a 9:16 layout
        icon = STYLE_ICONS.get(name, STYLE_ICONS["center"])
        checked = " checked" if name == selected else ""
        out.append(
            f'<input type=radio name=style id="st-{name}" value="{name}"{checked}>'
            f'<label for="st-{name}" title="{esc(desc)}">'
            f'<svg width=24 height=37 viewBox="0 0 36 54">{icon}</svg>'
            f'<span class=nm>{esc(label)}</span></label>')
    return "".join(out)



def clip_card(job_id, i, c):
    dur = c.get("duration_s")
    flag = ""
    why = ""
    if c.get("title_supported") is False:
        flag = f'<div class=flag>{WARN_SVG}<span>Check the title</span></div>'
        why = f'<div class=why>{esc(c.get("title_problem"))}</div>'
    elif c.get("title_supported") is None and "title_supported" in c:
        flag = f'<div class=flag>{WARN_SVG}<span>Title unchecked</span></div>'
    # the engine already writes a caption and hashtags for every clip; they were
    # sitting in the database unread while the last step before posting stayed manual
    caption, tags = c.get("caption") or "", c.get("hashtags") or []
    plan = ""
    if caption or tags:
        tagline = " ".join("#" + t.lstrip("#") for t in tags)
        payload = esc("\n\n".join(x for x in (caption, tagline) if x).strip())
        plan = (f'<details class=plan><summary>Caption</summary>'
                f'<p>{esc(caption)}</p>'
                f'{f"<p class=tags>{esc(tagline)}</p>" if tagline else ""}'
                f'<button type=button class=copy data-text="{payload}">Copy</button>'
                f'</details>')
    badge = f'<span class="dur mono">{dur:.0f}s</span>' if dur else ""
    title = f'<div class=title>{esc(c.get("title"))}</div>' if c.get("title") else ""
    return (
        f'<div class=clip>'
        f'<a class=thumb href="/download/{job_id}/{i}?inline=1">'
        f'<img src="/thumb/{job_id}/{i}" alt="" loading=lazy>{PLAY_SVG}'
        f'{badge}{flag}</a>'
        f'{title}{why}{plan}'
        f'<div class=acts>'
        f'<a class=save href="/download/{job_id}/{i}">Save</a>'
        f'<a class=restyle href="/restyle/{job_id}/{i}" title="Re-render in another layout">'
        f'<svg width=15 height=15 viewBox="0 0 24 24" fill=none stroke=currentColor '
        f'stroke-width=2.2 stroke-linecap=round stroke-linejoin=round>'
        f'<path d="M3 12a9 9 0 0114.6-7M21 12a9 9 0 01-14.6 7"/>'
        f'<path d="M17 2v5h-5M7 22v-5h5"/></svg></a>'
        f'</div>'
        f'</div>')


# A yt-dlp stack trace tells a person nothing they can act on. Map the failures we
# actually see onto what they could do instead; anything unrecognised still shows the
# real text, because a vague "something went wrong" is worse than an ugly truth.
ERROR_HINTS = (
    ("failed to resolve", "The connection to the video site failed. Please retry shortly."),
    ("getaddrinfo failed", "The connection to the video site failed. Please retry shortly."),
    ("timed out", "The video download timed out. Please retry shortly."),
    ("403", "The video site blocked this download. Please retry shortly."),
    ("blocked the cdn", "The video site blocked this download. Please retry shortly."),
    ("tiktok", "TikTok blocked this download. Retry it; YouTube still works."),
    ("unexpected response from webpage",
     "That site blocked the download. YouTube links are the reliable path."),
    ("sign in to confirm", "The video site requires a fresh signed-in session to download this video."),
    ("video unavailable", "That video isn't available to download."),
    ("is not a valid url", "That doesn't look like a video link."),
    ("captions and subtitles cannot both",
     "Captions and subtitles were both set to the same place."),
    ("no clips cleared the quality bar",
     "Nothing in this video scored high enough to clip. Try a longer or more talkative video."),
    ("no candidate windows",
     "This video is too short for the clip lengths you asked for."),
    ("nothing to render",
     "The moments it found did not hold up on screen. Try a more talkative video."),
)


def url_ok_for_source(url, source):
    """The From button is the gate. Autodetect would let a TikTok URL ride
    the YouTube downloader and break the MixFix cookie contract."""
    u = (url or "").strip().lower()
    if source == "tiktok":
        return "tiktok.com" in u
    return "youtube.com" in u or "youtu.be" in u


def friendly_error(err):
    low = (err or "").lower()
    for needle, hint in ERROR_HINTS:
        if needle in low:
            return f"Couldn&rsquo;t finish this one.<br>{esc(hint)}"
    return f"Couldn&rsquo;t finish this one.<br>{esc((err or '')[:200])}"


def job_block(j, ahead=None):
    clips = json.loads(j["clips_json"]) if j["clips_json"] else []
    # a restyle job is about a clip, not a URL - say which look it is trying
    label = (f'Restyled &middot; {esc((j["style"] or "").title())}'
             if j["engine"] == "restyle" else esc(j["url"]))
    out = [f'<div class=job><div class=src>{label}</div>']

    if j["status"] in ("queued", "running"):
        started = j["started_at"] or j["created_at"]
        mins = int((time.time() - started) // 60)
        elapsed = f"{mins} min so far" if mins else "just started"
        stage_text = ("Re-rendering your clip" if j["engine"] == "restyle"
                      else STAGE_TEXT.get(j["stage"], "Working on it"))
        n = (ahead or {}).get(j["id"], 0)
        if j["status"] == "queued" and n:
            # "Waiting its turn" for forty minutes reads as broken. A number does not.
            stage_text = (f'{n} clip{"s" if n > 1 else ""} ahead of yours')
        if j["status"] == "queued" and "retry_at" in j.keys() and j["retry_at"]:
            stage_text = "Download interrupted — retrying shortly"
        out.append(
            f'<div class=working><div class=spin></div><div>'
            f'<b>{stage_text}</b>'
            f'<span>{elapsed} &middot; we&rsquo;ll ping you</span></div></div>')
    elif j["status"] == "failed":
        out.append(f'<div class="note bad">{friendly_error(j["error"])}</div>')
    elif j["status"] == "paused":
        if j["error"]:
            out.append(f'<div class="note bad">Scoring paused: {esc(j["error"])}</div>')
        else:
            out.append('<div class="note warn">Picking the best moments. We&rsquo;ll ping you.</div>')
    elif j["status"] == "done" and j["error"]:
        out.append(f'<div class="note warn">{esc(j["error"][:240])}</div>')

    if clips:
        out.append('<div class=grid>')
        out += [clip_card(j["id"], i, c) for i, c in enumerate(clips)]
        out.append('</div>')
    elif j["status"] == "done":
        out.append('<div class="note warn">Finished, but no clips passed the bar.</div>')

    out.append('</div>')
    return "".join(out)


def owned_job(job_id, user):
    """The job, but only if this account submitted it.

    A missing job and someone else's job return the same None on purpose: telling
    the difference would confirm that a job id exists and who is busy.
    """
    j = get_job(job_id)
    if not j or (j["owner"] or "") != user:
        return None
    return j


def render_rows(user):
    c = db()
    jobs = c.execute("SELECT * FROM jobs WHERE owner=? ORDER BY id DESC LIMIT 12",
                     (user,)).fetchall()
    if not jobs:
        return '<div class=empty>No clips yet. Paste a link above.</div>'
    # One worker runs one job at a time, so a queued job's real question is "how many
    # are in front of me". Answered once per render, not once per card.
    # The wait is caused by EVERY queued job, not just this account's, so the count
    # deliberately looks past the owner filter. It reveals a number, never content.
    waiting = [r["id"] for r in
               c.execute("SELECT id FROM jobs WHERE status='queued' "
                         "AND (retry_at IS NULL OR retry_at<=?) ORDER BY id", (time.time(),))]
    busy = c.execute("SELECT COUNT(*) n FROM jobs WHERE status='running'").fetchone()["n"]
    ahead = {jid: waiting.index(jid) + busy for jid in waiting}
    return "".join(job_block(j, ahead) for j in jobs)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    # ponytail: str.replace, not %-formatting - the CSS is full of literal
    # percent signs (width:100%) and every one would need escaping.
    limit = get_daily_limit(request.state.user)
    account = esc(request.state.user)
    if limit is not None:
        account += f' &middot; {clips_today(request.state.user)}/{limit} today'
    return (PAGE.replace("{{ROWS}}", render_rows(request.state.user))
                .replace("{{STYLES}}", style_picker())
                .replace("{{SUBS}}", zone_select(""))
                .replace("{{CAPS}}", zone_select(""))
                .replace("{{LOOKS}}", look_controls())
                .replace("{{ACCOUNT}}", account)
                .replace("{{SMART}}", json.dumps(SMART_ZONES)))


@app.get("/rows", response_class=HTMLResponse)
def rows(request: Request):
    return render_rows(request.state.user)


@app.post("/jobs")
async def submit(request: Request):
    # ponytail: parse the urlencoded body directly. Both Form(...) and request.form()
    # hard-require python-multipart, a dependency earned only when file uploads exist.
    pairs = parse_qsl((await request.body()).decode())
    f = dict(pairs)   # last-value-wins view, fine for every field except the ranges
    url = (f.get("url") or "").strip()
    if not url:
        return JSONResponse({"error": "url required"}, status_code=400)
    source = (f.get("source") or "youtube").strip().lower()
    if source not in ("youtube", "tiktok"):
        source = "youtube"
    if not url_ok_for_source(url, source):
        want = "a TikTok link" if source == "tiktok" else "a YouTube link"
        return HTMLResponse(
            f'<p style="font:16px system-ui;padding:24px">That isn&rsquo;t {want}. '
            f'Switch <b>From</b> to match the site, then paste again.'
            f'<br><br><a href="/">Go back</a></p>',
            status_code=400)
    # Two text layers in one zone would overlap illegibly. The engine already
    # refuses, but it refused AFTER downloading the video - kong lost a whole job to
    # a form that let the combination be chosen. Check before anything is queued.
    caps, subs = (f.get("captions_pos") or ""), (f.get("subtitles_pos") or "")
    if caps and caps == subs and caps not in ("", "off"):
        return HTMLResponse(
            f'<p style="font:16px system-ui;padding:24px">Captions and subtitles are '
            f'both set to <b>{esc(caps)}</b>, and they would sit on top of each other. '
            f'Put one somewhere else.<br><br><a href="/">Go back</a></p>',
            status_code=400)

    def num(key, cast):
        v = (f.get(key) or "").strip()
        try:
            return cast(v) if v else None
        except ValueError:
            return None          # a junk number falls back to the engine default

    # Multiple time ranges arrive as repeated start_s/end_s fields, in DOM order -
    # the form renders one pair per clip under the same two names, so no indexed
    # naming was needed on either side. Zipped back into pairs here.
    starts = [v for k, v in pairs if k == "start_s"]
    ends = [v for k, v in pairs if k == "end_s"]
    ranges = list(zip(starts, ends)) if starts else [("0", "")]
    ranges_json = None
    if len(ranges) > 1:
        try:
            ranges_json = json.dumps([[float(a or 0), float(b) if b else None]
                                      for a, b in ranges])
        except ValueError:
            return JSONResponse({"error": "one of the time ranges isn't a number"},
                                status_code=400)

    text_style, bad_look = _text_style(f.get("text_style"))
    if bad_look:
        return bad_look

    owner = request.state.user
    engine = f.get("engine") or "raw"
    max_clips = num("max_clips", int)

    # Daily quota (kong, may). alltron has no daily_limit row value, so this is a
    # no-op for the account that actually needs to keep working without limit.
    limit = get_daily_limit(owner)
    if limit is not None:
        remaining = limit - clips_today(owner)
        if remaining <= 0:
            return HTMLResponse(
                f'<p style="font:16px system-ui;padding:24px">You&rsquo;ve made your '
                f'{limit} clips for today. More tomorrow.'
                f'<br><br><a href="/">Go back</a></p>', status_code=429)
        if engine == "raw" and len(ranges) > remaining:
            return HTMLResponse(
                f'<p style="font:16px system-ui;padding:24px">That&rsquo;s '
                f'{len(ranges)} clips, but only {remaining} left today. Cut a few, '
                f'or trim the list.<br><br><a href="/">Go back</a></p>',
                status_code=429)
        # clipinn's own selection count is unknown until it runs - cap what it is
        # ALLOWED to produce instead of discarding finished work after the fact.
        max_clips = min(max_clips or 10, remaining)

    start_s, end_s = ranges[0]
    create_job(url, float(start_s or 0), float(end_s) if end_s else None,
               owner=owner,
               engine=engine,
               source=source,
               notify_details=bool(f.get("notify_details")),
               style=("original" if f.get("format") == "original"
                      else (f.get("style") or "blur")),
               captions_pos=f.get("captions_pos"),
               subtitles_pos=f.get("subtitles_pos"),
               text_style=text_style,
               max_clips=max_clips,
               min_score=num("min_score", float),
               clip_min_s=num("clip_min_s", int),
               clip_max_s=num("clip_max_s", int),
               ranges_json=ranges_json)
    return RedirectResponse("/", status_code=303)


@app.get("/jobs/{job_id}")
def status(job_id: int, request: Request):
    j = owned_job(job_id, request.state.user)
    return JSONResponse(dict(j) if j else {"error": "not found"},
                        status_code=200 if j else 404)


def _clip_path(job_id, idx, user):
    j = owned_job(job_id, user)
    clips = json.loads(j["clips_json"]) if j and j["clips_json"] else []
    if idx >= len(clips) or not clips[idx].get("file"):
        return None
    return clips[idx]["file"]


@app.get("/thumb/{job_id}/{idx}")
def thumb(job_id: int, idx: int, request: Request):
    path = _clip_path(job_id, idx, request.state.user)
    if not path or not os.path.exists(path):
        return Response(status_code=404)
    out = MEDIA / "thumbs" / f"{job_id}-{idx}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        poster(path, out)
    except Exception:
        # A missing poster must not take the card down — the clip itself still plays.
        return Response(status_code=404)
    return FileResponse(out, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/download/{job_id}/{idx}")
def download(job_id: int, idx: int, request: Request, inline: int = 0):
    """inline=1 plays in the browser; otherwise it downloads.

    On a phone, an attachment lands in Files and stops there. Playing it inline lets
    you long-press and save straight to Photos, which is what you actually want.
    """
    path = _clip_path(job_id, idx, request.state.user)
    if not path:
        return JSONResponse({"error": "not ready"}, status_code=404)
    if inline:
        return FileResponse(path, media_type="video/mp4")
    return FileResponse(path, filename=f"clipable-{job_id}-{idx+1}.mp4")



RESTYLE_PAGE = """<!doctype html><meta charset=utf-8><title>Restyle &middot; ClipAble</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<link rel=stylesheet href="https://fonts.googleapis.com/css2?family=Manrope:wght@500;600;700;800&display=swap">
<style>{{CSS}}
.back{display:inline-flex;align-items:center;gap:6px;min-height:44px;font-size:14px;
  font-weight:700;color:var(--ink-2)}
.preview{width:120px;border-radius:var(--r-clip);display:block;margin:0 auto 4px}
</style>
<div class=wrap>
<a class=back href="/">&larr; Back</a>
<script>window.SMART = {{SMART}};</script>
<form method=post action="/restyle/{{JOB}}/{{IDX}}">
  <img class=preview src="/thumb/{{JOB}}/{{IDX}}" alt="">
  <h1>Try another look</h1>
  <p class=hint style="margin:0">{{TITLE}}</p>
  <span class=lbl>Format</span>
  <div class=seg>
    <input type=radio name=format id=fmt-v value=vertical{{VCHK}}>
    <label for=fmt-v>Vertical 9:16</label>
    <input type=radio name=format id=fmt-o value=original{{OCHK}}>
    <label for=fmt-o>Original size</label>
  </div>
  <div id=layouts><span class=lbl style="margin-top:12px">Layout</span>
    <div class=styleset>{{STYLES}}</div></div>
  <div class=row>
    <label>Subtitles<select name=subtitles_pos>{{SUBS}}</select></label>
    <label>Captions<select name=captions_pos>{{CAPS}}</select></label>
  </div>
  {{LOOKS}}
  <button>Re-render this clip</button>
  <p class=hint style="margin:0">The video is already downloaded, so this is quick.</p>
</form>
</div>
<script>
const layouts = document.getElementById('layouts');
function currentStyle(){
  if (document.getElementById('fmt-o').checked) return 'original';
  const r = document.querySelector('input[name=style]:checked');
  return r ? r.value : 'blur';
}
function autoLabel(){
  const z = window.SMART[currentStyle()] || window.SMART.blur;
  for (const [name, key] of [['subtitles_pos','subtitles'], ['captions_pos','captions']]) {
    const opt = document.querySelector(`select[name=${name}] option[value=""]`);
    if (opt) opt.textContent = 'Auto — ' + z[key];
  }
}
// Grey out the zone the other layer already occupies, so the pair can never be
// submitted in a state the engine will reject.
function zoneSync(changed){
  const caps = document.querySelector('select[name=captions_pos]');
  const subs = document.querySelector('select[name=subtitles_pos]');
  if (!caps || !subs) return;
  const other = changed === caps ? subs : caps;
  for (const opt of other.options) {
    const clash = opt.value && opt.value !== 'off' && opt.value === changed.value;
    opt.disabled = clash;
    if (clash && other.value === opt.value) other.value = '';   // fall back to Auto
  }
}
document.querySelectorAll('select[name=captions_pos],select[name=subtitles_pos]')
  .forEach(sel => sel.addEventListener('change', () => zoneSync(sel)));

function fmtSync(){ layouts.hidden = document.getElementById('fmt-o').checked; autoLabel(); }
document.querySelectorAll('input[name=format]').forEach(r => r.addEventListener('change', fmtSync));
document.querySelectorAll('input[name=style]').forEach(r => r.addEventListener('change', autoLabel));
fmtSync();
</script>"""


def _css():
    """Reuse the one stylesheet rather than keeping a second copy in sync."""
    return PAGE.split("<style>", 1)[1].split("</style>", 1)[0]


@app.get("/restyle/{job_id}/{idx}", response_class=HTMLResponse)
def restyle_form(job_id: int, idx: int, request: Request):
    j = owned_job(job_id, request.state.user)
    clips = json.loads(j["clips_json"]) if j and j["clips_json"] else []
    if idx >= len(clips):
        return HTMLResponse("no such clip", status_code=404)
    current = j["style"] or "blur"
    return (RESTYLE_PAGE
            .replace("{{CSS}}", _css())
            .replace("{{STYLES}}", style_picker(current if current != "original" else "blur"))
            .replace("{{VCHK}}", "" if current == "original" else " checked")
            .replace("{{OCHK}}", " checked" if current == "original" else "")
            .replace("{{SUBS}}", zone_select(j["subtitles_pos"] or ""))
            .replace("{{CAPS}}", zone_select(j["captions_pos"] or ""))
            .replace("{{LOOKS}}", look_controls(_initial_look(j)))
            .replace("{{TITLE}}", esc(clips[idx].get("title") or ""))
            .replace("{{SMART}}", json.dumps(SMART_ZONES))
            .replace("{{JOB}}", str(job_id)).replace("{{IDX}}", str(idx)))


@app.post("/restyle/{job_id}/{idx}")
async def restyle_submit(job_id: int, idx: int, request: Request):
    f = dict(parse_qsl((await request.body()).decode()))
    j = owned_job(job_id, request.state.user)
    if not j:
        return JSONResponse({"error": "no such job"}, status_code=404)
    text_style, bad_look = _text_style(f.get("text_style"), f"/restyle/{job_id}/{idx}")
    if bad_look:
        return bad_look
    create_job(j["url"], engine="restyle", owner=request.state.user,
               style=("original" if f.get("format") == "original"
                      else (f.get("style") or "blur")),
               parent_job=job_id, parent_clip=idx,
               notify_details=bool(j["notify_details"]),
               captions_pos=f.get("captions_pos"),
               subtitles_pos=f.get("subtitles_pos"),
               text_style=text_style)
    return RedirectResponse("/", status_code=303)


@app.get("/healthz")
def healthz(request: Request):
    c = db()
    q = c.execute("SELECT status,COUNT(*) n FROM jobs WHERE owner=? GROUP BY status",
                  (request.state.user,)).fetchall()
    return {r["status"]: r["n"] for r in q}
