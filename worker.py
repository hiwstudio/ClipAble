"""Durable job worker. Claims one queued job at a time, runs it, records every stage.

ponytail: single worker, SQLite claim. Move to Postgres SKIP LOCKED when a second
worker exists — the claim is the only thing that changes.
"""
import json, socket, sys, time, traceback
from core import db, MEDIA, log
from engines import ENGINES
import brain
import notify

MAX_ATTEMPTS = 2
RETRY_DELAY_S = 60

# ponytail: single-instance via a bound port, not a pidfile — the OS releases it when
# the process dies, however it dies, so there is no stale lock to clean up. Two workers
# on one SQLite claim is a real race, and I have started duplicates twice by hand.
_LOCK_PORT = 47653


def notify_creds(job):
    """(chat_id, token, send_clips) for the account that owns this job.

    Per-account bot credentials live on the users row. A job's own chat_id still
    wins over the account's, and anything unset falls through to the project .env
    default - so an account with no Telegram set up behaves exactly as before.
    """
    chat = job["telegram_chat_id"] if "telegram_chat_id" in job.keys() else None
    token, files = None, False
    if job["owner"]:
        row = db().execute(
            "SELECT telegram_chat_id, telegram_token, telegram_send_clips "
            "FROM users WHERE name=?", (job["owner"],)).fetchone()
        if row:
            chat = chat or row["telegram_chat_id"]
            token = row["telegram_token"]
            files = bool(row["telegram_send_clips"])
    return chat, token, files


def claim_singleton():
    lock = socket.socket()
    try:
        lock.bind(("127.0.0.1", _LOCK_PORT))
    except OSError:
        print("another worker is already running - exiting", flush=True)
        sys.exit(0)
    return lock  # must stay referenced for the whole process lifetime

def claim(c):
    c.execute("BEGIN IMMEDIATE")
    row = c.execute("SELECT * FROM jobs WHERE status='queued' "
                    "AND (retry_at IS NULL OR retry_at<=?) ORDER BY id LIMIT 1",
                    (time.time(),)).fetchone()
    if row:
        c.execute("UPDATE jobs SET status='running',stage='downloading',retry_at=NULL,started_at=?,"
                  "attempts=attempts+1 WHERE id=?", (time.time(), row["id"]))
    c.execute("COMMIT")
    return row

def process(c, job):
    jid = job["id"]
    engine = job["engine"] or "raw"
    workdir = MEDIA / str(jid)
    workdir.mkdir(parents=True, exist_ok=True)
    log(jid, engine, job["url"])
    t0 = time.time()

    result = ENGINES[engine](job, workdir)

    clips = result.get("clips", [])
    warning = result.get("warning")
    retrying = bool(result.get("retry_downloads") and record_failure(c, jid, warning))
    status = "queued" if retrying else "paused" if result.get("paused") else "done"
    c.execute("UPDATE jobs SET status=?,stage=?,error=?,retry_at=?,acq_method=?,src_bytes=?,clips_json=?,"
              "out_path=?,finished_at=? WHERE id=?",
              (status, status, warning, time.time() + RETRY_DELAY_S if retrying else None,
               result.get("acq_method"), result.get("src_bytes"),
               json.dumps(clips), clips[0]["file"] if clips else None,
               None if retrying else time.time(), jid))
    log(jid, status, f"{len(clips)} clip(s) in {time.time()-t0:.0f}s")
    if status == "paused":
        # Hermes, not the clipper. A Telegram to the owner here would look like
        # "done" when the clips are not ready yet.
        ok = brain.nudge(jid)
        log(jid, "brain" if ok else "brain FAILED")
        if not ok:
            current = db().execute("SELECT error FROM jobs WHERE id=?",
                                   (jid,)).fetchone()
            reason = current["error"] if current else None
            chat_id, token, _ = notify_creds(job)
            notify.send(
                f"🧠 <b>ClipAble</b>: job {jid} paused. "
                f"{notify._escape(reason or 'Hermes did not start.')} "
                f"Retry with <code>python brain.py nudge {jid}</code> after fixing the cause.",
                chat_id=chat_id, token=token)
    if status == "done":
        chat_id, token, send_files = notify_creds(job)
        sent = notify.send(
            notify.job_message(job, clips, details=bool(job["notify_details"])),
            chat_id=chat_id, token=token)
        # Log the outcome either way. A silent success is indistinguishable from a
        # notification that never ran, which is how a whole job finished without one.
        log(jid, "notified" if sent else "NOT notified")
        if send_files:
            # Uploads happen after the text is on its way: a 70MB job should not
            # cost the account the message that tells them the work is finished.
            got, total = notify.send_clips(clips, chat_id=chat_id, token=token)
            log(jid, f"clips uploaded {got}/{total}")


