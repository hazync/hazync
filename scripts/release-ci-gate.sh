#!/usr/bin/env bash
# The release CI gate: has the MAIN SUITE passed on this exact commit?
#
# Review (Fable, 2026-11-12, release #4): the old gate in release.sh counted ANY successful workflow run on HEAD, so one
# green windows-prove satisfied it; a queued, running or cancelled `adversarial` run was not "bad", so the image-id and
# soundness jobs need not have finished; and an unreadable answer from gh was "could not read CI status (continuing)".
#
# Now: every job named in REQUIRED must have a check run on <sha> whose LATEST attempt completed with `success`.
# Missing, queued, running, cancelled, failed: refused, each named. An unreadable answer is refused too; the only way
# past it is RELEASE_CI_UNREADABLE_OK=1, typed by the operator, and the release log says so (release-sign.yml clears it).
#
# Fable f3 #7 (30.11.2026): only GitHub Actions' own check runs count (any GitHub App with checks: write can post a
# check run of any name); every page of check runs is read (one page of 100 was); and a job in FULL_REQUIRED counts only
# from a run of a FULL event (its push run is a sample).
#
# beta.1 review (02.12.2026): github-actions itself posts a check run of any name that a workflow file DEFINES, and for a
# pull_request event that file comes from the merge of the PR's head with its BASE, which a writer can make a branch of
# their own (one workflow whose jobs are named like REQUIRED and run `true`). Only a check run whose workflow run is
# WORKFLOW (adversarial.yml) on a TRUSTED event counts: push, schedule, workflow_dispatch, where the workflow file is the
# commit's own. A pull_request run (green or red) is not read at all.
#
#   scripts/release-ci-gate.sh <sha> [owner/repo]     exit 0 = green, 1 = not green, 2 = could not read
#   CI_GATE_JSON=<file>                               read {"check_runs": [...], "workflow_runs": [{"check_suite_id",
#                                                     "event"}...]} from a file (tests), not the API
set -uo pipefail
SHA="${1:?usage: release-ci-gate.sh <sha> [owner/repo]}"
REPO="${2:-hazync/hazync}"
# The jobs a release must not ship without (adversarial.yml). A job renamed there must be renamed here: a name that
# matches nothing is refused as missing, never skipped. name[n] is a matrix job of n shards: GitHub names its runs
# "name (0)" .. "name (n-1)", and every one of them is required (review round 5: a bare "libzync-rig" matched no run
# once the rig became a matrix, and every release would have been refused).
# Fable f3 #7: zapps (every zAPP's tests and wasm pins), engine-tests (hzengine's unit tests, the batched signature
# check, MSM) and utreexo-follower test what the engine release ships, and were not required.
# Fable f3 #6 (30.11.2026): hzengine-cuda-reproducible, the release CUDA hzengine rebuilt from scratch against its
# record (hzengine-reproducible checks only the CPU one).
# host-reproducible (30.11.2026): the Linux product host rebuilt from scratch = reproduce/host.expected.
REQUIRED="reproducible-image-id soundness-suite libzync-hosts hzengine-reproducible hzengine-cuda-reproducible verifiers-reproducible host-reproducible libzync-chain libzync-rig[2] libzync-vectors[8] libzync-signet libzync-blocks libzync-tests zapps engine-tests utreexo-follower accumulator-tests dependency-audit"
# The jobs whose push run is a SAMPLE: adversarial.yml's libzync-vectors runs every 4th Core vector on a push or pull
# request and every case on the nightly schedule or a manual run. For these only a check run whose workflow run's event
# is in FULL_EVENTS counts (the newest such attempt). Release a commit the nightly run has covered, or dispatch
# adversarial on main at that commit.
FULL_REQUIRED="libzync-vectors[8]"
FULL_EVENTS="schedule workflow_dispatch"
TRUSTED_EVENTS="push schedule workflow_dispatch"
WORKFLOW=".github/workflows/adversarial.yml"

TMPD=$(mktemp -d) || exit 2
trap 'rm -rf "$TMPD"' EXIT
# Through FILES, not argv or the environment: a real commit's check runs (148 on main's HEAD, 30.11.2026, 440 KB) are
# past the kernel's argument limit, and the old `python3 - "$json"` died with "Argument list too long" and then read
# as "CI not green" with no reason.
if [ -n "${CI_GATE_JSON:-}" ]; then
    cp "$CI_GATE_JSON" "$TMPD/in.json" 2>/dev/null || : > "$TMPD/in.json"
