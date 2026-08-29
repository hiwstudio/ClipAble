"""ClipAble slice: acquisition + clip + job store. Shared by app.py, worker.py, acqtest.py."""
import os, sqlite3, subprocess, time, shutil, glob
from pathlib import Path

ROOT = Path(__file__).parent
MEDIA = ROOT / "media"
DB = ROOT / "clipable.db"

# ponytail: PATH ffmpeg here is ImageMagick's 4.2.3, which hangs on recode and
# resolves concat paths against CWD. Pin the real build; env override for deploy.
FFMPEG = os.environ.get("FFMPEG") or next(
    (p for p in [
        r"C:\Users\ALLTRON\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-8.1.2-full_build\bin\ffmpeg.exe",
    ] if os.path.exists(p)), shutil.which("ffmpeg") or "ffmpeg")

# Browser cookies are the only working YouTube bypass on this machine (KB: VPN egress 403).
# Unset it on a server — that is the whole point of the acquisition test.
COOKIES_BROWSER = os.environ.get("COOKIES_FROM_BROWSER", "firefox")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  start_s REAL NOT NULL DEFAULT 0,
  end_s REAL,
  status TEXT NOT NULL DEFAULT 'queued',   -- queued|running|done|failed
  stage TEXT NOT NULL DEFAULT 'queued',    -- queued|downloading|clipping|done
  attempts INTEGER NOT NULL DEFAULT 0,
  src_path TEXT, out_path TEXT, src_bytes INTEGER,
  acq_method TEXT, error TEXT,
  created_at REAL NOT NULL, started_at REAL, finished_at REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, id);
