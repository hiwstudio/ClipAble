"""ClipAble slice: acquisition + clip + job store. Shared by app.py, worker.py, acqtest.py."""
import hashlib, json, os, secrets, shutil, sqlite3, subprocess, time
from pathlib import Path
import downloader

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
CREATE TABLE IF NOT EXISTS users (
  name TEXT PRIMARY KEY,
  salt BLOB NOT NULL,
  hash BLOB NOT NULL,
  telegram_chat_id TEXT,
  created_at REAL NOT NULL
);
"""

# NULL = unlimited (alltron). A number = clips allowed per calendar day (kong, may).
USER_MIGRATIONS = [
    ("daily_limit", "INTEGER"),
    # An operator-set "today starts here" mark. Clips made before it stop counting
    # against the quota. This exists so a quota can be forgiven without rewriting
    # job history - backdating created_at would corrupt the record of what actually
    # ran and when, to fix something that is really a policy decision.
    ("quota_reset_at", "REAL"),
    # Per-account Telegram delivery: their own bot, their own chat. The .env bot
    # stays the fallback, so an account with nothing set here keeps behaving
    # exactly as it did before this existed.
    ("telegram_token", "TEXT"),
    # Uploading the rendered files is an explicit opt-in, not a default: a finished
    # job can be 70MB+, and most accounts never asked for the files.
    ("telegram_send_clips", "INTEGER NOT NULL DEFAULT 0"),
]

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
    # Who submitted it. Everything a person can see or act on is filtered by this,
    # so it is the one column that must never be NULL on a new row.
    ("owner", "TEXT"),
    # More than one time range from one video, one job, one card - JSON list of
    # [start_s, end_s] pairs. NULL/absent falls back to the single start_s/end_s
    # columns, so every job created before this exists still reads correctly.
    ("ranges_json", "TEXT"),
    # A clipinn.textstyle spec as JSON: preset plus per-layer colours, box, fonts, case
    # and subtitle timing. NULL renders the Classic look, identical to before looks.
    ("text_style", "TEXT"),
    # youtube | tiktok. The button in the UI, not autodetection: a YouTube job
    # must never grow TikTok impersonate flags.
    ("source", "TEXT NOT NULL DEFAULT 'youtube'"),
    # Claims include normal scoring/visual resumes; only actual exceptions spend
    # the retry budget. A delayed retry must not block other queued work.
    ("failure_count", "INTEGER NOT NULL DEFAULT 0"),
    ("retry_at", "REAL"),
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
    have_u = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
    for col, ddl in USER_MIGRATIONS:
        if col not in have_u:
            c.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
    return c

def log(job_id, stage, msg=""):
    print(f"[job {job_id}] {stage} {msg}".rstrip(), flush=True)

def run(cmd, timeout):
    p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")

def acquire(url, dest_dir, timeout=1800, cookies=True, source="youtube"):
    """Download full source. Returns (path, method). Raises RuntimeError with yt-dlp tail.

    ponytail: full download then local cut. Range-fetching (--download-sections) stalls
    silently behind YouTube throttling — measured, see KB. Do not "optimize" it back.

    TikTok needs Chrome TLS impersonation and must not use the Firefox YouTube cookie
    jar. Keep that authentication choice scoped to TikTok URLs only.
    """
    dest_dir = Path(dest_dir); dest_dir.mkdir(parents=True, exist_ok=True)
    is_tiktok = source == "tiktok" or "tiktok.com" in (url or "").lower()
    base = [
        "--no-playlist", "--no-progress", "--newline",
        *( ["--impersonate", "chrome"] if is_tiktok else [] ),
        "--socket-timeout", "30", "--retries", "3", "--fragment-retries", "3",
        "-f", "bv*[height<=1080]+ba/b[height<=1080]",
        "--merge-output-format", "mp4",
        "--ffmpeg-location", FFMPEG,
        "-o", str(dest_dir / "src.%(ext)s"), url,
    ]
    method = "impersonate:chrome" if is_tiktok else "direct"
    if not is_tiktok and cookies and COOKIES_BROWSER:
        method = f"cookies:{COOKIES_BROWSER}"
        base += ["--cookies-from-browser", COOKIES_BROWSER]
    result = downloader.run(base, timeout)
    rc, out = result.returncode, result.stdout + result.stderr
    if rc == 0:
        # .part files and unmerged video/audio tracks are not finished sources.
        for ext in ("mp4", "mkv", "webm", "mov"):
            path = dest_dir / f"src.{ext}"
            if path.is_file() and path.stat().st_size >= 1024:
                height, duration = probe(path)
                if height > 0 and duration > 0:
                    return str(path), method
        raise RuntimeError("acquisition finished without a usable video file")
    raise RuntimeError(f"acquisition failed: {downloader.error_summary(out)}")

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
                  "min_score", "clip_min_s", "clip_max_s", "split_image", "source_file",
                  "ranges_json", "text_style")


# --- accounts -------------------------------------------------------------
# No self-signup: accounts are created from the command line by the operator.
# pbkdf2 from the standard library - a password store is not the place to be
# clever, and a real KDF with a per-user salt is the whole requirement.
PBKDF_ROUNDS = 240_000


def _derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF_ROUNDS)


def create_user(name, password, telegram_chat_id=None):
    name = name.strip().lower()
    if not name or not password:
        raise ValueError("both a name and a password are required")
    salt = secrets.token_bytes(16)
    db().execute(
        "INSERT INTO users(name,salt,hash,telegram_chat_id,created_at) VALUES(?,?,?,?,?)",
        (name, salt, _derive(password, salt), telegram_chat_id, time.time()))
    return name


def set_password(name, password):
    salt = secrets.token_bytes(16)
    cur = db().execute("UPDATE users SET salt=?, hash=? WHERE name=?",
                       (salt, _derive(password, salt), name.strip().lower()))
    return cur.rowcount == 1


def verify_user(name, password):
    """Return the account name on success, else None.

    Always runs the derivation, even when the account does not exist, so the reply
    takes the same time either way and cannot be used to discover valid names.
    """
    row = db().execute("SELECT * FROM users WHERE name=?",
                       ((name or "").strip().lower(),)).fetchone()
    salt = row["salt"] if row else bytes(16)
    expected = row["hash"] if row else bytes(32)
    ok = secrets.compare_digest(_derive(password or "", salt), expected)
    return row["name"] if (row and ok) else None


def list_users():
    return db().execute("SELECT name, telegram_chat_id, daily_limit, created_at "
                        "FROM users ORDER BY name").fetchall()


def reset_quota(name):
    """Forgive today's usage for one account. Returns False if no such account."""
    cur = db().execute("UPDATE users SET quota_reset_at=? WHERE name=?",
                       (time.time(), name.strip().lower()))
    return cur.rowcount == 1


