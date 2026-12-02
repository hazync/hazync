#!/usr/bin/env bash
# The release CI gate refuses everything the old one let through (review 11-12, release #4).
#
#   scripts/test-release-ci-gate.sh            # must PASS
#   scripts/test-release-ci-gate.sh --control  # a COPY of the gate reduced to one green job; MUST FAIL
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
CONTROL=0; [ "${1:-}" = "--control" ] && CONTROL=1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
GATE=./scripts/release-ci-gate.sh
if [ "$CONTROL" = 1 ]; then
    # the old gate's meaning: one passing job is enough, whatever else is missing, running or cancelled
    sed 's/^REQUIRED=.*/REQUIRED="dependency-audit"/' "$GATE" > "$T/gate.sh"; chmod +x "$T/gate.sh"; GATE=$T/gate.sh
    echo "CONTROL: the gate reduced to one green job -- the checks below MUST fail"
fi
REQ=$(sed -n 's/^REQUIRED="\(.*\)"$/\1/p' scripts/release-ci-gate.sh)
FULL=$(sed -n 's/^FULL_REQUIRED="\(.*\)"$/\1/p' scripts/release-ci-gate.sh)
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }
# fixture <file> <name:status:conclusion:id[:suite[:app]]>...  (every required job success, then the overrides, then
# extras). Check suite 1 is a push run, 2 workflow_dispatch, 3 schedule, 4 pull_request (all adversarial.yml), 5 a
# pull_request run of another workflow file, 6 a push run of another workflow file; the full-run jobs
# (FULL_REQUIRED) are in suite 2, the rest in suite 1; every run is GitHub Actions' unless the sixth field names an app.
fixture() {
    local f=$1; shift
    python3 - "$f" "$REQ" "$FULL" "$@" <<'PY'
import json, sys
import re
f, extra = sys.argv[1], sys.argv[4:]
def expand(s):   # name[n]: a matrix job, its runs "name (0)" .. "name (n-1)" (as the gate expands it)
    out = []
    for n in s.split():
        m = re.fullmatch(r"([A-Za-z0-9_-]+)\[([1-9][0-9]*)\]", n)
        out += [f"{m.group(1)} ({i})" for i in range(int(m.group(2)))] if m else [n]
    return out
req, full = expand(sys.argv[2]), set(expand(sys.argv[3]))
def run(name, status, concl, rid, suite, app="github-actions"):
    return {"name": name, "status": status, "conclusion": concl or None, "id": int(rid),
            "check_suite": {"id": int(suite)}, "app": {"slug": app}}
runs = {n: run(n, "completed", "success", 100 + i, 2 if n in full else 1) for i, n in enumerate(req)}
out = list(runs.values())
for e in extra:
    p = e.split(":")
    name, status, concl, rid = p[:4]
    suite = p[4] if len(p) > 4 and p[4] else (2 if name in full else 1)
    app = p[5] if len(p) > 5 else "github-actions"
    if rid == "replace":
        out = [r for r in out if r["name"] != name]
        if status == "drop": continue
        rid = runs.get(name, {}).get("id", 1)
    out.append(run(name, status, concl, rid, suite, app))
A = ".github/workflows/adversarial.yml"
wr = [{"check_suite_id": 1, "event": "push", "path": A}, {"check_suite_id": 2, "event": "workflow_dispatch", "path": A},
      {"check_suite_id": 3, "event": "schedule", "path": A}, {"check_suite_id": 4, "event": "pull_request", "path": A},
      {"check_suite_id": 5, "event": "pull_request", "path": ".github/workflows/x.yml"},
      {"check_suite_id": 6, "event": "push", "path": ".github/workflows/x.yml"}]
json.dump({"total_count": len(out), "check_runs": out, "workflow_runs": wr}, open(f, "w"))
PY
}
run() { CI_GATE_JSON="$1" "$GATE" deadbeefcafe 2>&1; }

