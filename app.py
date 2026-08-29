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

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               RedirectResponse, Response)

from core import MEDIA, db, create_job, get_job, poster
from engines import SMART_ZONES, available_fonts, available_styles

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
.upload{display:flex;align-items:center;gap:10px;min-height:44px;padding:0 14px;
  border:1px dashed var(--line);border-radius:10px;cursor:pointer;
  font-size:13px;color:var(--ink-2)}
.upload input{position:absolute;opacity:0;width:0;height:0}
.upload.has{border-style:solid;border-color:var(--accent);color:var(--accent-ink);
  background:var(--accent-bg)}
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
@media (prefers-reduced-motion:reduce){.spin{animation:none}*{transition:none!important}}
</style>

<div class=wrap>
<header>
  <div class=brand>
    <svg width=20 height=20 viewBox="0 0 24 24" fill=none stroke="#f97316" stroke-width=2.2 stroke-linecap=round><path d="M4 4v16l7-5 7 5V4z"/></svg>
    ClipAble
  </div>
  <div class=tg title="Telegram notifications on">
    <svg width=16 height=16 viewBox="0 0 24 24" fill=none stroke="#c2540a" stroke-width=2.2 stroke-linecap=round stroke-linejoin=round><path d="M21 3L3 10.5l7 3 3 7z"/></svg>
  </div>
</header>

<form method=post action=/jobs enctype="multipart/form-data">
  <h1>What are we clipping?</h1>
  <input type=url name=url placeholder="Paste a video link">
  <label class=upload>
    <input type=file name=upload accept="video/*">
    <span>or choose a video from this device</span>
  </label>
  <div class=opts>
    <select name=engine aria-label="What to make">
      <option value=clipinn>Find the best moments</option>
      <option value=raw>Cut a time range</option>
      <option value=reframe>Reframe the whole video</option>
      <option value=cutreframe>Highlight reel</option>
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
    <summary>More options</summary>
    <div class=advbody>
      <div class=row>
        <label>Subtitles<select name=subtitles_pos>{{SUBS}}</select></label>
        <label>Captions<select name=captions_pos>{{CAPS}}</select></label>
      </div>
      <div class=row>
        <label>Subtitle timing<select name=sub_style>
          <option value=word>Word by word</option>
          <option value=phrase>Phrase</option></select></label>
        <label>Font<select name=font>{{FONTS}}</select></label>
      </div>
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
  </details>
  <div class=opts id=range hidden>
    <label>from <input type=text name=start_s value=0 size=4 inputmode=numeric class=mono style="width:80px;height:44px"></label>
    <label>to <input type=text name=end_s value=30 size=4 inputmode=numeric class=mono style="width:80px;height:44px"></label>
    <span class=hint>seconds</span>
  </div>
  <button>Make my clips</button>
  <p class=hint style="margin:0">Usually 15&ndash;20 minutes. We&rsquo;ll message you when it&rsquo;s ready.</p>
</form>

<div id=rows>{{ROWS}}</div>
</div>

<script>
// Time range only matters to the raw engine — hide it otherwise rather than asking
// for numbers the chosen engine ignores.
const sel = document.querySelector('select[name=engine]'), range = document.getElementById('range');
const layouts = document.getElementById('layouts');
function sync(){
  range.hidden = sel.value !== 'raw';   // only a time-range cut needs numbers
}

// Show the chosen filename, and stop requiring a URL once a file is picked.
const up = document.querySelector('input[name=upload]');
const urlBox = document.querySelector('input[name=url]');
up.addEventListener('change', () => {
  const f = up.files[0];
  const label = up.closest('.upload');
  label.classList.toggle('has', !!f);
  label.querySelector('span').textContent =
    f ? f.name : 'or choose a video from this device';
  urlBox.required = !f;
});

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

UPLOAD_DIR = MEDIA / "uploads"
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024      # 2 GB
CHUNK = 1024 * 1024