else
    # REST, not `gh pr checks --json` / `gh run list`: the installed gh may predate those flags, and an error must
    # not read as an empty list. Every page, one JSON object per line, joined below; any failed call is unreadable.
    : > "$TMPD/in.json"
    if gh api --paginate "repos/$REPO/commits/$SHA/check-runs?per_page=100" --jq '.check_runs[]' \
           > "$TMPD/cr.ndjson" 2>/dev/null \
       && gh api --paginate "repos/$REPO/actions/runs?head_sha=$SHA&per_page=100" \
              --jq '.workflow_runs[] | {check_suite_id, event, path}' > "$TMPD/wr.ndjson" 2>/dev/null; then
        python3 - "$TMPD" <<'PY' 2>/dev/null || : > "$TMPD/in.json"
import json, sys
d = sys.argv[1]
rows = lambda p: [json.loads(l) for l in open(p) if l.strip()]
json.dump({"check_runs": rows(f"{d}/cr.ndjson"), "workflow_runs": rows(f"{d}/wr.ndjson")}, open(f"{d}/in.json", "w"))
PY
    fi
fi
out=$(REQUIRED="$REQUIRED" FULL_REQUIRED="$FULL_REQUIRED" FULL_EVENTS="$FULL_EVENTS" TRUSTED_EVENTS="$TRUSTED_EVENTS" \
      WORKFLOW="$WORKFLOW" python3 - "$TMPD/in.json" <<'PY'
import json, os, re, sys
try:
    d = json.load(open(sys.argv[1]))
    runs = d["check_runs"]
    trusted_ev = set(os.environ["TRUSTED_EVENTS"].split())
    # a check suite counts only when its workflow run is WORKFLOW on a trusted event (header: beta.1 review)
    events = {w["check_suite_id"]: w.get("event") for w in d.get("workflow_runs") or []
              if w.get("event") in trusted_ev and (w.get("path") or "").split("@")[0] == os.environ["WORKFLOW"]}
except Exception:
    print("UNREADABLE"); sys.exit(0)
runs = [r for r in runs if isinstance(r, dict) and (r.get("app") or {}).get("slug") == "github-actions"
        and (r.get("check_suite") or {}).get("id") in events]
def newest(rs):   # a re-run adds a check run with the same name: the newest attempt is the one that counts
    latest = {}
    for r in rs:
        k = r.get("name")
        if k not in latest or (r.get("id") or 0) > (latest[k].get("id") or 0):
            latest[k] = r
    return latest
def expand(req):
    for n in req.split():
        m = re.fullmatch(r"([A-Za-z0-9_-]+)\[([1-9][0-9]*)\]", n)
        yield from ([f"{m.group(1)} ({i})" for i in range(int(m.group(2)))] if m else [n])
full_events = set(os.environ["FULL_EVENTS"].split())
full = set(expand(os.environ["FULL_REQUIRED"]))
latest = newest(runs)
latest_full = newest([r for r in runs if events.get((r.get("check_suite") or {}).get("id")) in full_events])
bad = []
for name in expand(os.environ["REQUIRED"]):
    r = (latest_full if name in full else latest).get(name)
    if r is None:
        bad.append(f"{name}: no {'full (' + '/'.join(sorted(full_events)) + ') ' if name in full else ''}run on this commit")
    elif r.get("status") != "completed":
        bad.append(f"{name}: {r.get('status')}")
    elif r.get("conclusion") != "success":
        bad.append(f"{name}: {r.get('conclusion')}")
print("OK" if not bad else "BAD " + "; ".join(bad))
PY
)
case "$out" in
    OK)          echo "CI green on ${SHA:0:8}: all $(echo $REQUIRED | wc -w) required jobs passed"; exit 0 ;;
    UNREADABLE)  if [ "${RELEASE_CI_UNREADABLE_OK:-}" = 1 ]; then
                     echo "WARNING: could not read CI for ${SHA:0:8}; continuing ONLY because RELEASE_CI_UNREADABLE_OK=1"; exit 0
                 fi
                 echo "could not read CI status for ${SHA:0:8} (an unreadable answer is not a pass;"
                 echo "  RELEASE_CI_UNREADABLE_OK=1 overrides, if you have checked the runs yourself)"; exit 2 ;;
    *)           echo "CI not green on ${SHA:0:8}: ${out#BAD }"; exit 1 ;;
esac