fixture "$T/green" ;                                              run "$T/green" >/dev/null; check "$([ $? = 0 ] && echo 1)" "every required job passed: green"
fixture "$T/missing" "soundness-suite:drop::replace";            run "$T/missing" >/dev/null; check "$([ $? = 1 ] && echo 1)" "soundness-suite never ran: refused"
fixture "$T/running" "libzync-chain:in_progress::replace";       run "$T/running" >/dev/null; check "$([ $? = 1 ] && echo 1)" "libzync-chain still running: refused"
fixture "$T/queued" "reproducible-image-id:queued::replace";     run "$T/queued" >/dev/null;  check "$([ $? = 1 ] && echo 1)" "reproducible-image-id queued: refused"
fixture "$T/cancel" "libzync-rig (1):completed:cancelled:replace"; run "$T/cancel" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a cancelled job is not a pass: refused"
fixture "$T/shard" "libzync-vectors (7):drop::replace";          run "$T/shard" >/dev/null;   check "$([ $? = 1 ] && echo 1)" "one shard of a matrix job never ran: refused"
fixture "$T/bare" "libzync-rig (0):drop::replace" "libzync-rig (1):drop::replace" "libzync-rig:completed:success:998"
run "$T/bare" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a run named just libzync-rig does not stand in for its shards: refused"
fixture "$T/rerun_ok" "libzync-chain:completed:failure:replace" "libzync-chain:completed:success:999"
run "$T/rerun_ok" >/dev/null; check "$([ $? = 0 ] && echo 1)" "failed, then re-run green: the newest attempt counts (green)"
fixture "$T/rerun_bad" "libzync-chain:completed:failure:999";    run "$T/rerun_bad" >/dev/null; check "$([ $? = 1 ] && echo 1)" "green, then re-run red: the newest attempt counts (refused)"
python3 -c 'import json,sys;json.dump({"total_count":1,"check_runs":[{"name":"windows-prove","status":"completed","conclusion":"success","id":5,"app":{"slug":"github-actions"},"check_suite":{"id":1}}],"workflow_runs":[{"check_suite_id":1,"event":"push","path":".github/workflows/adversarial.yml"}]},open(sys.argv[1],"w"))' "$T/win"
run "$T/win" >/dev/null; check "$([ $? = 1 ] && echo 1)" "only windows-prove green (the main suite never ran): refused"
echo 'gh: HTTP 502' > "$T/junk"
run "$T/junk" >/dev/null; check "$([ $? = 2 ] && echo 1)" "an unreadable answer is refused (exit 2), not 'continuing'"
RELEASE_CI_UNREADABLE_OK=1 CI_GATE_JSON="$T/junk" "$GATE" deadbeef >/dev/null 2>&1; check "$([ $? = 0 ] && echo 1)" "... unless the operator types RELEASE_CI_UNREADABLE_OK=1"
# Fable f3 #7 (30.11.2026)
for j in zapps engine-tests utreexo-follower; do
    fixture "$T/no-$j" "$j:drop::replace"; run "$T/no-$j" >/dev/null; check "$([ $? = 1 ] && echo 1)" "$j never ran (it tests what the engine release ships): refused"