_rescue_alerted = set()


def record_failure(c, job_id, exc):
    """A scoring pause is a successful handoff, not a failed download attempt."""
    count = c.execute("SELECT failure_count FROM jobs WHERE id=?", (job_id,)).fetchone()[0] + 1
    retry = count < MAX_ATTEMPTS
    now = time.time()
    c.execute("UPDATE jobs SET status=?,stage=?,error=?,failure_count=?,retry_at=?,"
              "finished_at=? WHERE id=?",
              ("queued" if retry else "failed", "queued" if retry else "failed",
               str(exc)[:2000], count, now + RETRY_DELAY_S if retry else None,
               None if retry else now, job_id))
    return retry


def rescue_paused():
    """A pause with no live Hermes run is a stuck job. Nudge again.

    The first nudge is in process(). If Hermes dies after that, or writes
    moments.json and fails to requeue, nobody is coming to this chat — this
    loop is the substitute.
    """
    for r in db().execute("SELECT * FROM jobs WHERE status='paused'"):
        jid = r["id"]
        kind = brain.task_kind(brain.project_dir(jid))
        if kind and brain.already_running(jid, kind):
            continue
        before = db().execute("SELECT error FROM jobs WHERE id=?", (jid,)).fetchone()
        previous_error = before["error"] if before else None
        reason = brain.provider_blocked(jid, kind) if kind else None
        if reason:
            if previous_error != reason:
                log(jid, "brain blocked", reason)
            continue
        ok = brain.nudge(jid)
        log(jid, "brain rescue" if ok else "brain rescue FAILED")
        if not ok and jid not in _rescue_alerted:
            _rescue_alerted.add(jid)
            current = db().execute("SELECT error FROM jobs WHERE id=?",
                                   (jid,)).fetchone()
            reason = current["error"] if current else None
            chat_id, token, _ = notify_creds(r)
            notify.send(
                f"🧠 <b>ClipAble</b>: job {jid} still paused. "
                f"{notify._escape(reason or 'Hermes did not start.')} "
                f"Retry with <code>python brain.py nudge {jid}</code> after fixing the cause.",
                chat_id=chat_id, token=token)


def main():
    _lock = claim_singleton()
    c = db()
    # crash recovery: a worker that died mid-job left its row 'running'
    n = c.execute("UPDATE jobs SET status='queued',stage='queued' WHERE status='running'").rowcount
    log("-", "worker", f"started (requeued {n} orphaned)")
    idle = 0
    while True:
        job = claim(c)
        if not job:
            idle += 1
            if idle % 15 == 0:          # every ~30s of idle, not every 2s tick
                rescue_paused()
            time.sleep(2)
            continue
        idle = 0
        try:
            process(c, job)
        except Exception as e:
            requeue = record_failure(c, job["id"], e)
            log(job["id"], "failed" if not requeue else "retrying", str(e)[:300])
            if not requeue:
                chat_id, token, _ = notify_creds(job)
                notify.send("\n".join([
                    f"🛑 <b>ClipAble</b>: job {job['id']} FAILED",
                    notify._escape(job["url"])[:120],
                    notify._escape(str(e))[:300],
                ]), chat_id=chat_id, token=token)
            traceback.print_exc()

if __name__ == "__main__":
    main()
