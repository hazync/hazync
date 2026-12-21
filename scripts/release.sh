#!/usr/bin/env bash
# Cut a Hazync release. ONE COMMAND, from a clean checkout to a signed, verified, `latest` release.
#
#   NOTES=<notes.md> ./scripts/release.sh v1.0.0     # the release
#   ./scripts/release.sh v1.0.0 --dry-run             # every step up to publishing, for real; publishes nothing
#   ./scripts/release.sh v1.0.0 --verify-only         # resume at step 6 for a published release (signing, checks)
#
# WHY THIS EXISTS. Every piece of a release already existed as its own script; nothing drove them.
# The ORDER, and roughly a dozen traps, lived only in coordinator/deploy/RUNBOOK.md — so cutting a
# release meant reading a runbook correctly while tired, and each trap below is one that was actually
# walked into, in production, at least once:
#
#   * dist/ is not cleaned between releases, so it holds the LAST release's binaries
#   * a stale artifact can be BYTE-IDENTICAL IN SIZE to a correct one (the id is a fixed-width hex
#     literal), so size and mtime are both worthless as staleness signals
#   * release-sign.yml signs WHATEVER IS ATTACHED AT PUBLISH TIME and never picks up late additions
#   * publishing does NOT make a release `latest`, and older `gh` has no --latest at all
#   * the /latest/download/ CDN serves the PREVIOUS binary for minutes after the pointer is fixed
#
# Every one of those is a step below that fails loudly instead of a paragraph someone must recall.
#
# THE ENGINE (OpenVM) RELEASE (Fable f3 #5, 30.11.2026; engine/RELEASE_TOOLING.md, engine/RELEASE_PLAN.md). What ships
# is scripts/release-assets.txt (release-sign.yml reads it too); the images it publishes are reproduce/engine-release.tsv
# (written at the Stage 4 freeze: until then step 1 refuses). The steps:
#   1   preflight: clean tree, HEAD = origin/main, the tag free, the release CI gate, tools, disk, the maintainer key in
#       this keyring, the published core record and a fixture proof by that image
#   2   the Linux product host (the engine's driver): reproduce/host-release.sh, its bytes reproduce/host.expected's
#   2b  the Windows zips, fetched from CI for THIS commit: the driver host (windows-prove RELEASE BUILD,
#       scripts/windows-host.sh) and hzengine.exe (engine-windows with the release inputs, scripts/windows-engine.sh)
#   3   everything else: scripts/package-release.sh (hzengine, the verifier and zAPP CLIs, every wasm module and glue,
#       the key tarballs, the worker and scripts), each checked against its record as it is staged
#   4   the gate: dist/ holds exactly the release set; EVERY staged asset is its record (scripts/release_records.py: an
#       asset with no record rule is refused); the staged verifiers accept a real proof and refuse tampered ones, and the
#       CLI verifies it against the PUBLISHED image and key with nothing given (check-release-verifiers.sh --published)
#   4b  the real-GPU gate's markers for exactly these files
#   5   tag and publish (every asset in the create call), read back the exact set and sizes
#   6   wait for release-sign.yml
#   7   the signed manifest: every asset, the staged bytes, this tag / commit / image, the exact set, and a GOOD
#       signature by the maintainer key (scripts/release-gpg-check.sh: fatal unless good)
#   7b  the two assets CI adds when signing, downloaded and tested: the aarch64 verifier (its record, run under qemu on
#       the real proof, the published image) and the Windows installer (the manifest's hash = the hash the installer
#       build recorded, an Inno Setup executable)
#   8   `latest`, read back by the API, and /latest/download/ serving this release's verifier (by its hash), run on the
#       real proof against the published image
#
# --dry-run runs steps 1-4b FOR REAL (builds, fetches, packages, checks) and stops before the tag. A refusal there does
# not stop it: it is listed (WOULD REFUSE) and the run goes on, so one dry run shows everything that is missing; it
# exits 1 if anything would be refused. A real run dies at the first refusal.
#
# ⛔ A TAG IS NEVER MOVED. The sign job reads scripts/release-assets.txt and reproduce/engine-release.tsv from whatever
# the tag points at when it runs, and refuses a tag that moved since release-gate passed it; a v* tag ruleset
# (30.11.2026) refuses the move anyway. A failed signing is recovered by running release-sign.yml again (step 6 says
# how); a wrong release is a new version.
#
# RESUMABLE. Each step checks whether its work is already done and skips it: re-run the same command.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

TAG="${1:-}"
DRY=0
VERIFY_ONLY=0
case "${2:-}" in
    --dry-run) DRY=1 ;;
    # Resume at step 6 for a release that is already tagged and published but not yet signed (or signed but not yet
    # checked): the state a cancelled signing job leaves. Re-running from the top is impossible there by design:
    # preflight refuses because the tag exists.
    --verify-only) VERIFY_ONLY=1 ;;
    "") ;;
    *) echo "usage: $0 vMAJOR.MINOR.PATCH [--dry-run|--verify-only]" >&2; exit 2 ;;
esac

REPO_SLUG="${REPO_SLUG:-hazync/hazync}"
DIST="${DIST:-dist}"
# Every asset this script uploads, and the ones release-sign.yml adds, from ONE list both read.
# Fable rc.1 review (F7): release.sh (awk, takes $2) and release_records.py (counts a line only when it is EXACTLY
# `release <name>`) must agree on the asset set. A `release <name>  # note` line is three fields: release.sh would
# still take $2 and ship it, but release_records.py drops it, so the asset would be uploaded and counted yet NEVER
# checked against a record. Refuse any release/sign line that is not exactly two fields, so the parsers cannot diverge.
_bad_lines=$(awk '($1=="release"||$1=="sign") && NF!=2 {print "       line "NR": "$0}' scripts/release-assets.txt)
[ -z "$_bad_lines" ] || die "scripts/release-assets.txt has a release/sign line that is not exactly '<release|sign> <name>'
       (a trailing comment would make release.sh and release_records.py disagree on the asset set):
$_bad_lines"
BINS=$(awk '$1=="release" && NF==2 {print $2}' scripts/release-assets.txt | xargs)
SIGNED_EXTRA=$(awk '$1=="sign" && NF==2 {print $2}' scripts/release-assets.txt | xargs)
MAINTAINER_FPR=777FE81F8CC077FD3D08055E852C2B3190F5B928    # SECURITY.md
ARM_WRAP="qemu-aarch64 -L /usr/aarch64-linux-gnu"

