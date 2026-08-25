"""Clip engines. An engine takes a job and returns clips; how it gets the media is
its own business. clipinn downloads only the segments it selected, so it owns
acquisition; raw pulls the whole source first.

ponytail: a dict, not a plugin system. Two engines is exactly when the shape becomes
visible and not one line before.
"""
import json, os, sys
from pathlib import Path

from core import acquire, clip, probe

CLIPINN_ROOT = Path(os.environ.get(
    "CLIPINN_ROOT", r"C:\Users\ALLTRON\content\creathor\clipinn"))


def raw(job, workdir):
    """Plain time-range cut. No selection, no captions — the honest baseline."""
    src, method = acquire(job["url"], workdir)
    out = workdir / "clip.mp4"
    clip(src, out, job["start_s"], job["end_s"])
    h, dur = probe(out)
    return {"acq_method": method, "src_bytes": os.path.getsize(src), "paused": False,
            "clips": [{"file": str(out), "duration_s": round(dur, 1), "height": h}]}


def clipinn(job, workdir):
    """Rubric-scored viral clips, 9:16, subtitles burned in.

    Returns paused=True when the engine needs a human decision (no LLM key ->
    moments must be scored by hand). That is a real product state, not a failure.
    """
    if str(CLIPINN_ROOT) not in sys.path:
        sys.path.insert(0, str(CLIPINN_ROOT))
    from clipinn import pipeline, config

    project = f"clipable-{job['id']}"
    completed = pipeline.run(project, job["url"])

    pdir = Path(config.PROJECTS_DIR) / project
    manifest = pdir / "clips.json"
    clips = []
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        clips = [{"file": c.get("file"), "duration_s": c.get("duration_s"),
                  "score": c.get("score"), "title": c.get("suggested_title", ""),
                  "hook": c.get("hook_text", ""), "caption": c.get("caption", ""),
                  "hashtags": c.get("hashtags", [])} for c in data.get("clips", [])]
    return {"acq_method": "clipinn", "src_bytes": None,
            "paused": not completed, "project_dir": str(pdir), "clips": clips}


ENGINES = {"raw": raw, "clipinn": clipinn}
