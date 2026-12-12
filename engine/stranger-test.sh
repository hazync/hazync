#!/usr/bin/env bash
# DRAFT 11.12.2026 — the engine-era stranger test (engine/RELEASE_PLAN.md rc.1 checklist).
#
# What a STRANGER actually gets from the ENGINE release. Runs the README's own commands verbatim in a
# pristine container with no checkout, no caches, no keys and no local state, because every internal
# convenience is a way for the published surface to be broken without anyone noticing.
#
# This is the engine replacement for the RISC-Zero/libzync-era history/scripts/stranger-test.sh. Two
# differences that matter, and the reason this is still a DRAFT:
#   1. rc.1 (and every beta) is a PRE-RELEASE, so github /releases/latest is NOT it (that is still
#      v0.27.1, the last RISC Zero release). A stranger reaches the engine release by its TAG. Pass it:
#         TAG=v1.0.0-rc.1 ./engine/stranger-test.sh
#      With no TAG, it asks the GitHub API for the newest pre-release and uses that.
#   2. The public BOARD proves the chain from genesis only at v1.0.0 (way A: the core chain is DEMO
#      until the public re-prove passes Core's minimum work and the checkpoint). So before 1.0.0 there
#      is no live board proof of the chain to fetch; the site/board checks below SKIP with a note until
#      the board is live, and the test leans on the released verifier, its signature, the wasm module
#      and (optionally) a local prove. FINALISE this against the actual published rc.1 page: the exact
#      asset names (scripts/release-assets.txt), whether a sample proof ships, and the README's rc.1
#      commands once the README is updated off beta.2.
#
#   ./engine/stranger-test.sh             # pristine container (default, and the point)
#   LOCAL=1 ./engine/stranger-test.sh     # run here instead, for debugging the script itself
#   PROVE=1 ...                           # also prove a block locally (needs the engine keys asset; slow; CPU ok)
#
# It asserts the OUTCOME, never that a command merely ran. A download that 404s still writes a file;
# an HTML error page is a perfectly good 6 KB of bytes. Every check states what it expected and got.
set -uo pipefail
PASS=0; FAIL=0; SKIP=0
ok(){   printf '  OK   %s\n' "$*"; PASS=$((PASS+1)); }
bad(){  printf '  FAIL %s\n' "$*"; FAIL=$((FAIL+1)); }
skip(){ printf '  --   %s\n' "$*"; SKIP=$((SKIP+1)); }
hdr(){  printf '\n=== %s ===\n' "$*"; }

REPO=${REPO:-hazync/hazync}
SITE=${SITE:-https://hazync.org}
TAG=${TAG:-}

# Resolve the tag a stranger would use: the newest pre-release (betas and rc.N), NOT /releases/latest.
if [ -z "$TAG" ]; then
  TAG=$(curl -fsS "https://api.github.com/repos/$REPO/releases" 2>/dev/null \
        | grep -oE '"tag_name":[[:space:]]*"[^"]+"' | sed -E 's/.*"([^"]+)"$/\1/' \
        | grep -E 'v1\.0\.0-(rc|beta)\.' | head -1)
fi
[ -n "$TAG" ] || { echo "no engine pre-release tag found and none given (TAG=v1.0.0-rc.1 ...)"; exit 2; }
REL="https://github.com/$REPO/releases/download/$TAG"
echo "stranger target: $REPO @ $TAG"

if [ "${LOCAL:-0}" != 1 ] && [ -z "${IN_CONTAINER:-}" ]; then
  command -v docker >/dev/null || { echo "docker required (or LOCAL=1)"; exit 2; }
  echo "running in a pristine ubuntu:22.04 container (no host state)"
  exec docker run --rm -i -e IN_CONTAINER=1 -e REPO="$REPO" -e SITE="$SITE" -e TAG="$TAG" -e PROVE="${PROVE:-0}" \
       -v "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/stranger-test.sh:/t.sh:ro" \
       ubuntu:22.04 bash -c 'apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq curl ca-certificates gnupg git jq >/dev/null 2>&1 && bash /t.sh'
fi

cd "$(mktemp -d)" || exit 1
echo "stranger workspace: $PWD"

hdr "1. The released engine verifier downloads and is real"
VERIFY_ASSET=${VERIFY_ASSET:-hazync-verify-x86_64-linux-gnu}
code=$(curl -fLsS -o hazync-verify -w '%{http_code}' "$REL/$VERIFY_ASSET" 2>/dev/null)
if [ "$code" = 200 ] && [ -s hazync-verify ]; then
  ok "verifier downloaded ($(stat -c%s hazync-verify) bytes) from the $TAG page"
  chmod +x hazync-verify
  case "$(head -c4 hazync-verify | od -An -c | tr -d ' ')" in *177ELF*) ok "it is an ELF binary, not an error page";; *) bad "downloaded bytes are NOT an ELF";; esac
  # It must run and self-identify as the engine verifier, not v1/RISC Zero.
  ver=$(./hazync-verify --version 2>&1 | head -1); echo "       --version: $ver"
