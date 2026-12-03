#!/usr/bin/env bash
# The Windows engine prover for a release (hzengine.exe, engine/host): fetched from CI, never built here (Fable f3 #5,
# #12; 30.11.2026).
#
#   scripts/windows-engine.sh fetch <commit-sha> <out.zip>    # pick the run, download, check, zip
#   scripts/windows-engine.sh check <zip> <commit-sha>        # check a staged zip against its recorded BUILD-INFO.txt
#
# The zip's name says which build: hazync-engine-x86_64-windows-cuda.zip (hzengine.exe + cudart64_*.dll, artifact
# hzengine-windows-x86_64-cuda) or hazync-engine-x86_64-windows-cpu.zip (hzengine.exe alone, artifact
# hzengine-windows-x86_64-cpu).
#
# WHICH RUN (engine/RELEASE_PLAN.md, Fable f3 #12): only a run of .github/workflows/engine-windows.yml in this
# repository whose conclusion is success, whose head SHA is the release commit, and whose inputs were the defaults.
# engine-windows names its artifacts *-nonrelease when any dispatch input was not the default (freeze/windows-pinning),
# so a run with such an artifact never counts; the artifacts must be named exactly hzengine-windows-x86_64-cuda and
# -cpu, BOTH present once each (a run that built one of them is not a whole release build), unexpired, with the
# sha256 digest GitHub recorded at upload. The newest such run is taken. The selection is scripts/ci_artifacts.py's
# (tested with fake API answers by scripts/test-release-driver.sh).
#
# WHAT IS CHECKED: the download is the artifact GitHub recorded (its digest); the artifact holds one directory with
# BUILD-INFO.txt (out/ or out-cpu/) and the build log beside it, nothing else; BUILD-INFO.txt names this commit, this run
# and the release inputs, and lists every file of that directory with its sha256 (ci_artifacts.py build-info); the CUDA
# exe carries code for every release GPU architecture in every module and no system-scope atomic
# (scripts/gpu_code_archs.py, as engine-windows.yml checked it); the CPU exe names no nvcuda.dll. The zip is written
# with fixed timestamps and order, so fetching the same artifact twice gives the same bytes (the Windows GPU gate's
# marker names the zip's sha256). Its BUILD-INFO.txt and run are kept beside it, hidden from the release:
# .<zip>.build-info and .<zip>.run ("<run id> <commit>"), which `check` and scripts/release_records.py read.
#
# NOT checked here, and cannot be: that hzengine.exe proves (it needs a Windows NVIDIA card: release.sh step 4b's
# Windows marker), and that the binary is what another build would give (nothing rebuilds the Windows binaries a second
# time to compare: engine/RELEASE_PLAN.md, open).
#
# Uses `gh api` only (the release box's gh 2.4 has no `gh run list --json` / `gh run download`).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
REPO_SLUG="${REPO_SLUG:-hazync/hazync}"
WF=.github/workflows/engine-windows.yml
ARCHS=61,70,75,80,86,89,90,120
die() { echo "FAIL $*" >&2; exit 1; }
kind_of() {
    case "$(basename "$1")" in
      hazync-engine-x86_64-windows-cuda.zip) KIND=cuda; ART=hzengine-windows-x86_64-cuda; SUB=out ;;
      hazync-engine-x86_64-windows-cpu.zip)  KIND=cpu;  ART=hzengine-windows-x86_64-cpu;  SUB=out-cpu ;;
      *) die "$(basename "$1"): want hazync-engine-x86_64-windows-cuda.zip or -cpu.zip" ;;
    esac
}
DISPATCH="gh workflow run engine-windows.yml --ref main      # default inputs only; about two hours"

check_exe() {   # <dir holding the files>
    local d=$1
    [ -f "$d/hzengine.exe" ] || die "no hzengine.exe in $ART"
    if [ "$KIND" = cuda ]; then
        [ "$(find "$d" -maxdepth 1 -name 'cudart64_*.dll' | wc -l)" = 1 ] || die "$ART must hold exactly one cudart64_*.dll"
        local g; g=$(python3 scripts/gpu_code_archs.py "$d/hzengine.exe" --require "$ARCHS" 2>&1) \
            || { printf '%s\n' "$g" | sed 's/^/       /' >&2; die "hzengine.exe lacks a release GPU architecture in a module, or has a system-scope atomic"; }
        echo "  ok   hzengine.exe: every GPU module holds $ARCHS, no system-scope atomic"
    else
        python3 -c "import sys;sys.exit(1 if b'nvcuda.dll' in open(sys.argv[1],'rb').read().lower() else 0)" "$d/hzengine.exe" \
            || die "the CPU hzengine.exe names nvcuda.dll: it is a CUDA build"
    fi
}