die()  { echo; echo "FAIL  $*" >&2; exit 1; }
ok()   { echo "  ok   $*"; }
step() { echo; echo "=== $* ==="; }
# A refusal before publishing: fatal in a real run; in a dry run listed, and the run goes on.
WOULD_REFUSE=()
refuse() {
    [ "$DRY" = 1 ] || die "$*"
    echo "  !!   WOULD REFUSE: $*" >&2
    WOULD_REFUSE+=("$(printf '%s' "$*" | head -1)")
}

[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?$ ]] \
    || die "usage: $0 vMAJOR.MINOR.PATCH [--dry-run|--verify-only]   (release-sign.yml refuses anything else)"
# A pre-release (decided 30.11.2026: v1.0.0-beta.N, then -rc.N, then v1.0.0): published as a GitHub pre-release, NEVER
# "latest", so /releases/latest/ and the Windows app's updater stay on the last full release. Only -beta.N and -rc.N:
# those are the suffixes the app's updater orders (tools/win-gui/appupdate.py version_key); any other is refused.
PRE=0
if [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+-(beta|rc)\.[0-9]+$ ]]; then PRE=1
elif [[ "$TAG" == *-* ]]; then die "$TAG: a pre-release tag is vX.Y.Z-beta.N or vX.Y.Z-rc.N (the app's updater orders no other suffix)"
fi
[ "$(echo $BINS | wc -w)" -ge 10 ] || die "scripts/release-assets.txt lists only $(echo $BINS | wc -w) release asset(s)"
command -v gh >/dev/null || die "gh is required"
command -v python3 >/dev/null || die "python3 is required"

# The engine release's published images (written at the Stage 4 freeze): "<name> <network> <image id> <key pin>".
ENGINE_RECORDS=reproduce/engine-release.tsv
ENGINE_CANON=$(awk '$1=="core" && $2=="mainnet" {print $3}' "$ENGINE_RECORDS" 2>/dev/null)
ENGINE_PIN=$(awk '$1=="core" && $2=="mainnet" {print $4}' "$ENGINE_RECORDS" 2>/dev/null)
HEAD_SHA=$(git rev-parse HEAD)
echo "releasing $TAG at ${HEAD_SHA:0:12}, core image ${ENGINE_CANON:-NONE}"
[ "$DRY" = 1 ] && echo "(DRY RUN — steps 1-4b for real; nothing is tagged or published)"

api_assets() {   # the release's assets as "<name> <size>", from the API (gh 2.4 has no `gh release view --json`)
    gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq '.assets[] | "\(.name) \(.size)"'
}

if [ "$VERIFY_ONLY" = 1 ]; then
    echo "(VERIFY ONLY — steps 1-5 skipped; $TAG must already be tagged and published)"
    gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .tag_name >/dev/null 2>&1 \
        || die "$TAG is not published — --verify-only resumes an existing release, it does not create one"
    # the records and the fixture below are read from this checkout: it must be the tagged commit
    REL=$(git ls-remote origin "refs/tags/$TAG^{}" | cut -c1-40)
    [ -n "$REL" ] || REL=$(git ls-remote origin "refs/tags/$TAG" | cut -c1-40)
    [ "$REL" = "$HEAD_SHA" ] || die "$TAG is ${REL:0:12} on origin; check it out first (this checkout is ${HEAD_SHA:0:12})"
fi

if [ "$VERIFY_ONLY" = 0 ]; then

# ---- 1. preflight ------------------------------------------------------------------------------
# All of these are cheap and all of them have bitten. Do them before an hour of builds, not after.
step "1. preflight"

if [ -z "$(git status --porcelain)" ]; then ok "working tree clean"
else refuse "working tree is dirty — commit or stash first.
       The container builds read this tree, so uncommitted changes end up in a binary with nothing recording it."; fi

git fetch -q origin main 2>/dev/null || refuse "cannot fetch origin/main — the remote is needed to confirm HEAD is main and the tag is free"
if [ "$(git rev-parse origin/main 2>/dev/null)" = "$HEAD_SHA" ]; then ok "HEAD == origin/main (${HEAD_SHA:0:12})"
else refuse "HEAD (${HEAD_SHA:0:12}) is not origin/main ($(git rev-parse --short origin/main 2>/dev/null)).
       Release from main: release-sign.yml refuses a commit main never had, and the CI results are main's."; fi

# The release tag is NEVER moved. Outcomes: free (cut it); a resumable re-run (the tag is already THIS
# commit, locally and on origin, and no release is published yet — a prior run died after the push, see
# step 5); or refuse. A remote probe that ERRORS (ls-remote exit != 0) must not read as "absent": the old
# `ls-remote --exit-code` returned 128 on a network/auth drop, which the else-branch took as "tag is free".
LOCAL_TAG=$(git rev-parse -q --verify "refs/tags/$TAG^{commit}" 2>/dev/null || true)
REMOTE_LS=$(git ls-remote origin "refs/tags/$TAG" "refs/tags/$TAG^{}" 2>/dev/null) \
    || refuse "cannot reach origin to check tag $TAG — refusing rather than assume it is free"
REMOTE_TAG=$(printf '%s\n' "$REMOTE_LS" | awk '/\^\{\}$/{print $1; f=1} END{if(!f) exit 1}') \
    || REMOTE_TAG=$(printf '%s\n' "$REMOTE_LS" | awk 'NR==1{print $1}')
if [ -z "$LOCAL_TAG" ] && [ -z "$REMOTE_TAG" ]; then
    ok "tag $TAG is free"
elif { [ -z "$LOCAL_TAG" ] || [ "$LOCAL_TAG" = "$HEAD_SHA" ]; } \
    && { [ -z "$REMOTE_TAG" ] || [ "$REMOTE_TAG" = "$HEAD_SHA" ]; } \
    && ! gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .id >/dev/null 2>&1; then
    ok "tag $TAG is already ${HEAD_SHA:0:12} and no release is published: a resumable re-run"
else
    refuse "tag $TAG already exists (local ${LOCAL_TAG:0:12} / remote ${REMOTE_TAG:0:12}): a tag is never moved; pick the next version"
fi

if ./scripts/check-versions.sh >/dev/null 2>&1; then ok "check-versions"
else ./scripts/check-versions.sh | tail -5; refuse "check-versions failed"; fi