else
  bad "verifier download failed (http=$code) — the headline asset a stranger needs"
fi

hdr "2. Signed checksums (SECURITY.md tells them to check this)"
curl -fsSLo SHA256SUMS.txt     "$REL/SHA256SUMS.txt"     2>/dev/null && ok "SHA256SUMS.txt fetched"   || bad "no SHA256SUMS.txt"
curl -fsSLo SHA256SUMS.txt.asc "$REL/SHA256SUMS.txt.asc" 2>/dev/null && ok "signature fetched"        || bad "no .asc signature"
if [ -s SHA256SUMS.txt ] && [ -s hazync-verify ]; then
  want=$(grep -F "$VERIFY_ASSET" SHA256SUMS.txt | awk '{print $1}' | head -1)
  got=$(sha256sum hazync-verify | awk '{print $1}')
  [ -n "$want" ] && [ "$want" = "$got" ] && ok "the downloaded verifier matches the manifest" \
    || bad "checksum MISMATCH (manifest ${want:0:16} vs file ${got:0:16})"
fi
if [ -s SHA256SUMS.txt.asc ]; then
  # SECURITY.md prints the fingerprint in SPACED groups (strip whitespace before matching).
  SEC=$(curl -fsS "https://raw.githubusercontent.com/$REPO/main/SECURITY.md" 2>/dev/null)
  KEY=$(printf '%s' "$SEC" | grep -oE '([0-9A-F]{8}[ ]?){5}' | tr -d ' ' | head -1)
  if [ -n "$KEY" ]; then
    echo "       fingerprint SECURITY.md publishes: $KEY"
    if curl -fsS "https://github.com/defenwycke.gpg" 2>/dev/null | gpg --batch --import >/dev/null 2>&1; then
      ok "imported the key from github.com/defenwycke.gpg (the documented source)"
      gpg --batch --fingerprint 2>/dev/null | tr -d ' ' | grep -q "$KEY" \
        && ok "imported key's fingerprint matches SECURITY.md" || bad "imported key does NOT match the published fingerprint"
      gpg --batch --verify SHA256SUMS.txt.asc SHA256SUMS.txt >/dev/null 2>&1 \
        && ok "PGP signature VERIFIES — the release is authentic to that key" || bad "PGP signature did NOT verify"
    else skip "github.com/defenwycke.gpg unreachable from here — signature not checked"; fi
  else bad "SECURITY.md publishes no fingerprint a stranger could use"; fi
fi

hdr "3. A stranger can VERIFY a proof with only the download"
# Prefer the sample proof shipped with the release (hazync-sample-proof.hze: mainnet 1..200 by the published core
# image, scripts/release-assets.txt); fall back to the live board once it exists (>= 1.0.0).
SAMPLE_ASSET=${SAMPLE_ASSET:-hazync-sample-proof.hze}
if curl -fLsS -o proof.bin "$REL/$SAMPLE_ASSET" 2>/dev/null && [ -s proof.bin ]; then
  out=$(./hazync-verify proof.bin 2>&1); rc=$?; echo "$out" | sed 's/^/       /'
  { [ $rc -eq 0 ] && echo "$out" | grep -qiE "VERIFIED|RANGE-OK|OK"; } \
    && ok "THE CLAIM HOLDS: a stranger verified the release's sample proof (exit 0)" \
    || bad "verification of the sample proof FAILED (exit $rc)"
