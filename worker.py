"""Durable job worker. Claims one queued job at a time, runs it, records every stage.

ponytail: single worker, SQLite claim. Move to Postgres SKIP LOCKED when a second
worker exists — the claim is the only thing that changes.
"""
import json, socket, sys, time, traceback
from core import db, MEDIA, log
from engines import ENGINES
import notify

MAX_ATTEMPTS = 2

# ponytail: single-instance via a bound port, not a pidfile — the OS releases it when
# the process dies, however it dies, so there is no stale lock to clean up. Two workers
# on one SQLite claim is a real race, and I have started duplicates twice by hand.
_LOCK_PORT = 47653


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
    row = c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
    if row:
        c.execute("UPDATE jobs SET status='running',stage='downloading',started_at=?,"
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
    status = "paused" if result.get("paused") else "done"
    c.execute("UPDATE jobs SET status=?,stage=?,acq_method=?,src_bytes=?,clips_json=?,"
              "out_path=?,finished_at=? WHERE id=?",
              (status, status, result.get("acq_method"), result.get("src_bytes"),
               json.dumps(clips), clips[0]["file"] if clips else None,
               time.time(), jid))
    log(jid, status, f"{len(clips)} clip(s) in {time.time()-t0:.0f}s")
    if status == "done":
        sent = notify.send(
            notify.job_message(job, clips, details=bool(job["notify_details"])),
            chat_id=job["telegram_chat_id"])
        # Log the outcome either way. A silent success is indistinguishable from a
        # notification that never ran, which is how a whole job finished without one.
        log(jid, "notified" if sent else "NOT notified")


def main():
    _lock = claim_singleton()
    c = db()
    # crash recovery: a worker that died mid-job left its row 'running'
    n = c.execute("UPDATE jobs SET status='queued',stage='queued' WHERE status='running'").rowcount
    log("-", "worker", f"started (requeued {n} orphaned)")
    while True:
        job = claim(c)
        if not job:
            time.sleep(2); continue
        try:
            process(c, job)
        except Exception as e:
            requeue = job["attempts"] + 1 < MAX_ATTEMPTS
            c.execute("UPDATE jobs SET status=?,error=?,finished_at=? WHERE id=?",
                      ("queued" if requeue else "failed", str(e)[:2000], time.time(), job["id"]))
            log(job["id"], "failed" if not requeue else "retrying", str(e)[:300])
            if not requeue:
                notify.send("\n".join([
                    f"🛑 <b>ClipAble</b>: job {job['id']} FAILED",
                    notify._escape(job["url"])[:120],
                    notify._escape(str(e))[:300],
                ]), chat_id=job["telegram_chat_id"])
            traceback.print_exc()

if __name__ == "__main__":
    main()