"""

MIGRATIONS = [
    ("engine", "TEXT NOT NULL DEFAULT 'raw'"),
    ("clips_json", "TEXT"),
    # The seam for per-user notifications: a job notifies its own chat when it has
    # one, else the default. Accounts and a connect button are the missing pieces.
    ("telegram_chat_id", "TEXT"),
    ("notify_details", "INTEGER NOT NULL DEFAULT 0"),
    ("style", "TEXT NOT NULL DEFAULT 'blur'"),
    # a restyle job points back at the clip it re-renders
    ("parent_job", "INTEGER"),
    ("parent_clip", "INTEGER"),
    # clipinn render + selection options, all of them already in the engine and
    # previously reachable only from its CLI. NULL means "engine default".
    ("captions_pos", "TEXT"),      # top | middle | bottom | off
    ("subtitles_pos", "TEXT"),     # top | middle | bottom | off
    ("sub_style", "TEXT"),         # word | phrase
    ("font", "TEXT"),
    ("max_clips", "INTEGER"),
    ("min_score", "REAL"),
    ("clip_min_s", "INTEGER"),
    ("clip_max_s", "INTEGER"),
    ("split_image", "TEXT"),
    ("source_file", "TEXT"),       # an uploaded file instead of a URL
]


def db():
    c = sqlite3.connect(DB, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    have = {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
    for col, ddl in MIGRATIONS:          # ponytail: additive only, no migration tool
        if col not in have:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
    return c

def log(job_id, stage, msg=""):
    print(f"[job {job_id}] {stage} {msg}".rstrip(), flush=True)

def run(cmd, timeout):
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")

def acquire(url, dest_dir, timeout=1800, cookies=True):
    """Download full source. Returns (path, method). Raises RuntimeError with yt-dlp tail.

    ponytail: full download then local cut. Range-fetching (--download-sections) stalls
    silently behind YouTube throttling — measured, see KB. Do not "optimize" it back.
    """
    dest_dir = Path(dest_dir); dest_dir.mkdir(parents=True, exist_ok=True)
    base = [
        "yt-dlp", "--no-playlist", "--no-progress", "--newline",
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
        "--merge-output-format", "mp4",
        "--ffmpeg-location", FFMPEG,
        "-o", str(dest_dir / "src.%(ext)s"), url,
    ]
    attempts = [("direct", base)]
    if cookies and COOKIES_BROWSER:
        attempts.append((f"cookies:{COOKIES_BROWSER}", base + ["--cookies-from-browser", COOKIES_BROWSER]))
    last = ""
    for method, cmd in attempts:
        rc, out = run(cmd, timeout)
        files = sorted(glob.glob(str(dest_dir / "src.*")))
        if rc == 0 and files:
            return files[0], method
        last = out[-1500:]
    raise RuntimeError(f"acquisition failed: {last}")

def clip(src, out, start_s=0.0, end_s=None, timeout=900):
    """Cut [start_s, end_s) accurately, normalized to h264/aac mp4.

    ponytail: re-encode always. Stream copy snaps the start to the previous keyframe
    (measured: a 3->12s request returned 0->12s), and sources come back as av1/opus
    which many players will not touch. Wrong start time is the product's core defect,
    so this is not the place to save CPU. Copy-mode is a later optimization, gated on
    the request landing on a keyframe.
    """
    out = str(out)
    span = ["-t", str(end_s - start_s)] if end_s else []
    rc, err = run([FFMPEG, "-y", "-ss", str(start_s), "-i", str(src), *span,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                   "-movflags", "+faststart", out], timeout)
    if rc != 0 or not os.path.exists(out) or os.path.getsize(out) < 1024:
        raise RuntimeError(f"clip failed: {err[-1200:]}")
    return out

def probe(path):
    """(height, duration) of a media file. A 'successful' download that is 360p is not
    a usable clip source, so acquisition has to report quality, not just bytes."""
    d, n = os.path.split(FFMPEG)
    ff = os.path.join(d, n.replace("ffmpeg", "ffprobe")) if d else "ffprobe"
    # ponytail: telemetry never fails the job. A missing ffprobe once turned a working
    # download into a reported acquisition failure and corrupted the whole measurement.
    try:
        rc, out = run([ff, "-v", "error", "-select_streams", "v:0", "-show_entries",
                       "stream=height", "-show_entries", "format=duration",
                       "-of", "default=nw=1:nk=1", str(path)], 120)
    except Exception:
        return 0, 0.0
    nums = [float(x) for x in out.split() if x.replace(".", "", 1).isdigit()]
    return (int(nums[0]) if nums else 0), (nums[1] if len(nums) > 1 else 0.0)


OPTION_COLUMNS = ("captions_pos", "subtitles_pos", "sub_style", "font", "max_clips",
                  "min_score", "clip_min_s", "clip_max_s", "split_image", "source_file")


def create_job(url, start_s=0.0, end_s=None, engine="raw", notify_details=False,
               style="blur", parent_job=None, parent_clip=None, **options):
    """Extra keyword args are the engine options in OPTION_COLUMNS.

    Unknown keys raise rather than being dropped: a silently ignored option is the
    exact failure this project keeps producing.
    """
    bad = set(options) - set(OPTION_COLUMNS)
    if bad:
        raise TypeError(f"unknown job option(s): {', '.join(sorted(bad))}")
    cols = ["url", "start_s", "end_s", "engine", "notify_details", "style",
            "parent_job", "parent_clip", "created_at"]
    vals = [url, start_s, end_s, engine, int(notify_details), style,
            parent_job, parent_clip, time.time()]
    for k, v in options.items():
        if v is not None:
            cols.append(k)
            vals.append(v)
    c = db()
    cur = c.execute(f"INSERT INTO jobs({','.join(cols)}) "
                    f"VALUES({','.join('?' * len(vals))})", vals)
    return cur.lastrowid

def get_job(job_id):
    return db().execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def poster(video_path, out_path, at_s=1.0, timeout=60):
    """One frame from a clip, cached on disk next to it.

    ponytail: extracted on demand rather than during render, so the thousands of
    frames already sitting in finished jobs get posters too without re-running them.
    """
    if os.path.exists(out_path) and os.path.getsize(out_path) > 512:
        return out_path
    rc, err = run([FFMPEG, "-y", "-ss", str(at_s), "-i", str(video_path),
                   "-frames:v", "1", "-vf", "scale=270:-2", "-q:v", "5", str(out_path)],
                  timeout)
    if rc != 0 or not os.path.exists(out_path):
        raise RuntimeError(f"poster failed: {err[-400:]}")
    return out_path