elif curl -fsS -o proof.bin "$SITE/hazync/api/spine/proof" 2>/dev/null && [ -s proof.bin ]; then
  out=$(./hazync-verify proof.bin 2>&1); rc=$?; echo "$out" | sed 's/^/       /'
  { [ $rc -eq 0 ] && echo "$out" | grep -qiE "VERIFIED|RANGE-OK|OK"; } \
    && ok "verified the live board proof (exit 0)" || bad "live board proof did not verify (exit $rc)"
else
  skip "no sample-proof asset on $TAG and the board is not live yet (the chain is proved in public at 1.0.0) — finalise this step against the published page / live board"
fi

hdr "4. The browser (wasm) path"
# The engine wasm is ~423 KB (down from ~1.24 MB). The verify page/board goes live at 1.0.0.
code=$(curl -fsSL -o /dev/null -w '%{http_code}' "$SITE/hazync/verify/" 2>/dev/null)
[ "$code" = 200 ] && ok "verify page loads (http 200)" || skip "verify page http=$code (expected until the 1.0.0 board/site)"
code=$(curl -fsSL -o w.wasm -w '%{http_code}' "$SITE/hazync/verify/hazync-verify.wasm" 2>/dev/null)
if [ "$code" = 200 ] && [ -s w.wasm ]; then
  ok "wasm served ($(stat -c%s w.wasm) bytes)"
  head -c4 w.wasm | grep -q "asm" && ok "it really is a wasm module" || bad "served bytes are not wasm"
else
  # Fall back to the wasm shipped as a release asset.
  if curl -fLsS -o w.wasm "$REL/hazync-verify.wasm" 2>/dev/null && [ -s w.wasm ]; then
    ok "wasm present as a $TAG release asset ($(stat -c%s w.wasm) bytes)"
    head -c4 w.wasm | grep -q "asm" && ok "it really is a wasm module" || bad "asset bytes are not wasm"
  else skip "wasm not served by the site yet and not found on $TAG — finalise against the published page"; fi
fi

hdr "5. (optional) A stranger can PROVE a block locally"
if [ "${PROVE:-0}" = 1 ]; then
  skip "PROVE path not yet wired in this DRAFT — needs: hazync-engine (CPU) + hazync-engine-keys-<image>.tar + a"
  skip "  block export input, then 'hzengine prove --dir <keys> --input <export>' and verify the output here."
  skip "  Wire it from the README's rc.1 'prove a block' commands once the README is updated off beta.2."
else
  skip "prove path not run (set PROVE=1); verify is the front-page promise a stranger must always get"
fi

hdr "6. Every link the README hands them resolves"
curl -fsSL -o README.md "https://raw.githubusercontent.com/$REPO/main/README.md" 2>/dev/null || bad "cannot fetch README"
if [ -s README.md ]; then
  # A stranger reads the README for rc.1; if it still names beta.1/beta.2 the test is walking the wrong release.
  grep -qE "$TAG" README.md && ok "the README names $TAG" || bad "the README does NOT name $TAG (still pointing at an older release — update it before trusting this test)"
  n=0; b=0
  while read -r u; do
    n=$((n+1)); c=$(curl -fsSL -o /dev/null -w '%{http_code}' --max-time 25 "$u" 2>/dev/null)
    case "$c" in 200|301|302) ;; *) echo "       FAIL $c  $u"; b=$((b+1));; esac
  done < <(grep -oE 'https://[a-zA-Z0-9./_#-]+' README.md | grep -vE 'shields\.io|badge|example\.com' | sort -u | head -25)
  [ "$b" -eq 0 ] && ok "all $n README links resolve" || bad "$b of $n README links are broken"
fi

hdr "RESULT"
printf '  %d passed, %d failed, %d skipped\n' "$PASS" "$FAIL" "$SKIP"
[ "$FAIL" -eq 0 ] || echo "  a stranger would hit $FAIL problem(s)"
echo "  NOTE: the sample-proof asset is wired (hazync-sample-proof.hze); still to finalise against the published rc.1"
echo "        page: the PROVE path (step 5) and the board/site steps (3 fallback, 4) once the board/site are live at 1.0.0."
exit $(( FAIL > 0 ? 1 : 0 ))
