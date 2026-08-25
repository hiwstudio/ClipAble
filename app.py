"""ClipAble slice UI+API. Deliberately one ugly page — the design pass comes after
step 1 proves acquisition works. Run: py -m uvicorn app:app --reload --port 8000"""
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse, JSONResponse
from urllib.parse import parse_qsl

from core import db, create_job, get_job

app = FastAPI(title="ClipAble")

PAGE = """<!doctype html><meta charset=utf-8><title>ClipAble</title>
<style>body{font:15px system-ui;max-width:820px;margin:40px auto;padding:0 16px}
input,button{font:inherit;padding:8px}input[name=url]{width:100%%}
table{width:100%%;border-collapse:collapse;margin-top:24px}td,th{text-align:left;padding:6px;border-bottom:1px solid #ddd}
.failed{color:#b00}.done{color:#070}.err{font-size:12px;color:#b00}</style>
<h2>ClipAble</h2>
<form method=post action=/jobs>
<p><input name=url placeholder="https://www.youtube.com/watch?v=..." required></p>
<p>start <input name=start_s value=0 size=6> end <input name=end_s value=30 size=6> seconds
<button>Clip</button></p></form>
<table><tr><th>#<th>url<th>status<th>stage<th>src<th>out</tr>%s</table>
<script>setTimeout(()=>location.reload(),3000)</script>"""

def row(j):
    out = f'<a href="/download/{j["id"]}">clip.mp4</a>' if j["status"] == "done" else ""
    err = f'<div class=err>{(j["error"] or "")[:200]}</div>' if j["error"] else ""
    mb = f'{j["src_bytes"]/1e6:.1f}MB {j["acq_method"] or ""}' if j["src_bytes"] else ""
    return (f'<tr><td>{j["id"]}<td>{j["url"][:60]}{err}<td class={j["status"]}>{j["status"]}'
            f'<td>{j["stage"]}<td>{mb}<td>{out}</tr>')

@app.get("/", response_class=HTMLResponse)
def index():
    jobs = db().execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 25").fetchall()
    return PAGE % "".join(row(j) for j in jobs)

@app.post("/jobs")
async def submit(request: Request):
    # ponytail: parse the urlencoded body directly. Both Form(...) and request.form()
    # hard-require python-multipart, a dependency earned only when file uploads exist.
    f = dict(parse_qsl((await request.body()).decode()))
    url = (f.get("url") or "").strip()
    if not url:
        return JSONResponse({"error": "url required"}, status_code=400)
    end = f.get("end_s")
    create_job(url, float(f.get("start_s") or 0), float(end) if end else None)
    return RedirectResponse("/", status_code=303)

@app.get("/jobs/{job_id}")
def status(job_id: int):
    j = get_job(job_id)
    return JSONResponse(dict(j) if j else {"error": "not found"}, status_code=200 if j else 404)

@app.get("/download/{job_id}")
def download(job_id: int):
    j = get_job(job_id)
    if not j or not j["out_path"]:
        return JSONResponse({"error": "not ready"}, status_code=404)
    return FileResponse(j["out_path"], filename=f"clipable-{job_id}.mp4")

@app.get("/healthz")
def healthz():
    c = db()
    q = c.execute("SELECT status,COUNT(*) n FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in q}
