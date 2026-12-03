"""Reclaim disk from finished jobs.  py cleanup.py [--apply] [--days N]

Deletes only INTERMEDIATES: the downloaded source, extracted audio, and stray
working files. Never the clips themselves, and never the cached segments — restyle
re-renders from those, so deleting them would quietly break the retry button.

Scope is ClipAble's own work: media/ and clipinn projects named clipable-*. Your
other clipinn projects live in the same folder and are somebody's production
footage; a cleanup tool that wanders outside its own output is a data-loss bug.

Dry run by default. Nothing is deleted without --apply.
"""
import argparse, os, sys, time
from pathlib import Path

ROOT = Path(__file__).parent
# same lookup as engines.CLIPINN_ROOT, inlined so cleanup stays import-light
CLIPINN_PROJECTS = Path(os.environ.get("CLIPINN_ROOT") or next(
    (p for p in [Path.home() / "content" / "creathor" / "clipinn",
                 Path.home() / "content" / "CutLab" / "engines" / "clipinn"]
     if p.exists()), Path.home() / "content" / "CutLab" / "engines" / "clipinn")) / "projects"

KEEP_DIRS = {"clips", "segments"}          # deliverables, and restyle's inputs
KEEP_NAMES = {"clips.json", "moments.json", "timing_map.json", "info.json",
              "posting-plan.txt", "caption.txt"}


def owned_dirs():
    dirs = [ROOT / "media"]
    if CLIPINN_PROJECTS.exists():
        dirs += sorted(CLIPINN_PROJECTS.glob("clipable-*"))
    return [d for d in dirs if d.exists()]


def reclaimable(days):
    cutoff = time.time() - days * 86400
    for root in owned_dirs():
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            parts = p.relative_to(root).parts
            if KEEP_DIRS & set(parts) or p.name in KEEP_NAMES:
                continue
            if p.stat().st_mtime > cutoff:
                continue                    # still warm; a rerun may want it
            yield p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="actually delete")
    ap.add_argument("--days", type=int, default=3,
                    help="only touch files older than this (default 3)")
    args = ap.parse_args()

    files = list(reclaimable(args.days))
    total = sum(p.stat().st_size for p in files)
    for p in sorted(files, key=lambda p: -p.stat().st_size)[:10]:
        print(f"  {p.stat().st_size/1e6:8.1f} MB  {p}")
    if len(files) > 10:
        print(f"  ... and {len(files) - 10} more")
    print(f"\n{len(files)} file(s), {total/1e6:.0f} MB older than {args.days} day(s)")

    if not args.apply:
        print("dry run — nothing deleted. Add --apply to remove them.")
        return
    freed = 0
    for p in files:
        try:
            size = p.stat().st_size
            p.unlink()
            freed += size
        except OSError as e:
            print(f"  could not remove {p.name}: {e}", file=sys.stderr)
    print(f"freed {freed/1e6:.0f} MB")


if __name__ == "__main__":
    main()
