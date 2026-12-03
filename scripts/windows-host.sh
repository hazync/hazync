#!/usr/bin/env bash
# The Windows product host (the engine's DRIVER, CPU, host.exe alone) for a release: fetched from CI, never built here.
#
#   scripts/windows-host.sh fetch <commit-sha> <out.zip>    # pick the run, download, check, zip
#   scripts/windows-host.sh check <zip> <commit-sha>        # check a staged zip against what fetch recorded
#
# Since CUTOVER C8 (engine/C8_PLAN.md) the product host carries no guest and no prover: it prepares blocks, writes the
# guest's input streams and drives hzengine.exe (scripts/windows-engine.sh fetches that). windows-prove.yml's `prove` job
# builds it on windows-2022 (+crt-static, --locked in a RELEASE BUILD), checks its imports, and on Windows preps mainnet
# 1..200 to exactly the state the engine proved (verify-any --check-end of swiftsync-verify/tests/data/engine200:
# RANGE-OK ... end=board) and refuses two forgeries; it uploads host.exe as the artifact hazync-host-windows-x86_64-cpu.
# Its CUDA build went with RISC Zero: only hazync-host-x86_64-windows-cpu.zip exists. (Until 30.11.2026 this script
# checked the RISC Zero guest embedded in host.exe, which no host has had since C8.)
#
# WHICH RUN: windows-prove.yml of this repository, dispatched, a RELEASE BUILD (its run name says so: no restored
# caches, --locked; review 11-12, release #5), conclusion success with its `prove` job success, head SHA the release
# commit, the artifact once, unexpired, with the sha256 digest GitHub recorded; the newest such run
# (scripts/ci_artifacts.py select, tested with fake API answers by scripts/test-release-driver.sh). Dispatch it before
# releasing (artifacts expire after 14 days):
#
#     gh workflow run windows-prove.yml --ref main -f release_build=true
#
# WHAT IS CHECKED here, with no Windows: the download is the artifact GitHub recorded (its digest); it holds host.exe
# alone; host.exe names no nvcuda.dll and imports only DLLs Windows ships (scripts/pe_imports.py --cpu: no Visual C++
# runtime). The zip is written with fixed timestamps and order; beside it, hidden from the release,
# .<zip>.run = "<run id> <commit> <artifact digest> <sha256 of host.exe>", which `check` and scripts/release_records.py
# read. There is no record of host.exe in the tree: nothing rebuilds it to compare (engine/RELEASE_PLAN.md, open).
#
# Uses `gh api` only (the release box's gh 2.4 has no `gh run list --json` / `gh run download`).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
REPO_SLUG="${REPO_SLUG:-hazync/hazync}"
WF=.github/workflows/windows-prove.yml
ART=hazync-host-windows-x86_64-cpu
die() { echo "FAIL $*" >&2; exit 1; }
DISPATCH="gh workflow run windows-prove.yml --ref main -f release_build=true      # the prove job, about 40 min"
name_ok() { [ "$(basename "$1")" = hazync-host-x86_64-windows-cpu.zip ] || die "$(basename "$1"): want hazync-host-x86_64-windows-cpu.zip (the CUDA product host went with RISC Zero)"; }

check_exe() {   # <dir holding host.exe>
    local d=$1
    [ -f "$d/host.exe" ] || die "no host.exe"
    python3 -c "import sys;sys.exit(1 if b'nvcuda.dll' in open(sys.argv[1],'rb').read().lower() else 0)" "$d/host.exe" \
        || die "host.exe names nvcuda.dll: not the CPU driver host"
    local im; im=$(python3 scripts/pe_imports.py "$d/host.exe" --cpu 2>&1) \
        || { printf '%s\n' "$im" | sed 's/^/       /' >&2; die "host.exe needs a DLL Windows does not have"; }
    echo "  ok   host.exe imports only DLLs Windows ships, no nvcuda.dll"
}