def set_daily_limit(name, limit):
    """limit=None means unlimited. Returns False if the account does not exist."""
    cur = db().execute("UPDATE users SET daily_limit=? WHERE name=?",
                       (limit, name.strip().lower()))
    return cur.rowcount == 1


def get_daily_limit(name):
    row = db().execute("SELECT daily_limit FROM users WHERE name=?",
                       (name,)).fetchone()
    return row["daily_limit"] if row else None


def clips_today(owner):
    """Clips already produced by this owner since local midnight.

    Counts only DONE jobs' actual clips_json length - a queued or running job's
    eventual output is not yet real. This machine has exactly one worker, so at
    most one job is ever in flight; the caller enforces the limit at submission
    time (clamping max_clips, or refusing a range count that would exceed it),
    which is what keeps an in-flight job from being double-counted or missed.
    """
    cutoff = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    row = db().execute("SELECT quota_reset_at FROM users WHERE name=?",
                       (owner,)).fetchone()
    if row and row["quota_reset_at"]:
        # a mid-day forgiveness moves the start line forward, never backward
        cutoff = max(cutoff, row["quota_reset_at"])
    rows = db().execute(
        "SELECT clips_json FROM jobs WHERE owner=? AND status='done' "
        "AND created_at>=?", (owner, cutoff)).fetchall()
    return sum(len(json.loads(r["clips_json"])) for r in rows if r["clips_json"])


def create_job(url, start_s=0.0, end_s=None, engine="raw", notify_details=False,
               style="blur", parent_job=None, parent_clip=None, owner=None,
               source="youtube",
               **options):
    """Extra keyword args are the engine options in OPTION_COLUMNS.

    Unknown keys raise rather than being dropped: a silently ignored option is the
    exact failure this project keeps producing.
    """
    bad = set(options) - set(OPTION_COLUMNS)
    if bad:
        raise TypeError(f"unknown job option(s): {', '.join(sorted(bad))}")
    if source not in ("youtube", "tiktok"):
        raise ValueError(f"unknown source {source!r}")
    cols = ["url", "start_s", "end_s", "engine", "notify_details", "style",
            "parent_job", "parent_clip", "owner", "source", "created_at"]
    vals = [url, start_s, end_s, engine, int(notify_details), style,
            parent_job, parent_clip, owner, source, time.time()]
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


def requeue_job(job_id):
    """Put a paused job back on the queue so the worker continues the pipeline.

    Only paused rows move. A running or failed job being forced back to queued
    is how work gets duplicated or a real failure gets laundered.
    """
    cur = db().execute(
        "UPDATE jobs SET status='queued', stage='queued', error=NULL, retry_at=NULL, finished_at=NULL "
        "WHERE id=? AND status='paused'",
        (job_id,))
    return cur.rowcount == 1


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
