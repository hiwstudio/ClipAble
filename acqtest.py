"""THE step-1 question: can we acquire reliably, from this box, at what cost?

Run on your laptop first (baseline), then on the cloud box with COOKIES_FROM_BROWSER=""
set. The gap between those two numbers decides whether ClipAble is a product.

  py acqtest.py urls.txt            # all urls, both methods
  py acqtest.py urls.txt --no-cookies
"""
import sys, time, shutil, json, os
from pathlib import Path
from core import acquire, MEDIA, COOKIES_BROWSER

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cookies = "--no-cookies" not in sys.argv
    urls = [l.strip() for l in open(args[0], encoding="utf-8") if l.strip() and not l.startswith("#")]
    # ponytail: per-pid workdir. Two overlapping runs shared one dir and yt-dlp
    # resumed a half-written .part into HTTP 416 — a fake failure in the one
    # measurement that has to be trustworthy.
    work = MEDIA / "_acqtest" / str(os.getpid())
    results = []
    for i, url in enumerate(urls, 1):
        d = work / str(i)
        shutil.rmtree(d, ignore_errors=True)
        t0 = time.time()
        try:
            path, method = acquire(url, d, timeout=1200, cookies=cookies)
            r = dict(url=url, ok=True, method=method, secs=round(time.time() - t0, 1),
                     mb=round(os.path.getsize(path) / 1e6, 1), error=None)
        except Exception as e:
            r = dict(url=url, ok=False, method=None, secs=round(time.time() - t0, 1),
                     mb=0, error=str(e)[-400:])
        results.append(r)
        print(f"{i}/{len(urls)} {'OK ' if r['ok'] else 'FAIL'} {r['secs']:>6}s "
              f"{r['mb']:>6}MB {r['method'] or ''}  {url[:70]}", flush=True)
        if not r["ok"]:
            print("      " + (r["error"] or "").replace("\n", "\n      ")[-400:], flush=True)

    ok = [r for r in results if r["ok"]]
    print("\n=== ACQUISITION REPORT ===")
    print(f"cookies enabled : {cookies} ({COOKIES_BROWSER or 'none'})")
    print(f"success rate    : {len(ok)}/{len(results)} = {100*len(ok)/max(len(results),1):.0f}%")
    if ok:
        print(f"median secs     : {sorted(r['secs'] for r in ok)[len(ok)//2]}")
        print(f"total MB        : {sum(r['mb'] for r in ok):.1f}")
        by = {}
        for r in ok: by[r["method"]] = by.get(r["method"], 0) + 1
        print(f"method split    : {by}")
    Path(f"acqtest-results-{os.getpid()}.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"wrote acqtest-results-{os.getpid()}.json")

if __name__ == "__main__":
    main()
