"""Durable job worker. Claims one queued job at a time, runs it, records every stage.

ponytail: single worker, SQLite claim. Move to Postgres SKIP LOCKED when a second
worker exists — the claim is the only thing that changes.
"""
import time, traceback
from core import db, MEDIA, acquire, clip, log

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
    workdir = MEDIA / str(jid)
    log(jid, "downloading", job["url"])
    t0 = time.time()
    src, method = acquire(job["url"], workdir)
    import os
    size = os.path.getsize(src)
    c.execute("UPDATE jobs SET stage='clipping',src_path=?,src_bytes=?,acq_method=? WHERE id=?",
              (src, size, method, jid))
    log(jid, "downloaded", f"{size/1e6:.1f}MB via {method} in {time.time()-t0:.0f}s")

    out = workdir / "clip.mp4"
    clip(src, out, job["start_s"], job["end_s"])
    c.execute("UPDATE jobs SET status='done',stage='done',out_path=?,finished_at=? WHERE id=?",
              (str(out), time.time(), jid))
    log(jid, "done", str(out))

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