case "${1:-}" in
  fetch)
    SHA="${2:?usage: $0 fetch <commit-sha> <out.zip>}"; OUT="${3:?out.zip}"
    [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "want a full 40-hex commit sha, got '$SHA'"
    kind_of "$OUT"
    [ -z "${CI_ONLY_RUN:-}" ] || [[ "$CI_ONLY_RUN" =~ ^[0-9]+$ ]] || die "CI_ONLY_RUN must be a run id, got '$CI_ONLY_RUN'"
    W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
    mkdir -p "$W/arts"
    # CI_RUNS_JSON / CI_ARTIFACTS_DIR / CI_ARTIFACT_ZIPS: the tests' fake API (scripts/test-release-driver.sh)
    if [ -n "${CI_RUNS_JSON:-}" ]; then
        cp "$CI_RUNS_JSON" "$W/runs.json" || die "cannot read $CI_RUNS_JSON"
        cp "$CI_ARTIFACTS_DIR"/*.json "$W/arts/" 2>/dev/null || true
    else
        gh api --paginate "repos/$REPO_SLUG/actions/workflows/engine-windows.yml/runs?head_sha=$SHA&per_page=100" \
            --jq '.workflow_runs[]' > "$W/runs.json" || die "cannot list engine-windows runs: refusing (unreadable is not empty)"
        for r in $(python3 -c "import json,sys
for l in open(sys.argv[1]):
    l=l.strip()
    if l: print(json.loads(l)['id'])" "$W/runs.json"); do
            gh api --paginate "repos/$REPO_SLUG/actions/runs/$r/artifacts?per_page=100" --jq '.artifacts[]' > "$W/arts/$r.json" \
                || rm -f "$W/arts/$r.json"
        done
    fi
    sel=$(python3 scripts/ci_artifacts.py select ${CI_ONLY_RUN:+--only-run "$CI_ONLY_RUN"} --runs "$W/runs.json" --artifacts-dir "$W/arts" --commit "$SHA" \
            --repo "$REPO_SLUG" --workflow "$WF" --want hzengine-windows-x86_64-cuda,hzengine-windows-x86_64-cpu \
            --forbid-suffix=-nonrelease) \
        || die "no engine-windows run of ${SHA:0:12} a release can take (above). Dispatch one on the release commit:
           $DISPATCH"
    run_id=$(awk '$1=="RUN" {print $2}' <<< "$sel")
    read -r _ _ art_id digest <<< "$(awk -v a="$ART" '$1=="ART" && $2==a' <<< "$sel")"
    [ -n "$run_id" ] && [ -n "$art_id" ] || die "the selection named no run / artifact"
    echo "  engine-windows run $run_id (${SHA:0:12}): downloading $ART (artifact $art_id)…"
    if [ -n "${CI_ARTIFACT_ZIPS:-}" ]; then
        cp "$CI_ARTIFACT_ZIPS/$art_id.zip" "$W/a.zip" || die "no fake artifact $art_id"
    else
        gh api "repos/$REPO_SLUG/actions/artifacts/$art_id/zip" > "$W/a.zip" || die "could not download artifact $art_id"
    fi
    python3 scripts/ci_artifacts.py unpack --zip "$W/a.zip" --digest "$digest" --out "$W/a" || die "the download is not the artifact"
    # one directory with BUILD-INFO.txt (the workflow's out/ or out-cpu/), and only build logs beside it
    extra=$(cd "$W/a" && find . -mindepth 1 -maxdepth 1 ! -name "$SUB" ! -name 'build*.log' -print)
    [ -z "$extra" ] || die "unexpected entries in $ART: $extra"
    [ -f "$W/a/$SUB/BUILD-INFO.txt" ] || die "$ART has no $SUB/BUILD-INFO.txt (an engine-windows.yml from before freeze/windows-pinning)"
    [ -z "$(find "$W/a/$SUB" -mindepth 1 -type d)" ] || die "$ART/$SUB holds a directory"
    python3 scripts/ci_artifacts.py build-info --info "$W/a/$SUB/BUILD-INFO.txt" --dir "$W/a/$SUB" --commit "$SHA" --run "$run_id" \
        || die "$ART is not what its BUILD-INFO.txt records for this commit, this run and the release inputs"
    check_exe "$W/a/$SUB"
    names=$(cd "$W/a/$SUB" && find . -maxdepth 1 -type f \( -name hzengine.exe -o -name 'cudart64_*.dll' \) | sed 's|^\./||' | sort)
    other=$(cd "$W/a/$SUB" && find . -maxdepth 1 -type f ! -name hzengine.exe ! -name 'cudart64_*.dll' ! -name BUILD-INFO.txt | sed 's|^\./||')
    [ -z "$other" ] || die "unexpected files in $ART/$SUB: $other"
    # shellcheck disable=SC2086  # plain file names
    python3 scripts/ci_artifacts.py zip --src "$W/a/$SUB" --out "$OUT" $names >/dev/null || die "could not write the zip"
    cp "$W/a/$SUB/BUILD-INFO.txt" "$(dirname "$OUT")/.$(basename "$OUT").build-info"
    echo "$run_id $SHA" > "$(dirname "$OUT")/.$(basename "$OUT").run"
    python3 scripts/ci_artifacts.py zip-check --zip "$OUT" --info "$(dirname "$OUT")/.$(basename "$OUT").build-info" \
        --kind "$KIND" --commit "$SHA" >/dev/null || die "the zip just written does not check"
    echo "  ok   $(basename "$OUT") from engine-windows run $run_id ($(stat -c%s "$OUT") bytes, $(sha256sum "$OUT" | cut -c1-16))"
    ;;
  check)
    Z="${2:?usage: $0 check <zip> <commit-sha>}"; SHA="${3:?commit-sha}"
    [ -f "$Z" ] || die "$Z does not exist"
    kind_of "$Z"
    BI="$(dirname "$Z")/.$(basename "$Z").build-info"; RUN="$(dirname "$Z")/.$(basename "$Z").run"
    [ -f "$BI" ] && [ -f "$RUN" ] || die "$Z has no recorded BUILD-INFO.txt / run beside it (fetch it with: $0 fetch)"
    [ "$(cut -d' ' -f2 "$RUN")" = "$SHA" ] || die "$Z was fetched for commit $(cut -d' ' -f2 "$RUN" | cut -c1-12), not ${SHA:0:12}"
    python3 scripts/ci_artifacts.py zip-check --zip "$Z" --info "$BI" --kind "$KIND" --commit "$SHA" || die "$Z is not its recorded build"
    W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$Z" "$W" || die "cannot unpack $Z"
    check_exe "$W"
    ;;
  *) echo "usage: $0 fetch <commit-sha> <out.zip> | check <zip> <commit-sha>" >&2; exit 2 ;;
esac
