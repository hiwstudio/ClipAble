"""Ping Hermes to score a paused ClipAble job, then requeue it.

ClipAble's worker is the machine. Hermes is the brain. This file is the wire
between them — not a second engine.

  py brain.py nudge <job_id>     # worker calls this on pause
  py brain.py requeue <job_id>   # Hermes calls this after writing the task file
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

import core
from engines import CLIPINN_ROOT

ROOT = Path(__file__).parent
HERMES = os.environ.get("CLIPABLE_HERMES") or shutil.which("hermes") or str(
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "hermes" / "hermes-agent" / "venv" / "Scripts" / "hermes.exe")

TEXT_CAP = 900          # enough for the rubric, small enough to batch
BLOCK_TTL = 600         # a provider-block message older than this must not deadlock a job
CREATE_NO_WINDOW = 0x08000000


def project_dir(job_id):
    return Path(CLIPINN_ROOT) / "projects" / f"clipable-{job_id}"


def task_kind(pdir: Path) -> str | None:
    """Which operator handshake is waiting, or None if the job is ready to resume."""
    pdir = Path(pdir)
    if (pdir / "visual_task.json").exists() and not (pdir / "visual_verdicts.json").exists():
        return "visual"
    if (pdir / "select_task.json").exists() and not (pdir / "moments.json").exists():
        return "select"
    return None


def pack_candidates(pdir: Path) -> Path | None:
    """A short candidate list the brain can actually finish. Full select_task.json
    is the transcript dump; scoring does not need every word twice."""
    src = Path(pdir) / "select_task.json"
    if not src.exists():
        return None
    data = json.loads(src.read_text(encoding="utf-8-sig"))
    lite = []
    for c in data.get("candidates") or []:
        text = (c.get("text") or "")[:TEXT_CAP]
        lite.append({
            "candidate_id": c.get("candidate_id"),
            "start_ms": c.get("start_ms"),
            "end_ms": c.get("end_ms"),
            "duration_s": c.get("duration_s"),
            "text": text,
        })
    out = Path(pdir) / "candidates.lite.json"
    out.write_text(json.dumps({"n": len(lite), "candidates": lite}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    return out


def _pid_running(pid: int) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":
        # os.kill(pid, 0) is not a liveness probe on Windows: it can call
        # TerminateProcess. Query the handle without signalling the scorer.
        import _winapi
        try:
            handle = _winapi.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        except PermissionError:
            return True
        except OSError:
            return False
        try:
            return _winapi.GetExitCodeProcess(handle) == 259  # STILL_ACTIVE
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _lock_path(job_id, kind: str) -> Path:
    d = core.MEDIA / str(job_id)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"brain-{kind}.pid"


def already_running(job_id, kind: str) -> bool:
    lock = _lock_path(job_id, kind)
    if not lock.exists():
        return False
    try:
        pid = int(lock.read_text().strip())
    except ValueError:
        return False
    if _pid_running(pid):
        return True
    lock.unlink(missing_ok=True)
    return False


def provider_blocked(job_id, kind: str) -> str | None:
    """Recognize an exhausted Hermes provider and leave a useful paused-job error.

    A billing 403 is not a scoring decision. Persist it so the account sees why
    the job is waiting, and so the worker does not relaunch Hermes every 30 seconds.

    Only output written in the last BLOCK_TTL seconds counts: the message lives in a
    log that is never rotated, so matching it forever deadlocked every job in the queue
    even after the provider was usable again (2026-09-30, jobs 192-197).
    """
    work = core.MEDIA / str(job_id)
    now = time.time()
    parts = []
    for suffix in ("log", "err"):
        path = work / f"brain-{kind}.{suffix}"
        try:
            if now - path.stat().st_mtime > BLOCK_TTL:
                continue
        except OSError:
            continue
        parts.append(path.read_text(encoding="utf-8", errors="replace")[-12000:])
    low = "\n".join(parts).lower()
    if not any(term in low for term in (
            "out of credits", "spending-limit", "billing or credits exhausted")):
        return None
    message = ("Moment scoring is paused because Hermes reports the configured "
               "xAI/Grok account has no credits. Restore its credits, then retry this job.")
    core.db().execute(
        "UPDATE jobs SET error=? WHERE id=? AND status='paused'", (message, job_id))
    return message


def prompt_for(job, kind: str, pdir: Path) -> str:
    jid = job["id"]
    bar = job["min_score"] if job["min_score"] is not None else 6.5
    cap = job["max_clips"] or 10
    if kind == "visual":
        return (
            f"You are ClipAble's scoring brain for job {jid}. Do not call any LLM API. "
            f"Do not ask anyone. Do not publish. Do not send clip files.\n"
            f"Project: {pdir}\n"
            f"Read visual_task.json. For each clip, look at the listed frame images. "
            f"KEEP ordinary talking, interviews, and arguments — those are the clip. "
            f"REJECT only when the clip was kept for a visual event (goat, fight, stunt, "
            f"reaction) that is not on screen. Never reject the last remaining clip for "
            f"being talking-heads if the user asked for a long window.\n"
            f'Write visual_verdicts.json as {{"clip_01": {{"verdict": "keep"|"reject", '
            f'"subscores": {{hook,self_containment,payoff,emotion,quotability,density,duration_fit '
            f'each 0-10}}, "visual_notes": "1-2 lines"}}, ...}}.\n'
            f"Only write visual_verdicts.json in this project. Do not modify application or configuration files. "
            f"Then exit. The worker detects the result and resumes rendering automatically."
        )
    lite = pdir / "candidates.lite.json"
    return (
        f"You are ClipAble's scoring brain for job {jid}. Do not call any LLM API. "
        f"Do not ask anyone. Do not publish. Do not send clip files.\n"
        f"Project: {pdir}\n"
        f"Read {lite} (n candidates, text already truncated). Score each window as a cold "
        f"viewer. Subscores 0-10: hook, self_containment, payoff, emotion, quotability, "
        f"density, duration_fit. Hard-disqualify: mid-sentence cut, not self-contained, "
        f"filler open. NEVER set needs_visual on ordinary talking, arguing, or interviews. "
        f"needs_visual only for [laughter]/[screaming], 'look at this', physical comedy. "
        f"duration_fit is against THIS job's length band, not against a 30s short.\n"
        f"Quality bar {bar}. Keep up to {cap} clips that clear it — do not bet the whole "
        f"job on one window. Prefer rejecting weak ones, not emptying the job.\n"
        f"ON-SCREEN CAPTION is hook_text. It is burned on the video. Rules (same as "
        f"clipinn write_hooks): under 60 characters; say what is interesting ABOUT the "
        f"clip; NEVER transcribe the first sentence or any opening line; ground it in "
        f"what actually happens; no invented people/numbers/outcomes; no 'you won't "
        f"believe', no 'this is why', no colon-splices, no emoji, no hashtags, no "
        f"quotation marks. Create a gap: name the interesting thing, withhold the "
        f"payoff. If the clip answers a question, ask it.\n"
        f"caption is the POSTING line, not the overlay: one short sentence, under 120 "
        f"characters, same curiosity job. Not a transcript recap. hashtags stay in "
        f"hashtags. suggested_title may only use facts the window actually says.\n"
        f"Write {pdir / 'moments.json'} as a JSON array of kept clips: candidate_id, "
        f"start_ms, end_ms, subscores, hook_text, suggested_title, caption, hashtags, "
        f"rationale, optional needs_visual.\n"
        f"Only write moments.json in this project. Do not modify application or configuration files. "
        f"Then exit. The worker detects the result and resumes rendering automatically. "
        f"Do not wait for download or render."
    )


def nudge(job_id, hermes=None, popen=subprocess.Popen, force=False) -> bool:
    """Start one Hermes run for the current handshake. True if a brain is on it."""
    job = core.get_job(job_id)
    if not job:
        return False
    pdir = project_dir(job_id)
    kind = task_kind(pdir)
    if kind is None:
        return core.requeue_job(job_id)
    if already_running(job_id, kind):
        return True
    if not force and provider_blocked(job_id, kind):
        return False
    if force:
        core.db().execute("UPDATE jobs SET error=NULL WHERE id=? AND status='paused'",
                          (job_id,))
    if kind == "select":
        pack_candidates(pdir)

    work = core.MEDIA / str(job_id)
    work.mkdir(parents=True, exist_ok=True)
    prompt_path = work / f"brain-{kind}.txt"
    prompt_path.write_text(prompt_for(job, kind, pdir), encoding="utf-8")

    exe = hermes or HERMES
    if not exe or not Path(str(exe)).exists() and not shutil.which(str(exe)):
        message = f"Hermes could not be found: {exe}"
        (work / "brain-error.txt").write_text(message, encoding="utf-8")
        core.db().execute("UPDATE jobs SET error=? WHERE id=? AND status='paused'",
                          (message, job_id))
        return False

    log = open(work / f"brain-{kind}.log", "ab")
    err = open(work / f"brain-{kind}.err", "ab")
    # Hermes now validates source labels; integrations use 'tool', not an
    # arbitrary app name. Scoring only needs project-file access, not a shell.
    args = [str(exe), "chat", "--oneshot", "--query-file", str(prompt_path),
            "--in", str(pdir), "--source", "tool", "--toolsets",
            "file,vision" if kind == "visual" else "file", "-s", "engine-operator"]
    child_env = {k: v for k, v in os.environ.items() if k not in
                 ("HERMES_YOLO_MODE", "HERMES_SESSION_SOURCE", "HERMES_SESSION_SOURCE_EXPLICIT")}
    kw = dict(cwd=str(ROOT), stdout=log, stderr=err,
              env={**child_env, "AGENT_OPERATOR": "1"})
    if sys.platform == "win32":
        kw["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = popen(args, **kw)
    except OSError as e:
        log.close(); err.close()
        (work / "brain-error.txt").write_text(str(e), encoding="utf-8")
        core.db().execute("UPDATE jobs SET error=? WHERE id=? AND status='paused'",
                          (str(e), job_id))
        return False
    log.close(); err.close()
    _lock_path(job_id, kind).write_text(str(proc.pid), encoding="utf-8")
    core.db().execute("UPDATE jobs SET error=NULL WHERE id=? AND status='paused'", (job_id,))
    return True


def requeue(job_id) -> bool:
    pdir = project_dir(job_id)
    kind = task_kind(pdir)
    if kind is not None:
        print(f"job {job_id}: still waiting on {kind} — not requeuing", file=sys.stderr)
        return False
    ok = core.requeue_job(job_id)
    print(f"job {job_id}: {'requeued' if ok else 'not paused / missing'}")
    return ok


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("nudge", "requeue"):
        sys.exit("usage: py brain.py nudge|requeue <job_id>")
    cmd, jid = sys.argv[1], int(sys.argv[2])
    ok = nudge(jid, force=True) if cmd == "nudge" else requeue(jid)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