# The documented current release must already be THIS release. check-versions accepts a doc AHEAD of the newest tag
# (a release in preparation) and only fails one BEHIND it, so before the tag exists a doc still naming the previous
# release passes, and the tag then turns main red (21.12.2026: v1.0.2 shipped with OPERATIONS.md saying v1.0.1).
CLAIMED=$(grep -ohE 'current release is \*\*v[0-9]+\.[0-9]+\.[0-9]+(-(beta|rc)\.[0-9]+)?\*\*' docs/OPERATIONS.md 2>/dev/null \
          | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+(-(beta|rc)\.[0-9]+)?' | head -1)
if [ "$CLAIMED" = "$TAG" ]; then ok "docs/OPERATIONS.md names $TAG as the current release"
else
    refuse "docs/OPERATIONS.md says the current release is ${CLAIMED:-(no such line)}, not $TAG.
       Update its 'current release is **$TAG**' line (and CHANGELOG.md) in a PR to main first: the tag would turn main red."
fi

# The CI gate (scripts/release-ci-gate.sh): every required job passed on THIS commit; release-sign.yml applies it again.
GATE=$(./scripts/release-ci-gate.sh "$HEAD_SHA" "$REPO_SLUG")
case $? in 0) ok "$GATE" ;; *) refuse "$GATE" ;; esac

for t in docker node git curl gpg qemu-aarch64; do
    command -v "$t" >/dev/null || refuse "$t is required (docker: the pinned builds; node: the WASM verifier; gpg: step 7; qemu-aarch64: step 7b runs the aarch64 verifier)"
done
[ -e /usr/aarch64-linux-gnu/lib/ld-linux-aarch64.so.1 ] \
    || refuse "no aarch64 loader at /usr/aarch64-linux-gnu (apt install libc6-arm64-cross): step 7b runs the aarch64 verifier under qemu"
# the verifier also links libgcc_s (found 01.12.2026 on hazync-coord: "libgcc_s.so.1: cannot open shared object file")
[ -e /usr/aarch64-linux-gnu/lib/libgcc_s.so.1 ] \
    || refuse "no aarch64 libgcc_s at /usr/aarch64-linux-gnu (apt install libgcc-s1-arm64-cross): the aarch64 verifier links it"
# Step 7 is fatal unless the manifest is a GOOD signature by this key; without the key here it could check nothing.
if gpg --batch --with-colons --list-keys "$MAINTAINER_FPR" 2>/dev/null | grep -q "^fpr:.*:$MAINTAINER_FPR:"; then
    ok "the maintainer key $MAINTAINER_FPR is in this keyring"
else
    refuse "the maintainer key $MAINTAINER_FPR is not in this keyring: step 7 could not check the signature.
       Import it as SECURITY.md says (curl -s https://github.com/defenwycke.gpg | gpg --import) and compare the fingerprint"
fi
FREE_GB=$(df -BG --output=avail . | tail -1 | tr -dc '0-9')
if [ "${FREE_GB:-0}" -ge 25 ]; then ok "disk ${FREE_GB}GB free (>=25)"
else refuse "only ${FREE_GB}GB free; the CUDA hzengine build needs 25GB. Reclaim first: docker system prune -af"; fi

if [[ "$ENGINE_CANON" =~ ^[0-9a-f]{64}$ && "$ENGINE_PIN" =~ ^[0-9a-f]{64}$ ]]; then
    ok "core mainnet record: image ${ENGINE_CANON:0:12}, key pin ${ENGINE_PIN:0:12}"
else
    refuse "$ENGINE_RECORDS has no core mainnet record: no engine image is published yet (Stage 4, the freeze).
       Nothing can be released before it (engine/RELEASE_TOOLING.md)."
fi
# Steps 4, 7b and 8 verify a real proof BY the published image with the verifier given nothing (no --image, no key).
FX=swiftsync-verify/tests/data/engine200
if [ "$(cat "$FX/image_id" 2>/dev/null)" = "$ENGINE_CANON" ] && [ "$(cut -c1-64 "$FX/vk.sha256" 2>/dev/null)" = "$ENGINE_PIN" ]; then
    ok "$FX is a proof by the published core image"
else
    refuse "$FX is a proof by image $(cut -c1-12 "$FX/image_id" 2>/dev/null), not the published core image ${ENGINE_CANON:0:12}:
       re-make it from the published image (engine/RELEASE_PLAN.md, the published-image case)"
fi

# ---- 2. the Linux product host -------------------------------------------------------------------
# The engine's driver (prep, engine-export, the board's commands); no guest, no prover since CUTOVER C8.
step "2. the Linux product host (the engine driver; reproduce/host-release.sh, the recorded build)"
mkdir -p "$DIST"

# Built by reproduce/host-release.sh (30.11.2026): `git archive` of this commit at fixed paths in the pinned
# reproduce/host.Dockerfile, an empty cargo home and target, the smoke test with no network, the glibc floor. Its bytes
# must be this commit's reproduce/host.expected (CI's host-reproducible rebuilds and compares). That record replaces the
# old provenance stamps (.built-from, .clean-build): a staged host that is the record's bytes is what this commit
# builds, whatever built it; any other is rebuilt.
asset=hazync-host-x86_64-linux-gnu
rm -f "$DIST/.built-from-$asset" "$DIST/.clean-build-$asset"
if [ -f "$DIST/$asset" ] && ./scripts/check-host-expected.sh "$DIST/$asset" >/dev/null 2>&1; then
    ok "$asset is already reproduce/host.expected's bytes: skipping rebuild"
else
    echo "  building the product host (CPU) in reproduce/host.Dockerfile…"
    HB="$DIST/.host"
    if ./reproduce/host-release.sh --out "$HB" >/dev/null \
       && [ "$(sed -n 's/^commit //p' "$HB/HOST_BUILD" 2>/dev/null)" = "$HEAD_SHA" ] \
       && (cd "$HB" && sha256sum -c --quiet SHA256SUMS); then
        if ./scripts/check-host-expected.sh "$HB/$asset"; then
            install -m 0755 "$HB/$asset" "$DIST/.$asset.tmp.$$" && mv -f "$DIST/.$asset.tmp.$$" "$DIST/$asset"
            ok "$asset built: reproduce/host.expected's bytes"
        else
            refuse "$asset: the build is not reproduce/host.expected's (not reproducible, or the record is stale)"
        fi
    else
        refuse "the product host build failed (reproduce/host-release.sh: the build, its smoke test or the glibc floor)"
    fi
fi
[ ! -f "$DIST/$asset" ] || ./scripts/check-glibc-floor.sh "$DIST/$asset" >/dev/null || refuse "$asset needs a newer glibc than 2.34"

step "2b. the Windows zips, from CI runs of this commit (scripts/windows-host.sh, scripts/windows-engine.sh)"
# Not built here: they need MSVC and the Windows CUDA toolkit. Each is fetched only from a run that meets its script's
# rules (this commit, success, the release inputs / a RELEASE BUILD, the artifact's digest) and kept beside its run's
# record; current = it still checks against that record for this commit.
for w in $BINS; do
    case "$w" in
        hazync-host-x86_64-windows-cpu.zip) s=scripts/windows-host.sh ;;
        hazync-engine-x86_64-windows-*.zip) s=scripts/windows-engine.sh ;;
        *windows*) refuse "$w: no fetch route for this Windows asset"; continue ;;
        *) continue ;;
    esac
    if "$s" check "$DIST/$w" "$HEAD_SHA" >/dev/null 2>&1; then
        ok "$w already fetched for this commit (run $(cut -d' ' -f1 "$DIST/.$w.run"))"
    elif "$s" fetch "$HEAD_SHA" "$DIST/$w"; then
        :
    else
        rm -f "$DIST/$w"
        refuse "could not obtain $w for ${HEAD_SHA:0:12} (above)"
    fi
