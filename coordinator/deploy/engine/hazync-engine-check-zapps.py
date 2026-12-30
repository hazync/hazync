#!/usr/bin/env python3
"""Pages when a zAPP on the engine board stops answering or falls behind the unbroken proof (30.12.2026).

On 29.12.2026 the host shut the board box down. After the reboot the tip follower's timer, started by hand and never
enabled, stayed off. Coin check answered 502 for a day, and liveness and deposit stayed at block 118,291 while the
unbroken proof moved past 126,900. Nothing failed, so nothing paged. This check asks the coordinator, as a visitor's page
does, for the spine's end and each zAPP's height, and fails (OnFailure pages) when one does not answer or is more than
ZAPP_MAX_LAG blocks behind.

Environment:
  COORD_URL      the coordinator, default http://127.0.0.1:8920
  ZAPP_MAX_LAG   blocks a zAPP may trail the spine's end, default 2000 (the follower runs every 10 minutes)
  ZAPP_CHECK     comma list of zync,live,deposit (default all three)
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL = os.environ.get("COORD_URL", "http://127.0.0.1:8920").rstrip("/")
LAG = int(os.environ.get("ZAPP_MAX_LAG", "2000"))
WHICH = [w for w in os.environ.get("ZAPP_CHECK", "zync,live,deposit").split(",") if w]
PATHS = {"zync": "/api/zync/tip", "live": "/api/zapp/live/tip", "deposit": "/api/zapp/deposit/tip"}
NAMES = {"zync": "Coin check", "live": "coin liveness", "deposit": "deposit proof"}


def get(path):
    with urllib.request.urlopen(URL + path, timeout=30) as r:
        return json.loads(r.read(1 << 20))


def height_of(d):
    """The newest height a zAPP's /tip answer names: {"tip": h}, {"height": h}, or a list of those (tip mode serves the
    two newest pinned heights)."""
    if isinstance(d, list):
        hs = [height_of(x) for x in d]
        hs = [h for h in hs if h is not None]
        return max(hs) if hs else None
    if isinstance(d, dict):
        for k in ("tip", "height", "at"):
            v = d.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
            if isinstance(v, (list, dict)):
                h = height_of(v)
                if h is not None:
                    return h
    if isinstance(d, int) and not isinstance(d, bool):
        return d
    return None


def main():
    try:
        spine = get("/api/state?slim=1")["progress"]["spine_hi"]
    except Exception as e:
        print(f"ZAPP CHECK: the coordinator's state did not answer: {type(e).__name__}: {e}")
        return 1
    bad = []
    for w in WHICH:
        try:
            h = height_of(get(PATHS[w]))
        except urllib.error.HTTPError as e:
            bad.append(f"{NAMES[w]} answers {e.code}")
            continue
        except Exception as e:
            bad.append(f"{NAMES[w]} unreachable: {type(e).__name__}")
            continue
        if h is None:
            bad.append(f"{NAMES[w]} gave no height")
        elif spine - h > LAG:
            bad.append(f"{NAMES[w]} at {h}, {spine - h} blocks behind the unbroken proof ({spine})")
        else:
            print(f"ok: {NAMES[w]} at {h} (unbroken proof {spine})")
    if bad:
        print("ZAPP BEHIND OR DOWN: " + "; ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