def save_upload(upload):
    """Stream an uploaded video to disk.

    Streamed in chunks and size-capped: reading a multi-gigabyte upload into memory
    would take the worker down with the web tier, and this box runs both.
    The name is rebuilt from scratch — a filename is attacker-controlled input and
    must never be trusted to stay inside its directory.
    """
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext not in (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"):
        raise HTTPException(400, f"unsupported video file type: {ext or 'none'}")
    dest = UPLOAD_DIR / f"{int(time.time())}-{secrets.token_hex(4)}{ext}"
    written = 0
    with open(dest, "wb") as fh:
        while chunk := upload.file.read(CHUNK):
            written += len(chunk)
            if written > MAX_UPLOAD_BYTES:
                fh.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, "that video is larger than 2 GB")
            fh.write(chunk)
    if not written:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "that file was empty")
    return dest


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


def font_select(selected="Arial"):
    return "".join(f'<option value="{esc(f)}"{" selected" if f == selected else ""}>'
                   f'{esc(f)}</option>' for f in available_fonts())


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


def job_block(j):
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
        out.append(
            f'<div class=working><div class=spin></div><div>'
            f'<b>{stage_text}</b>'
            f'<span>{elapsed} &middot; we&rsquo;ll ping you</span></div></div>')
    elif j["status"] == "failed":
        out.append(f'<div class="note bad">Couldn&rsquo;t finish this one.<br>'
                   f'{esc((j["error"] or "")[:200])}</div>')
    elif j["status"] == "paused":
        out.append('<div class="note warn">Waiting on a scoring decision.</div>')

    if clips:
        out.append('<div class=grid>')
        out += [clip_card(j["id"], i, c) for i, c in enumerate(clips)]
        out.append('</div>')
    elif j["status"] == "done":
        out.append('<div class="note warn">Finished, but no clips passed the bar.</div>')

    out.append('</div>')
    return "".join(out)


def render_rows():
    jobs = db().execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 12").fetchall()
    if not jobs:
        return '<div class=empty>No clips yet. Paste a link above.</div>'
    return "".join(job_block(j) for j in jobs)


@app.get("/", response_class=HTMLResponse)
def index():
    # ponytail: str.replace, not %-formatting - the CSS is full of literal
    # percent signs (width:100%) and every one would need escaping.
    return (PAGE.replace("{{ROWS}}", render_rows())
                .replace("{{STYLES}}", style_picker())
                .replace("{{SUBS}}", zone_select(""))
                .replace("{{CAPS}}", zone_select(""))
                .replace("{{FONTS}}", font_select())
                .replace("{{SMART}}", json.dumps(SMART_ZONES)))


@app.get("/rows", response_class=HTMLResponse)
def rows():
    return render_rows()


@app.post("/jobs")
async def submit(request: Request):
    form = await request.form()

    def num(key, cast):
        v = (form.get(key) or "").strip()
        try:
            return cast(v) if v else None
        except ValueError:
            return None          # a junk number falls back to the engine default

    upload = form.get("upload")
    source_file = None
    if upload is not None and getattr(upload, "filename", ""):
        source_file = str(save_upload(upload))

    url = (form.get("url") or "").strip()
    if not url and not source_file:
        return JSONResponse({"error": "paste a link or choose a file"}, status_code=400)

    end = form.get("end_s")
    create_job(url or f"file://{source_file}",
               float(form.get("start_s") or 0), float(end) if end else None,
               engine=form.get("engine") or "raw",
               notify_details=bool(form.get("notify_details")),
               style=("original" if form.get("format") == "original"
                      else (form.get("style") or "blur")),
               captions_pos=form.get("captions_pos"),
               subtitles_pos=form.get("subtitles_pos"),
               sub_style=form.get("sub_style"),
               font=form.get("font"),
               max_clips=num("max_clips", int),
               min_score=num("min_score", float),
               clip_min_s=num("clip_min_s", int),
               clip_max_s=num("clip_max_s", int),
               source_file=source_file)
    return RedirectResponse("/", status_code=303)