done

step "3. package everything else (scripts/package-release.sh)"
# It stages hzengine (CPU, CUDA), the verifier and zAPP CLIs, every wasm module and glue, the key tarballs, the worker
# and the scripts, each built in its pinned container and checked against its record as it is staged. A "skipping"
# line means an asset was not made here: refused (it would be missing at step 4 anyway; this says why).
PKG_ERR=$( { env TAG="$TAG" OUT="$(realpath -m "$DIST")" ./scripts/package-release.sh >/dev/null; } 2>&1 ); pkg_rc=$?
[ -n "$PKG_ERR" ] && printf '%s\n' "$PKG_ERR" | sed 's/^/       /' >&2
if [ "$pkg_rc" != 0 ]; then refuse "package-release failed"
elif printf '%s\n' "$PKG_ERR" | grep -q '^! skipping'; then
    refuse "package-release skipped: $(printf '%s\n' "$PKG_ERR" | sed -n 's/^! skipping \([^ ]*\).*/\1/p' | xargs)"
else ok "packaged"; fi

# ---- 4. gate -----------------------------------------------------------------------------------
# The last point at which a wrong artifact is free to fix. After this it is public and signed.
step "4. every staged asset is its record, and the verifiers work"
missing=""
for b in $BINS; do [ -s "$DIST/$b" ] || missing="$missing $b"; done
[ -z "$missing" ] || refuse "missing or empty in $DIST:$missing"
# EXACTLY the release set, nothing else: dist/ is not cleaned between releases. A stray file is either a stale artifact
# or an asset the list forgot.
extra=""
for f in "$DIST"/*; do
    [ -f "$f" ] || continue
    case " $BINS " in *" $(basename "$f") "*) ;; *) extra="$extra $(basename "$f")";; esac
done
if [ -z "$extra" ]; then ok "$DIST holds no file outside the $(echo $BINS | wc -w) release assets"
else refuse "$DIST holds files that are not release assets:$extra
       Move them out (or add them to scripts/release-assets.txt if they should ship)."; fi
# every staged asset against its record (an asset with no record rule is refused)
if python3 scripts/release_records.py --dist "$DIST" --commit "$HEAD_SHA" --tag "$TAG"; then :
else refuse "a staged asset is not its record (above) — do NOT publish"; fi

# An embedded id says which image a verifier is pinned to, not that it works: run the staged verifiers (CLI, WASM
# through its glue, the host's verify-any) on a real proof and on tampered ones.
./scripts/check-release-verifiers.sh "$DIST" || refuse "a staged verifier accepted a bad proof or refused a real one — do NOT publish"
# ...and the CLI as a reader runs it: no image, no key given; it must name the published image and key by itself.
./scripts/check-release-verifiers.sh --published "$DIST/hazync-verify-x86_64-linux-gnu" \
    || refuse "the staged verifier does not verify a proof by the published image under its key, unprompted"

echo "  staged assets (sha256):"
for b in $BINS; do [ -f "$DIST/$b" ] && printf '    %s  %s\n' "$(sha256sum "$DIST/$b" | cut -c1-64)" "$b"; done

# ---- 4b. the real-GPU gate ---------------------------------------------------------------------
# ⛔ v0.26.1 AND v0.27.0 PUBLISHED A LINUX CUDA HOST THAT SEGFAULTED ON ITS FIRST GPU STEP (20.11.2026), with every
# check above green: this box has no GPU, so they all read BYTES. Nothing here ever ran a kernel. So publishing now
# needs evidence from real cards, for the EXACT staged binaries (by sha256), in $DIST:
#   .gpu-gate-linux-cuda.json    scripts/release-gpu-gate.sh run, from the maintainer's laptop (the RunPod key is
#                                there, not here): a pre-Blackwell and a Blackwell card prove the gate entries (a
#                                block, the header chain) with THIS hzengine and THESE key tarballs, and THESE
#                                verifiers accept every proof and refuse a tampered one.
#   .gpu-gate-windows-cuda.json  scripts/release-gpu-gate.sh record-windows, after the documented block-170 prove
#                                with THIS zip's hzengine.exe on a real card (CI has no GPU).
# Rebuilding either prover changes its sha256 and voids its marker. Resumable: run the gate, then re-run this
# command; the build, fetch and package steps find their work done.
step "4b. real-GPU gate: the staged CUDA provers proved real blocks on real cards"
# The engine's CUDA prover (hzengine) and the core record's image id (engine/RELEASE_TOOLING.md).
ECU="$DIST/hazync-engine-x86_64-linux-gnu-cuda"
_cu_sha=$(sha256sum "$ECU" | cut -c1-64)
# A -beta.N tag only (decided 01.12.2026): the Windows CUDA prover may ship untested on a real card, said aloud by the
# check and in the notes; -rc.N and final tags need both markers.
BETA_WIN=(); [[ "$TAG" =~ -beta\.[0-9]+$ ]] && BETA_WIN=(--beta-no-windows)
if python3 scripts/release_gpu_gate.py check --dist "$DIST" --image "$ENGINE_CANON" --commit "$HEAD_SHA" "${BETA_WIN[@]}"; then
    :
elif [ "$DRY" = 1 ]; then
    echo "  !    (dry run) the publish step would REFUSE here until the gate has run for these exact files"
    WOULD_REFUSE+=("no real-GPU evidence for the staged CUDA provers (step 4b)")
else
    die "no real-GPU evidence for the staged CUDA provers -- do NOT publish. From the maintainer's laptop:
         scripts/release-gpu-gate.sh run --source <this box>:$(realpath -m "$DIST") --host-sha256 $_cu_sha
       (from a checkout of THIS commit), and for Windows scripts/release-gpu-gate-windows.ps1 with the staged zip's
       hzengine.exe on a real card, then scripts/release-gpu-gate.sh record-windows ...
       (docs/BUILD_AND_RELEASE.md, \"The real-GPU gate\"). Then re-run: ./scripts/release.sh $TAG"
fi


if [ "$DRY" = 1 ]; then echo; [ "${#WOULD_REFUSE[@]}" = 0 ] && echo "DRY RUN COMPLETE — steps 1-4b pass for $TAG; nothing was tagged or published." && exit 0; echo "DRY RUN COMPLETE — $TAG would be REFUSED (${#WOULD_REFUSE[@]}): nothing was tagged or published:"; printf '  - %s\n' "${WOULD_REFUSE[@]}"; exit 1; fi

# ---- 5. publish --------------------------------------------------------------------------------
# ⚠ ORDER IS LOAD-BEARING: release-sign.yml signs whatever is attached WHEN THE RELEASE IS PUBLISHED
# and will not pick up anything added afterwards. All assets go up in the create call.
step "5. tag and publish"
NOTES="${NOTES:-}"
[ -n "$NOTES" ] && [ -f "$NOTES" ] || die "set NOTES=<file> to your release notes (a release without
       written notes is not worth cutting — say what moved and what it cost)"

git rev-parse -q --verify "refs/tags/$TAG" >/dev/null \
    || git tag -a "$TAG" "$HEAD_SHA" -m "$TAG" || die "could not create tag"
[ "$(git rev-parse "refs/tags/$TAG^{commit}")" = "$HEAD_SHA" ] || die "the local tag $TAG is not ${HEAD_SHA:0:12}: delete the LOCAL tag (never a pushed one) and re-run"
# Push only if origin has no such tag; if it already has one, it MUST be this commit (a resumed run) —
# never skip the push on a remote tag at a different commit (that published HEAD's assets on the wrong tag).
RLS=$(git ls-remote origin "refs/tags/$TAG" "refs/tags/$TAG^{}" 2>/dev/null) || die "cannot reach origin to check the remote tag before pushing"
RSHA=$(printf '%s\n' "$RLS" | awk '/\^\{\}$/{print $1; f=1} END{if(!f) exit 1}') || RSHA=$(printf '%s\n' "$RLS" | awk 'NR==1{print $1}')
if [ -z "$RSHA" ]; then
    git push origin "refs/tags/$TAG" || die "could not push tag"
elif [ "$RSHA" != "$HEAD_SHA" ]; then
    die "origin already has tag $TAG at ${RSHA:0:12}, not ${HEAD_SHA:0:12}: a tag is never moved; pick the next version"
fi
ok "tag $TAG pushed (origin $TAG = ${HEAD_SHA:0:12})"

if ! gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .id >/dev/null 2>&1; then
    echo "  uploading $(echo $BINS | wc -w) assets (slow links take a while)…"
    # shellcheck disable=SC2086  # BINS: plain asset names
    # Fable rc.1 review (F5): EVERY release is created as a pre-release, so GitHub never auto-points `latest` at it while
    # its assets are still UNSIGNED. A non-prerelease release becomes 'latest' the instant it is published —
    # minutes before release-sign.yml runs — which would leave /releases/latest on unsigned binaries. A full release is
    # promoted to a non-prerelease AND latest at step 8, only after step 7 confirmed a GOOD signature; a -beta.N / -rc.N
    # stays a pre-release.
    PREFLAG=(--prerelease)   # F5: unconditional — every release is created as a pre-release, promoted (if full) at step 8
    ( cd "$DIST" && gh release create "$TAG" --title "$TAG" "${PREFLAG[@]}" --notes-file "$(cd - >/dev/null; realpath "$NOTES")" $BINS ) \
        || die "release create failed. The tag exists, so fix and re-run: this step is resumable."
fi
# Read back what the release ACTUALLY carries: the exact set, each the size of the staged file. A
# create that uploads nothing, or some, must not be called published — that is how an empty release
# went out once, in another project, with every later check passing.
ASSETS=$(api_assets 2>/dev/null) || die "cannot read $TAG's assets back"
for b in $BINS; do
    got=$(printf '%s\n' "$ASSETS" | awk -v n="$b" '$1==n {print $2}')
    [ "$got" = "$(stat -c%s "$DIST/$b")" ] || die "the release carries '$b' at ${got:-no} bytes, staged $(stat -c%s "$DIST/$b")"
done
n_assets=$(printf '%s\n' "$ASSETS" | grep -c . || true)
[ "$n_assets" = "$(echo $BINS | wc -w)" ] || die "the release carries $n_assets assets, want exactly $(echo $BINS | wc -w):
$ASSETS"
ok "release published with exactly the $(echo $BINS | wc -w) staged assets, sizes matching"
# Every release is created as a pre-release (F5); read the flag back, as for everything else here. A full release is
# promoted to a non-prerelease and latest at step 8, only after its signature is confirmed good.
GOTPRE=$(gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .prerelease 2>/dev/null)
[ "$GOTPRE" = true ] || die "$TAG is published with prerelease=${GOTPRE:-unknown}, want true (every release is created as a pre-release):
          gh api -X PATCH repos/$REPO_SLUG/releases/\$(gh api repos/$REPO_SLUG/releases/tags/$TAG --jq .id) -F prerelease=true"
ok "prerelease=$GOTPRE$( [ "$PRE" = 0 ] && echo " (a full release — promoted to latest at step 8, after signing)")"

fi   # end of the build-and-publish half, skipped by --verify-only

# ---- 6. signing --------------------------------------------------------------------------------
# Everything below answers "what does a DOWNLOADER actually get", which is the only question that
# matters and the one that has been wrong before while every local check passed.

# Die at the one point where the release is HALF DONE — tag pushed, assets public, nothing signed — and say exactly how
# to finish it. ⛔ Never by moving the tag (Fable f3 #5): the sign job reads the tag's files when it runs and refuses a
# tag that moved since release-gate passed it, and the v* tag ruleset refuses the move.
recover_unsigned() {
    echo >&2
    echo "FAIL  Sign release did not succeed for $TAG ($1)" >&2
    echo "      The tag is pushed and the assets are PUBLIC, but they are not (all) signed." >&2
    echo "      Anyone downloading now gets unsigned binaries, so do not leave it here." >&2
    echo >&2
    echo "      Check whether this is us or GitHub:" >&2
    echo "          curl -s https://www.githubstatus.com/api/v2/summary.json | grep -o '\"Actions\"[^}]*'" >&2
    echo "      An outage cancelled this job twice for v0.18.2; it normally takes minutes (the installer build longer)." >&2
    echo >&2
    if [ -n "${SIGN_RUN:-}" ]; then
        echo "      Re-run the failed jobs of that run (the same tag; uploads use --clobber, a re-sign may not change a hash):" >&2
        echo "          gh run rerun $SIGN_RUN --failed && gh run watch $SIGN_RUN" >&2
    fi
    echo "      Or dispatch the signing workflow for this tag (it reads the tag; it never moves it):" >&2
    echo "          gh workflow run release-sign.yml -f tag=$TAG" >&2
    echo "      and name that run when resuming:  SIGN_RUN=<its id> ./scripts/release.sh $TAG --verify-only" >&2
    echo >&2
    echo "      Meanwhile, keep 'latest' pointing at the last SIGNED release:" >&2
    echo "          gh api -X PATCH repos/$REPO_SLUG/releases/\$(gh api repos/$REPO_SLUG/releases/tags/$TAG --jq .id) -F prerelease=true" >&2
    echo "      (\`gh release edit --prerelease\` silently does nothing here — use the API and re-read.)" >&2
    echo >&2
    echo "      Then re-verify from step 6 onward:  ./scripts/release.sh $TAG --verify-only" >&2
    exit 1
}

step "6. wait for signing"
# THIS TAG's run: a release-triggered run carries the tag as its head_branch. `[0]` of "Sign release" once matched the
# PREVIOUS release's long-finished run (v0.18.1 declared signed while its own run was queued). A missing run is NOT
# success: keep waiting. SIGN_RUN=<id> names a run (a dispatched re-sign, whose head_branch is main, not the tag).
# Through `gh api` (the release box's gh 2.4 has no `gh run list --json`).
SIGNED=0
if [ -n "${SIGN_RUN:-}" ]; then
    [[ "$SIGN_RUN" =~ ^[0-9]+$ ]] || die "SIGN_RUN must be a run id"
    R=$(gh api "repos/$REPO_SLUG/actions/runs/$SIGN_RUN" --jq '"\(.path)|\(.status)|\(.conclusion)"' 2>/dev/null)
    case "$R" in
        .github/workflows/release-sign.yml*\|completed\|success) ok "Sign release run $SIGN_RUN completed"; SIGNED=1 ;;
        *) recover_unsigned "run $SIGN_RUN: ${R:-unreadable}" ;;
    esac
fi
SIGN_RUN="${SIGN_RUN:-}"
for _ in $(seq 1 80); do
    [ "$SIGNED" = 1 ] && break
    R=$(gh api "repos/$REPO_SLUG/actions/workflows/release-sign.yml/runs?per_page=30" \
        --jq "[.workflow_runs[]|select(.head_branch==\"$TAG\")][0]|\"\(.status)|\(.conclusion)|\(.id)\"" 2>/dev/null)
    S="${R%|*}"; [ -n "$R" ] && [ "${R##*|}" != null ] && SIGN_RUN="${R##*|}"
    case "$S" in
        completed\|success) ok "Sign release completed for $TAG (run $SIGN_RUN)"; SIGNED=1; break;;
        completed\|*) recover_unsigned "$S";;
        *) ;;                # not created yet, queued, waiting for the release environment's approval, running
    esac
    sleep 30
done
# Falling out of the loop is NOT success.
[ "$SIGNED" = 1 ] || recover_unsigned "timed out waiting (40 min; the sign job waits for the release environment's approval)"

step "7. the signed manifest covers every asset, names this release, and is the maintainer's"
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
M="$W/SHA256SUMS.txt"; A="$W/SHA256SUMS.txt.asc"
curl -fsSL -o "$M" "https://github.com/$REPO_SLUG/releases/download/$TAG/SHA256SUMS.txt" || die "SHA256SUMS.txt did not download"
curl -fsSL -o "$A" "https://github.com/$REPO_SLUG/releases/download/$TAG/SHA256SUMS.txt.asc" || die "SHA256SUMS.txt.asc did not download"
# The signature first: nothing below may trust the manifest before it. Fatal unless GOOD by the pinned key; a key not in
# this keyring (only reachable by --verify-only: step 1 requires it) is said and nothing is claimed.
./scripts/release-gpg-check.sh "$A" "$M" "$MAINTAINER_FPR"
case $? in
    0) ok "PGP: a good signature by $MAINTAINER_FPR" ;;
    3) echo "  !!   PGP NOT VERIFIED HERE: the maintainer key is not in this keyring. Import it (SECURITY.md) and re-run" >&2
       echo "  !!   ./scripts/release.sh $TAG --verify-only before announcing anything." >&2
       GPG_UNCHECKED=1 ;;
    *) die "SHA256SUMS.txt.asc is NOT a good signature by the maintainer key $MAINTAINER_FPR (above)" ;;
esac
# The manifest names what it is for (release-sign.yml writes this line): this tag, this commit, the core image.
grep -qxF "# hazync $TAG commit $HEAD_SHA image $ENGINE_CANON" "$M" \
    || die "the manifest does not say '# hazync $TAG commit $HEAD_SHA image $ENGINE_CANON': $(grep -m1 '^# hazync' "$M")"
ok "the manifest names $TAG, ${HEAD_SHA:0:12} and image ${ENGINE_CANON:0:12}"
# A manifest covering only some artifacts is worse than none: it looks complete.
SIGNED_BINS=$(printf '%s\n' $SIGNED_EXTRA | grep -v '^SHA256SUMS' | xargs)
mhash() { awk -v n="$1" '$1 !~ /^#/ && ($2==n || $2=="*"n) {print $1}' "$M"; }
for b in $BINS $SIGNED_BINS; do
    [[ "$(mhash "$b")" =~ ^[0-9a-f]{64}$ ]] || die "$b is NOT in the signed manifest"
done
ok "manifest covers all $(echo $BINS $SIGNED_BINS | wc -w) assets"
# ...and signs the bytes that were staged and checked here, not merely their names. A --verify-only resume compares
# too when the staged files are still in $DIST; without them it says so loudly.
staged=0; absent=""
for b in $BINS; do
    if [ -f "$DIST/$b" ]; then
        [ "$(mhash "$b")" = "$(sha256sum "$DIST/$b" | cut -c1-64)" ] \
            || die "the manifest's sha256 for $b is not the staged file's ($DIST/$b): the release's $b was replaced after staging"
        staged=$((staged + 1))
    else
        [ "$VERIFY_ONLY" = 1 ] || die "$DIST/$b vanished after publishing"
        absent="$absent $b"
    fi
done
[ "$staged" = 0 ] || ok "manifest hashes equal the $staged staged file(s) in $DIST"
if [ -n "$absent" ]; then
    echo >&2
    echo "  !!   NOT COMPARED: no staged copy in $DIST of:$absent" >&2
    echo "  !!   The signed manifest's hashes for these were NOT checked against what this release staged. Compare them" >&2
    echo "  !!   by hand (DIST=<the staging dir>) before announcing the release." >&2
    echo >&2
fi
# The final release: EXACTLY scripts/release-assets.txt, every line, nothing more.
FINAL=$(api_assets 2>/dev/null | awk '{print $1}' | sort)
WANT=$(printf '%s\n' $BINS $SIGNED_EXTRA | sort)
[ "$FINAL" = "$WANT" ] || die "the release's assets are not exactly scripts/release-assets.txt:
       on the release: $(echo $FINAL)
       wanted:         $(echo $WANT)"
ok "release carries exactly the $(echo $WANT | wc -w) assets of scripts/release-assets.txt"

step "7b. the two assets CI added when signing: downloaded and tested"
# Nobody outside CI used to look at these bytes (Fable f3 #5): the manifest only named them.
C="$W/ci"; mkdir -p "$C"
for b in hazync-verify-aarch64 hazync-setup-x86_64-windows.exe; do
    curl -fsSL -o "$C/$b" "https://github.com/$REPO_SLUG/releases/download/$TAG/$b" || die "$b did not download"
    [ "$(sha256sum "$C/$b" | cut -c1-64)" = "$(mhash "$b")" ] || die "the downloaded $b is not the signed manifest's"
done
ok "both downloads are the signed manifest's bytes"
# the aarch64 verifier: the record CI rebuilds, and it works, under qemu, on the real proof and the published image
./scripts/check-verifiers-expected.sh "$C/hazync-verify-aarch64" || die "hazync-verify-aarch64 is not reproduce/verifiers.expected's"
chmod +x "$C/hazync-verify-aarch64"
CLI_WRAP="$ARM_WRAP" ./scripts/check-release-verifiers.sh --cli "$C/hazync-verify-aarch64" \
    || die "the released aarch64 verifier accepted a bad proof or refused a real one"
CLI_WRAP="$ARM_WRAP" ./scripts/check-release-verifiers.sh --published "$C/hazync-verify-aarch64" \
    || die "the released aarch64 verifier does not verify a proof by the published image under its key"
ok "hazync-verify-aarch64: its record, and it verifies (qemu)"
# the installer: compressed, so its contents cannot be read here; windows-installer.yml installed it, checked every
# installed part is the release's byte for byte, and recorded its sha256 in its artifact (hazync-setup-x86_64-windows,
# .exe.sha256). That record must be the signed one. INSTALLER_RUN=<id>: the run that BUILT the signed installer, when it
# is not the signing run (a re-sign keeps the installer the first signing attached).
python3 -c "import sys;b=open(sys.argv[1],'rb').read();sys.exit(0 if b[:2]==b'MZ' and b'Inno Setup' in b else 1)" "$C/hazync-setup-x86_64-windows.exe" \
    || die "hazync-setup-x86_64-windows.exe is not an Inno Setup executable"
IRUN="${INSTALLER_RUN:-$SIGN_RUN}"
[[ "$IRUN" =~ ^[0-9]+$ ]] || die "no run to read the installer's record from (SIGN_RUN / INSTALLER_RUN)"
aid=$(gh api "repos/$REPO_SLUG/actions/runs/$IRUN/artifacts" \
        --jq '[.artifacts[]|select(.name=="hazync-setup-x86_64-windows" and .expired==false)]|if length==1 then .[0].id else "" end' 2>/dev/null)
[[ "$aid" =~ ^[0-9]+$ ]] || die "run $IRUN has no single unexpired hazync-setup-x86_64-windows artifact (kept 30 days): cannot check the installer"
gh api "repos/$REPO_SLUG/actions/artifacts/$aid/zip" > "$C/inst.zip" || die "the installer artifact did not download"
rec=$(python3 -c "import sys,zipfile
z=zipfile.ZipFile(sys.argv[1]); print(z.read('hazync-setup-x86_64-windows.exe.sha256').decode().split()[0])" "$C/inst.zip" 2>/dev/null)
[ "$rec" = "$(mhash hazync-setup-x86_64-windows.exe)" ] \
    || die "the installer build (run $IRUN) recorded ${rec:-nothing}, the signed manifest has $(mhash hazync-setup-x86_64-windows.exe)"
ok "hazync-setup-x86_64-windows.exe: an Inno Setup executable, the hash its build (run $IRUN) recorded"

if [ "$PRE" = 1 ]; then
    step "8. a pre-release: NOT latest, and its own download link serves its verifier"
    GOTPRE=$(gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .prerelease 2>/dev/null)
    [ "$GOTPRE" = true ] || die "$TAG is not marked a pre-release (prerelease=${GOTPRE:-unknown})"
    GOT=$(gh api "repos/$REPO_SLUG/releases/latest" --jq .tag_name 2>/dev/null)
    [ -n "$GOT" ] && [ "$GOT" != "$TAG" ] || die "the latest pointer is '${GOT:-unreadable}': a pre-release must never be latest"
    ok "API: $TAG is a pre-release; /releases/latest stays on $GOT"
    V="$W/tag-verify"
    want=$(mhash hazync-verify-x86_64-linux-gnu)
    for i in $(seq 1 10); do
        curl -sL -H 'Cache-Control: no-cache' -o "$V" "https://github.com/$REPO_SLUG/releases/download/$TAG/hazync-verify-x86_64-linux-gnu"
        if [ "$(sha256sum "$V" | cut -c1-64)" = "$want" ]; then ok "CDN: /download/$TAG/ serves this release's verifier (${want:0:16})"; break; fi
        [ "$i" = 10 ] && die "after 10 tries /download/$TAG/ does not serve this release's verifier (${want:0:16})"
        echo "  (CDN not serving it yet; retrying in 30s)"; sleep 30
    done
    chmod +x "$V"
    ./scripts/check-release-verifiers.sh --cli "$V" || die "the verifier /download/$TAG/ serves fails on the real proof"
    ./scripts/check-release-verifiers.sh --published "$V" || die "the verifier /download/$TAG/ serves does not verify the published image"
    if [ "${GPG_UNCHECKED:-0}" = 1 ]; then
        echo; echo "NOT DONE — $TAG is published as a pre-release, but its signature was NOT checked here (step 7). Import the key and re-run --verify-only."
        exit 1
    fi
    echo; echo "DONE — $TAG is published as a PRE-RELEASE (not latest), signed by $MAINTAINER_FPR, verified."
    echo "https://github.com/$REPO_SLUG/releases/tag/$TAG"
    exit 0
fi

step "8. promote to a full release and latest — only now the signature is good, checked TWICE"
# Fable rc.1 review (F4): never move the `latest` pointer when step 7 could NOT confirm the signature here. Without the
# maintainer key, GPG_UNCHECKED=1 (reachable only by --verify-only; a fresh run requires the key at step 1). Leave the
# pointer where it is and stop — a downloader of `latest` must never get assets whose signature we did not verify.
if [ "${GPG_UNCHECKED:-0}" = 1 ]; then
    echo; echo "NOT DONE — $TAG is published (as a pre-release) and the sign job ran, but its signature was NOT checked"
    echo "here (step 7: the maintainer key is not in this keyring), so 'latest' was left untouched. Import the key"
    echo "(SECURITY.md) and re-run:  ./scripts/release.sh $TAG --verify-only"
    exit 1
fi
# Fable rc.1 review (F3): --verify-only must never move `latest` BACKWARDS. A fresh run just published $TAG, so it is
# the newest; but --verify-only can be pointed at ANY tagged release, and promoting an older one would drag `latest`
# back onto it. Refuse when the current latest is a different release published LATER than this one (published_at is
# ISO-8601 UTC, so it compares lexically).
if [ "$VERIFY_ONLY" = 1 ]; then
    CURLATEST=$(gh api "repos/$REPO_SLUG/releases/latest" --jq .tag_name 2>/dev/null || true)
    if [ -n "$CURLATEST" ] && [ "$CURLATEST" != "$TAG" ]; then
        TS_CUR=$(gh api "repos/$REPO_SLUG/releases/tags/$CURLATEST" --jq '.published_at // ""' 2>/dev/null)
        TS_TAG=$(gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq '.published_at // ""' 2>/dev/null)
        if [ -n "$TS_CUR" ] && [ -n "$TS_TAG" ] && [[ "$TS_CUR" > "$TS_TAG" ]]; then
            die "--verify-only would move 'latest' BACKWARDS from $CURLATEST (published $TS_CUR) to the older $TAG (published $TS_TAG): refusing.
       $TAG stays a pre-release. If it truly must become latest, demote $CURLATEST by hand first, having checked why."
        fi
    fi
fi
# Fable rc.1 review (F5): the release was created as a pre-release, so `latest` never pointed at its unsigned assets.
# Now that step 7 confirmed a GOOD signature, promote it to a full release AND latest in one call, then read BOTH back.
# Failure 1 (v0.15.0): a single PATCH published but left `latest` on the PREVIOUS tag — set it explicitly and re-read.
RID=$(gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .id)
gh api -X PATCH "repos/$REPO_SLUG/releases/$RID" -F prerelease=false -F make_latest=true >/dev/null 2>&1
GOTPRE=$(gh api "repos/$REPO_SLUG/releases/tags/$TAG" --jq .prerelease 2>/dev/null)
[ "$GOTPRE" = false ] || die "$TAG is still prerelease=${GOTPRE:-unknown} after promotion:
          gh api -X PATCH repos/$REPO_SLUG/releases/$RID -F prerelease=false -F make_latest=true"
GOT=$(gh api "repos/$REPO_SLUG/releases/latest" --jq .tag_name 2>/dev/null)
[ "$GOT" = "$TAG" ] || die "the latest pointer is '$GOT', not $TAG"
ok "API: $TAG is a full release and /releases/latest resolves to it"

# Failure 2 (v0.15.0): the CDN served the OLD binary for minutes AFTER the pointer was fixed. Its hash is the signal
# (a stale verifier is the same size), and then the served file is RUN on the real proof against the published image.
V="$W/latest-verify"
want=$(mhash hazync-verify-x86_64-linux-gnu)
for i in $(seq 1 10); do
    curl -sL -H 'Cache-Control: no-cache' -o "$V" "https://github.com/$REPO_SLUG/releases/latest/download/hazync-verify-x86_64-linux-gnu"
    if [ "$(sha256sum "$V" | cut -c1-64)" = "$want" ]; then ok "CDN: /latest/download/ serves this release's verifier (${want:0:16})"; break; fi
    [ "$i" = 10 ] && die "after 10 tries /latest/download/ still does not serve this release's verifier (${want:0:16})"
    echo "  (CDN still serving a stale copy; retrying in 30s — this took minutes on v0.15.0)"; sleep 30
done
chmod +x "$V"
./scripts/check-release-verifiers.sh --cli "$V" || die "the verifier /latest/download/ serves fails on the real proof"
./scripts/check-release-verifiers.sh --published "$V" || die "the verifier /latest/download/ serves does not verify the published image"

# (A missing signature was already fatal at the top of step 8 — F4 — so reaching here means it was GOOD.)
echo; echo "DONE — $TAG is published, signed by $MAINTAINER_FPR, verified, and latest."
echo "https://github.com/$REPO_SLUG/releases/tag/$TAG"
echo
echo "NOT done automatically:"
echo "  * repoint any running provers at this release's hzengine and keys — run-workers.sh only checks its image at"
echo "    STARTUP, so loops started before keep proving into rejections (#99)"
echo "  * ⛔ CUT OVER THE BROWSER VERIFIERS if a .wasm changed: serve this release's hazync-verify.wasm and .js (and each"
echo "    zAPP's) together, and update the pages' pinned sha256 of each module."