case "${1:-}" in
  fetch)
    SHA="${2:?usage: $0 fetch <commit-sha> <out.zip>}"; OUT="${3:?out.zip}"
    [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "want a full 40-hex commit sha, got '$SHA'"
    name_ok "$OUT"
    [ -z "${CI_ONLY_RUN:-}" ] || [[ "$CI_ONLY_RUN" =~ ^[0-9]+$ ]] || die "CI_ONLY_RUN must be a run id, got '$CI_ONLY_RUN'"
    W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
    mkdir -p "$W/arts"
    if [ -n "${CI_RUNS_JSON:-}" ]; then    # the tests' fake API
        cp "$CI_RUNS_JSON" "$W/runs.json" || die "cannot read $CI_RUNS_JSON"
        cp "$CI_ARTIFACTS_DIR"/*.json "$W/arts/" 2>/dev/null || true
    else
        gh api --paginate "repos/$REPO_SLUG/actions/workflows/windows-prove.yml/runs?head_sha=$SHA&per_page=100" \
            --jq '.workflow_runs[]' > "$W/runs.json" || die "cannot list windows-prove runs: refusing (unreadable is not empty)"
        for r in $(python3 -c "import json,sys
for l in open(sys.argv[1]):
    l=l.strip()
    if l: print(json.loads(l)['id'])" "$W/runs.json"); do
            gh api --paginate "repos/$REPO_SLUG/actions/runs/$r/artifacts?per_page=100" --jq '.artifacts[]' > "$W/arts/$r.json" \
                || rm -f "$W/arts/$r.json"
            gh api --paginate "repos/$REPO_SLUG/actions/runs/$r/jobs?per_page=100" --jq '.jobs[]' > "$W/arts/$r.jobs.json" \
                || rm -f "$W/arts/$r.jobs.json"
        done
    fi
    sel=$(python3 scripts/ci_artifacts.py select ${CI_ONLY_RUN:+--only-run "$CI_ONLY_RUN"} --runs "$W/runs.json" --artifacts-dir "$W/arts" --commit "$SHA" \
            --repo "$REPO_SLUG" --workflow "$WF" --want "$ART" --events workflow_dispatch \
            --title-contains "RELEASE BUILD" --job prove) \
        || die "no windows-prove RELEASE BUILD of ${SHA:0:12} a release can take (above). Dispatch one on the release commit:
           $DISPATCH"
    run_id=$(awk '$1=="RUN" {print $2}' <<< "$sel")
    read -r _ _ art_id digest <<< "$(awk -v a="$ART" '$1=="ART" && $2==a' <<< "$sel")"
    [ -n "$run_id" ] && [ -n "$art_id" ] || die "the selection named no run / artifact"
    echo "  windows-prove run $run_id (${SHA:0:12}): downloading $ART (artifact $art_id)…"
    if [ -n "${CI_ARTIFACT_ZIPS:-}" ]; then
        cp "$CI_ARTIFACT_ZIPS/$art_id.zip" "$W/a.zip" || die "no fake artifact $art_id"
    else
        gh api "repos/$REPO_SLUG/actions/artifacts/$art_id/zip" > "$W/a.zip" || die "could not download artifact $art_id"
    fi
    python3 scripts/ci_artifacts.py unpack --zip "$W/a.zip" --digest "$digest" --out "$W/a" || die "the download is not the artifact"
    extra=$(cd "$W/a" && find . -mindepth 1 ! -name host.exe -print)
    [ -z "$extra" ] || die "unexpected entries in $ART: $extra"
    check_exe "$W/a"
    python3 scripts/ci_artifacts.py zip --src "$W/a" --out "$OUT" host.exe >/dev/null || die "could not write the zip"
    echo "$run_id $SHA $digest $(sha256sum "$W/a/host.exe" | cut -c1-64)" > "$(dirname "$OUT")/.$(basename "$OUT").run"
    echo "  ok   $(basename "$OUT") from windows-prove run $run_id ($(stat -c%s "$OUT") bytes, $(sha256sum "$OUT" | cut -c1-16))"
    ;;
  check)
    Z="${2:?usage: $0 check <zip> <commit-sha>}"; SHA="${3:?commit-sha}"
    [ -f "$Z" ] || die "$Z does not exist"
    name_ok "$Z"
    RUN="$(dirname "$Z")/.$(basename "$Z").run"
    [ -f "$RUN" ] || die "$Z has no recorded run beside it (fetch it with: $0 fetch)"
    read -r run_id rsha _ hsha < "$RUN"
    [ "$rsha" = "$SHA" ] || die "$Z was fetched for commit ${rsha:0:12}, not ${SHA:0:12}"
    W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
    python3 - "$Z" "$W" <<'PY' || die "$Z must hold host.exe alone"
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
if z.namelist() != ["host.exe"]:
    print("  entries: " + ", ".join(z.namelist()), file=sys.stderr); sys.exit(1)
z.extractall(sys.argv[2])
PY
    [ "$(sha256sum "$W/host.exe" | cut -c1-64)" = "$hsha" ] || die "$Z's host.exe is not the one fetched from windows-prove run $run_id"
    check_exe "$W"
    echo "  ok   $(basename "$Z"): host.exe of windows-prove run $run_id for ${SHA:0:12}"
    ;;
  *) echo "usage: $0 fetch <commit-sha> <out.zip> | check <zip> <commit-sha>" >&2; exit 2 ;;
esac
