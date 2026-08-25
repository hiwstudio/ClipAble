"""Durable job worker. Claims one queued job at a time, runs it, records every stage.

ponytail: single worker, SQLite claim. Move to Postgres SKIP LOCKED when a second
worker exists — the claim is the only thing that changes.
"""
import json, time, traceback
from core import db, MEDIA, log
from engines import ENGINES

MAX_ATTEMPTS = 2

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


def main():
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
            traceback.print_exc()

if __name__ == "__main__":
    main()