@app.get("/jobs/{job_id}")
def status(job_id: int):
    j = get_job(job_id)
    return JSONResponse(dict(j) if j else {"error": "not found"}, status_code=200 if j else 404)


def _clip_path(job_id, idx):
    j = get_job(job_id)
    clips = json.loads(j["clips_json"]) if j and j["clips_json"] else []
    if idx >= len(clips) or not clips[idx].get("file"):
        return None
    return clips[idx]["file"]


@app.get("/thumb/{job_id}/{idx}")
def thumb(job_id: int, idx: int):
    path = _clip_path(job_id, idx)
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
def download(job_id: int, idx: int, inline: int = 0):
    """inline=1 plays in the browser; otherwise it downloads.

    On a phone, an attachment lands in Files and stops there. Playing it inline lets
    you long-press and save straight to Photos, which is what you actually want.
    """
    path = _clip_path(job_id, idx)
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
  <div class=row>
    <label>Subtitle timing<select name=sub_style>{{SUBSTYLE}}</select></label>
    <label>Font<select name=font>{{FONTS}}</select></label>
  </div>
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
function fmtSync(){ layouts.hidden = document.getElementById('fmt-o').checked; autoLabel(); }
document.querySelectorAll('input[name=format]').forEach(r => r.addEventListener('change', fmtSync));
document.querySelectorAll('input[name=style]').forEach(r => r.addEventListener('change', autoLabel));
fmtSync();
</script>"""


def _css():
    """Reuse the one stylesheet rather than keeping a second copy in sync."""
    return PAGE.split("<style>", 1)[1].split("</style>", 1)[0]


@app.get("/restyle/{job_id}/{idx}", response_class=HTMLResponse)
def restyle_form(job_id: int, idx: int):
    j = get_job(job_id)
    clips = json.loads(j["clips_json"]) if j and j["clips_json"] else []
    if idx >= len(clips):
        return HTMLResponse("no such clip", status_code=404)
    current = j["style"] or "blur"
    sub_style = j["sub_style"] or "word"
    return (RESTYLE_PAGE
            .replace("{{CSS}}", _css())
            .replace("{{STYLES}}", style_picker(current if current != "original" else "blur"))
            .replace("{{VCHK}}", "" if current == "original" else " checked")
            .replace("{{OCHK}}", " checked" if current == "original" else "")
            .replace("{{SUBS}}", zone_select(j["subtitles_pos"] or ""))
            .replace("{{CAPS}}", zone_select(j["captions_pos"] or ""))
            .replace("{{SUBSTYLE}}", "".join(
                f'<option value="{v}"{" selected" if v == sub_style else ""}>{n}</option>'
                for v, n in (("word", "Word by word"), ("phrase", "Phrase"))))
            .replace("{{FONTS}}", font_select(j["font"] or "Arial"))
            .replace("{{TITLE}}", esc(clips[idx].get("title") or ""))
            .replace("{{SMART}}", json.dumps(SMART_ZONES))
            .replace("{{JOB}}", str(job_id)).replace("{{IDX}}", str(idx)))


@app.post("/restyle/{job_id}/{idx}")
async def restyle_submit(job_id: int, idx: int, request: Request):
    f = dict(parse_qsl((await request.body()).decode()))
    j = get_job(job_id)
    if not j:
        return JSONResponse({"error": "no such job"}, status_code=404)
    create_job(j["url"], engine="restyle",
               style=("original" if f.get("format") == "original"
                      else (f.get("style") or "blur")),
               parent_job=job_id, parent_clip=idx,
               notify_details=bool(j["notify_details"]),
               captions_pos=f.get("captions_pos"),
               subtitles_pos=f.get("subtitles_pos"),
               sub_style=f.get("sub_style"), font=f.get("font"))
    return RedirectResponse("/", status_code=303)


@app.get("/healthz")
def healthz():
    c = db()
    q = c.execute("SELECT status,COUNT(*) n FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in q}