done
# Fable f3 #6 (30.11.2026): the release CUDA hzengine's from-scratch rebuild
fixture "$T/no-cuda" "hzengine-cuda-reproducible:drop::replace"; run "$T/no-cuda" >/dev/null
check "$([ $? = 1 ] && echo 1)" "hzengine-cuda-reproducible never ran (the CUDA release binary unchecked): refused"
fixture "$T/red-cuda" "hzengine-cuda-reproducible:completed:failure:replace"; run "$T/red-cuda" >/dev/null
check "$([ $? = 1 ] && echo 1)" "hzengine-cuda-reproducible failed (the CUDA bytes are not the record's): refused"
fixture "$T/sample" "libzync-vectors (3):drop::replace" "libzync-vectors (3):completed:success:997:1"
run "$T/sample" >/dev/null; check "$([ $? = 1 ] && echo 1)" "libzync-vectors green only on a push run (every 4th vector): refused"
fixture "$T/sample-pr" "libzync-vectors (3):drop::replace" "libzync-vectors (3):completed:success:997:4"
run "$T/sample-pr" >/dev/null; check "$([ $? = 1 ] && echo 1)" "... or only on a pull_request run: refused"
fixture "$T/nightly" "libzync-vectors (3):drop::replace" "libzync-vectors (3):completed:success:997:3"
run "$T/nightly" >/dev/null; check "$([ $? = 0 ] && echo 1)" "libzync-vectors green on the nightly schedule run: green"
fixture "$T/sample-newer" "libzync-vectors (5):completed:failure:996:1"
run "$T/sample-newer" >/dev/null; check "$([ $? = 0 ] && echo 1)" "a newer push SAMPLE run does not replace the full run's verdict (green)"
fixture "$T/full-red" "libzync-vectors (5):completed:failure:996:2"
run "$T/full-red" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a newer full run that failed is the verdict: refused"
fixture "$T/big" ; python3 - "$T/big" <<'PY'
import json, sys   # a real commit: 148 check runs, 440 KB (main, 30.11.2026); here 4 MB, past the argument limit
d = json.load(open(sys.argv[1]))
d["check_runs"] += [{"name": f"other ({i})", "status": "completed", "conclusion": "success", "id": 10**6 + i,
                     "check_suite": {"id": 1}, "app": {"slug": "github-actions"}, "output": {"text": "x" * 2000}}
                    for i in range(2000)]
json.dump(d, open(sys.argv[1], "w"))
PY
run "$T/big" >/dev/null; check "$([ $? = 0 ] && echo 1)" "4 MB of check runs (past the argument limit) is read, not 'not green' with no reason: green"
fixture "$T/app" "soundness-suite:drop::replace" "soundness-suite:completed:success:995:1:some-app"
run "$T/app" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a green soundness-suite posted by another GitHub App does not count: refused"
fixture "$T/app2" "soundness-suite:completed:failure:replace" "soundness-suite:completed:success:995:1:some-app"
run "$T/app2" >/dev/null; check "$([ $? = 1 ] && echo 1)" "... nor does it outvote GitHub Actions' failed run: refused"
# beta.1 review (02.12.2026): a pull_request run's workflow file comes from the merge with the PR's BASE, which a writer
# can make a branch of their own: such runs never count, green or red, and neither does another workflow file's run
fixture "$T/pr-outvote" "soundness-suite:completed:failure:replace" "soundness-suite:completed:success:995:5"
run "$T/pr-outvote" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a green soundness-suite from a PR run of another workflow file does not outvote the failed push run: refused"
fixture "$T/pr-adv" "soundness-suite:completed:failure:replace" "soundness-suite:completed:success:995:4"
run "$T/pr-adv" >/dev/null; check "$([ $? = 1 ] && echo 1)" "... nor from a PR run of adversarial.yml (its file is the merge's, not the commit's): refused"
fixture "$T/other-wf" "soundness-suite:completed:failure:replace" "soundness-suite:completed:success:995:6"
run "$T/other-wf" >/dev/null; check "$([ $? = 1 ] && echo 1)" "... nor from a push run of another workflow file: refused"
fixture "$T/pr-only" "dependency-audit:drop::replace" "dependency-audit:completed:success:995:4"
run "$T/pr-only" >/dev/null; check "$([ $? = 1 ] && echo 1)" "a job green only on a PR run: refused (no trusted run)"
fixture "$T/pr-red" "libzync-chain:completed:failure:999:4"
run "$T/pr-red" >/dev/null; check "$([ $? = 0 ] && echo 1)" "a newer red PR run does not replace the push run's verdict (green)"
out=$(run "$T/running"); check "$(echo "$out" | grep -q 'libzync-chain: in_progress' && echo 1)" "the refusal names the job and its state ($out)"

if [ "$CONTROL" = 1 ]; then
    if [ "$fails" -ge 5 ]; then echo "CONTROL OK: $fails checks fail under the old meaning, as they must"; exit 0; fi
    echo "CONTROL BROKEN: only $fails failed -- this test proves nothing"; exit 1
fi
[ "$fails" = 0 ] && echo PASS || echo "FAIL ($fails)"
[ "$fails" = 0 ] || exit 1
exit 0
