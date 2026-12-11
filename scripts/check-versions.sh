#!/usr/bin/env bash
# Fail if the repo disagrees with itself about which guest id or which release is current.
#
# Every one of these checks exists because the corresponding drift actually happened:
#
#   1. A doc kept naming a superseded METHOD_ID as the current one after a re-baseline. The id lives in
#      six places (reproduce/METHOD_ID, PROVING, SECURITY, ROADMAP, the release notes, the web page) and
#      nothing tied them together, so a bump could land in some and not others.
#   2. A doc named a stale "current release" (PROVING said v0.9.1 after v0.10.0 shipped).
#   3. A release link had its href bumped but not its anchor text: .../tag/v0.10.0">v0.9.0</a>. Reads
#      correctly, links correctly, and tells the reader the wrong version.
#   4. A typo'd or invented id that matches neither the canonical id nor any documented predecessor.
#
# Run locally before pushing docs; CI runs it on every push.
set -uo pipefail

CANON_FILE=reproduce/METHOD_ID
fail=0
note() { printf '  %s\n' "$*"; }
bad()  { printf 'FAIL %s\n' "$*"; fail=1; }

[ -f "$CANON_FILE" ] || { echo "FAIL $CANON_FILE missing"; exit 1; }

# The canonical id is the single non-comment, non-blank line.
CANON=$(grep -vE '^\s*(#|$)' "$CANON_FILE" | tr -d '[:space:]')
case "$CANON" in
    [0-9a-f]*) [ ${#CANON} -eq 64 ] || { echo "FAIL canonical id is ${#CANON} chars, expected 64"; exit 1; } ;;
    *) echo "FAIL could not parse a canonical id from $CANON_FILE"; exit 1 ;;
esac
CANON8=${CANON:0:8}
echo "canonical METHOD_ID: $CANON  (short $CANON8)"

# Superseded ids are the documented lineage inside the comments — legitimate to mention historically.
KNOWN=$(grep -oE '\b[0-9a-f]{8}\b' "$CANON_FILE" | sort -u)

# The engine's published images and key pins (reproduce/engine-release.tsv, since v1.0.0-beta.1, 02.12.2026). Check 2
# accepts them as ids; they are NOT added to KNOWN, which checks 7 and 8 read as "superseded RISC Zero ids".
ENGINE_KNOWN=$(grep -vE '^\s*(#|$)' reproduce/engine-release.tsv 2>/dev/null | awk '{print substr($3,1,8); print substr($4,1,8)}' | sort -u)

# DATED HISTORICAL RECORDS are exempt from the currency checks (7 and 8), and the CORE design's rebaseline-id.sh
# (now history/scripts/) never rewrote them either. A dated record states what was true when it was written:
# an overnight log naming that night's container id, a release body naming the id it shipped. Demanding the
# canonical id there does not fix a reference, it falsifies the record — and demanding it is exactly how
# one got falsified: the b161735a re-baseline rewrote the id the 2026-08-03 overnight log had measured
# (now docs/history/OVERNIGHT_2026-08-03.md). Checks 2-6 still cover these files: an id that matches no
# lineage entry is a typo in any document, historical or not.
HISTORY_RE='^(history/|docs/history/|docs/RELEASE_NOTES_|CHANGELOG\.md$)'

# ── 1. the canonical id must appear in every doc that states it ────────────────────────────────────
# docs/ROADMAP.md was the third until 2026-09-14, when it became a historical record under docs/history/;
# README.md states the canonical id in its place.
# docs/OPERATIONS.md took over docs/PROVING.md's role on 2026-11-06 (G2 cleanup). A missing file is a FAILURE, not a
# skip: a check that passes on a file that is not there checks nothing.
# 2026-11-08: libzync replaced the CORE guest on main (#670). README.md and SECURITY.md state the PUBLISHED libzync
# mainnet image (reproduce/LIBZYNC_IDS) instead; docs/OPERATIONS.md still describes the CORE fleet and keeps
# reproduce/METHOD_ID's id until that re-baseline.
LZ_MAIN=$(grep -oE 'libzync-product mainnet METHOD_ID [0-9a-f]{64}' reproduce/LIBZYNC_IDS | grep -oE '[0-9a-f]{64}$')
[ ${#LZ_MAIN} -eq 64 ] || bad "reproduce/LIBZYNC_IDS has no 'libzync-product mainnet METHOD_ID <64 hex>' line"
# 02.12.2026 (v1.0.0-beta.1): the engine's images are published. README.md states the engine's core mainnet image
# (reproduce/engine-release.tsv) as the current program; reproduce/LIBZYNC_IDS and METHOD_ID stay RISC Zero's (the
# stopped board, docs/OPERATIONS.md, the deploy units of check 9) until the board moves to the engine at 1.0.0.
ENGINE_CORE=$(awk '$1 == "core" && $2 == "mainnet" {print $3}' reproduce/engine-release.tsv 2>/dev/null)
if [ ${#ENGINE_CORE} -ne 64 ]; then
    bad "reproduce/engine-release.tsv has no 'core mainnet <64 hex>' line"
elif grep -q "$ENGINE_CORE" README.md 2>/dev/null; then
    note "ok   README.md states the published engine core mainnet image ${ENGINE_CORE:0:8} (reproduce/engine-release.tsv)"
else
    bad "README.md never states the published engine core mainnet image ${ENGINE_CORE:0:8} (reproduce/engine-release.tsv)"
fi
f=SECURITY.md
if [ ! -f "$f" ]; then bad "$f is missing: it must state the published libzync id"
elif grep -q "${LZ_MAIN:-unset}" "$f"; then note "ok   $f states the published libzync mainnet id"
elif grep -q "reproduce/LIBZYNC_IDS" "$f"; then note "ok   $f points at reproduce/LIBZYNC_IDS"
else bad "$f names neither the libzync id nor reproduce/LIBZYNC_IDS"; fi
f=docs/OPERATIONS.md
{
    [ -f "$f" ] || { bad "$f is missing: it must state the canonical id"; }
    if grep -q "$CANON8" "$f"; then
        note "ok   $f references the canonical id"
    else
        bad "$f never mentions the canonical id $CANON8 — was it re-baselined without updating this doc?"
    fi
}

# ── 2. any token CLAIMED AS a guest id must be canonical or a documented predecessor ──────────────
# Scoped to lines that actually talk about the guest id. The repo is full of other 8-hex hashes — tip
# hashes, coin leaves, txids, commit shas — and an earlier, broader version of this check flagged all
# of them. Matching on the claim, not the shape, is what makes this signal instead of noise.
while IFS= read -r hit; do
    f=${hit%%:*}; rest=${hit#*:}; ln=${rest%%:*}; tok=${rest##*:}
    [ "$tok" = "$CANON8" ] && continue
    # an engine image id or key pin PUBLISHED by the engine release (reproduce/engine-release.tsv) is a real id of the
    # engine's own lineage, not reproduce/METHOD_ID's (RISC Zero's); docs that describe the released engine name them
    grep -qx "$tok" <<<"$ENGINE_KNOWN" && continue
    # a commit of this repo is not a guest id (a line on an image id often names the commit it was built at)
    git cat-file -e "$tok^{commit}" 2>/dev/null && continue
    if ! grep -qx "$tok" <<<"$KNOWN"; then
        bad "$f:$ln claims guest id '$tok', which is neither canonical nor listed in $CANON_FILE"
    fi
# experimental/ (and its retired parts under history/experimental/) is left out of this check only: it records libzync experiment images (their own lineage, pinned per
# experiment, not reproduce/METHOD_ID's), so their ids can never be in this list, by design. So are the engine's dated
# records, engine/results/ and engine/reviews/: OpenVM images built and measured on the way to the freeze, none of them
# RISC Zero's METHOD_ID (the engine's published ids come with the freeze: reproduce/engine-release.tsv, CUTOVER C8.5).
# A browser module's pinned-hash row (`| sha256 (this commit, ...) |` in each wasm README) holds module hashes and the
# commits that built them, never a guest id (its build note may mention image ids in passing).
done < <(git ls-files '*.md' | grep -vE '^(experimental|history/experimental|engine/results|engine/reviews)/' | while read -r f; do
             grep -nE 'METHOD_ID|image id|guest id|canonical id|Superseded' "$f" 2>/dev/null \
             | grep -vE '^[0-9]+:\| *sha256 \(this commit' \
             | while IFS= read -r line; do
                 n=${line%%:*}
                 grep -oE '`?\b[0-9a-f]{8}\b(…|\.\.\.)?`?|\b[0-9a-f]{64}\b' <<<"${line#*:}" \
                   | tr -d '`…' | sed 's/\.\.\.$//' | cut -c1-8 | sed "s|^|$f:$n:|"
               done
         done | sort -u)

# ── 3. release-link anchor text must match its own href ───────────────────────────────────────────
while IFS= read -r hit; do
    bad "$hit"
done < <(git ls-files '*.md' '*.html' | while read -r f; do
             grep -oE 'releases/tag/(v[0-9]+\.[0-9]+\.[0-9]+)"[^>]*>(v[0-9]+\.[0-9]+\.[0-9]+)<' "$f" 2>/dev/null \
             | while read -r m; do
                 href=$(sed -E 's|releases/tag/(v[^"]+)".*|\1|' <<<"$m")
                 text=$(sed -E 's|.*>(v[^<]+)<|\1|' <<<"$m")
                 [ "$href" = "$text" ] || echo "$f: release link points at $href but its text says $text"
               done
         done)

# ── 4. the documented "current release" must be the newest tag ────────────────────────────────────
# Skipped when tags are unavailable (shallow clone), rather than failing on missing data.
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && [ -n "$(git tag -l 'v*' 2>/dev/null)" ]; then
    # Pre-releases (v1.0.0-beta.N, -rc.N; scripts/release.sh) sort BEFORE their release: plain `sort -V` puts
    # v1.0.0 before v1.0.0-beta.1, so compare with the suffix's '-' as '~' (which sort -V orders first).
    vsort() { sed 's/-/~/' | sort -V | sed 's/~/-/'; }
    NEWEST=$(git tag -l 'v*' | vsort | tail -1)
    claimed=$(grep -ohE 'current release is \*\*(v[0-9]+\.[0-9]+\.[0-9]+(-(beta|rc)\.[0-9]+)?)\*\*' docs/OPERATIONS.md 2>/dev/null \
              | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+(-(beta|rc)\.[0-9]+)?' | head -1)
    if [ -n "$claimed" ]; then
        # AHEAD is legitimate; BEHIND is the bug. Requiring exact equality made the check fail in both
        # directions, so there was no way to stage a release: updating the doc first failed (doc ahead
        # of tag), and tagging first failed (doc behind tag). The only passing state was doc and tag
        # landing in the same push, which is not how a reviewable change works.
        #
        # A doc naming a version NEWER than the newest tag is a release in preparation. A doc naming an
        # OLDER one is finding #2 above — PROVING said v0.9.1 after v0.10.0 shipped — and still fails.
        newer=$(printf '%s\n%s\n' "$claimed" "$NEWEST" | vsort | tail -1)
        if [ "$claimed" = "$NEWEST" ]; then
            note "ok   docs/OPERATIONS.md current release ($claimed) == newest tag"
        elif [ "$newer" = "$claimed" ]; then
            note "ok   docs/OPERATIONS.md names $claimed, ahead of the newest tag $NEWEST (release in preparation)"
        else
            bad "docs/OPERATIONS.md says the current release is $claimed but the newest tag is $NEWEST — stale"
        fi
    else
        bad "docs/OPERATIONS.md has no 'current release is **vX.Y.Z**' line: nothing to check against $NEWEST"
    fi
else
    note "skip release-vs-tag check (no tags in this clone)"
fi

# ── 6. guest-dependent BINARIES must not be committed, and CI must verify the one it builds ───────
#
# This check used to grep a committed verifier/dist/hazync-verify-aarch64 for the canonical id, because
# that binary went stale at the be5e0528 re-baseline and shipped a verifier that rejected every current
# proof. The grep was right; keeping the binary in git was not (hazync#85). Refreshing it needs a cross
# toolchain no dev box has, so EVERY re-baseline stranded it — it went stale again at dfc9eeda.
#
# It is now built by the release workflow and attached as an asset. Which moves the risk rather than
# removing it, so this check moved too, and deliberately does NOT become "if the file exists": a check
# whose subject can vanish is a check that stops checking, and the file just vanished.
#
# Two assertions instead, neither of which can go quiet:
#   a) nothing executable is committed under verifier/dist/ — catches it being re-added
#   b) the release workflow still contains the embedded-id assertion — catches it being deleted
#
# Note the staleness is INVISIBLE to size: swapping one 64-hex literal for another is
# length-preserving, so a stale binary is byte-identical in size to a correct one.
found_bin=0
if [ -d verifier/dist ]; then
    while IFS= read -r b; do
        [ -n "$b" ] || continue
        bad "$b is a committed guest-dependent binary — build it in CI and attach it to the release (#85).
       Every re-baseline strands a committed binary, and its staleness is invisible to size."
        found_bin=1
    done < <(find verifier/dist -type f -exec sh -c 'file -b "$1" | grep -qi "ELF\|executable" && echo "$1"' _ {} \; 2>/dev/null)
fi
[ "$found_bin" = 0 ] && note "ok   no guest-dependent binary is committed under verifier/dist"

RELEASE_WF=.github/workflows/release-sign.yml
if [ -f "$RELEASE_WF" ]; then
    # Since the engine release (Fable f3 #5, 30.11.2026): the aarch64 job runs check-release-verifiers.sh --published,
    # which requires the tag's core image id and key pin in the binary AND a real proof verified against them.
    if grep -q "check-release-verifiers.sh --published ./hazync-verify-aarch64" "$RELEASE_WF"; then
        note "ok   the release workflow asserts the built verifier carries and verifies the published core image"
    else
        bad "$RELEASE_WF no longer asserts the built verifier embeds the canonical id — that assertion is
       the ONLY thing standing between a re-baseline and publishing a verifier for a retired guest."
    fi
else
    bad "$RELEASE_WF is missing — nothing builds or checks the published verifier"
fi

# ── 7. a superseded id must not appear inside a fenced CODE BLOCK ─────────────────────────────────
# Check 2 asks "is this token a real id?" and a documented predecessor passes — correctly, because
# prose legitimately discusses lineage ("supersedes 3f52baff"). What it cannot see is a stale id
# presented as CURRENT EVIDENCE.
#
# That happened: GOALS.md (now docs/history/) — the document that says "measured, not asserted" — carried a G1 evidence
# block showing `hazync-verify` output citing guest 3f52baff, two re-baselines after it was retired.
# It read as a live verification of the current system and was a transcript of a dead one. Nothing
# flagged it, because 3f52baff is a documented predecessor.
#
# A fenced block is a claim that something was RUN. So: inside one, the only guest id allowed is the
# canonical one. Prose is untouched — discuss history freely there. Measured across the repo when
# added: zero legitimate occurrences, so this is enforceable rather than aspirational.
while IFS= read -r hit; do
    [ -n "$hit" ] || continue
    f=${hit%%:*}; rest=${hit#*:}; ln=${rest%%:*}; tok=${rest##*:}
    bad "$f:$ln shows superseded id '$tok' inside a code block — evidence quoting a retired guest reads as current"
done < <(git ls-files '*.md' 2>/dev/null | grep -Ev "$HISTORY_RE" | while read -r f; do
             awk -v known="$KNOWN" -v canon="$CANON8" -v file="$f" '
                 /^[[:space:]]*```/ { infence = !infence; next }
                 infence {
                     while (match($0, /[0-9a-f]{8}/)) {
                         tok = substr($0, RSTART, 8); $0 = substr($0, RSTART + 8)
                         if (tok != canon && index(known, tok) > 0) print file ":" NR ":" tok
                     }
                 }' "$f"
         done)
[ "$fail" -eq 0 ] && note "ok   no superseded id is presented as evidence inside a code block"

# ── 8. a superseded id described as CURRENT, in prose ─────────────────────────────────────────────
#
# Check 7 only inspects fenced blocks, on the reasoning that prose should discuss history freely.
# That left a real gap: docs/PROVING.md (now docs/history/) carried "the CPU-only reproduce/Dockerfile attests the
# canonical id (`3f52baff`, the current guest)" through TWO re-baselines. Every gate passed — the id
# was outside a fence, and the file did mention the canonical id elsewhere, so checks 4 and 6 were
# satisfied. Found by an external auditor reading the page, which is the wrong way to find it.
#
# So: history is still free, but a retired id sitting next to a word that CLAIMS currency is not
# history. Narrow on purpose — "current|canonical|latest|now" within the same sentence — because a
# broader rule would flag the supersession chains that are supposed to name old ids.
prev_fail=$fail
while IFS= read -r hit; do
    [ -n "$hit" ] || continue
    f=${hit%%:*}; rest=${hit#*:}; ln=${rest%%:*}; tok=${rest##*:}
    bad "$f:$ln calls superseded id '$tok' current/canonical in prose — it is history, say so"
done < <(git ls-files '*.md' 2>/dev/null | grep -Ev "$HISTORY_RE" | while read -r f; do
             awk -v known="$KNOWN" -v canon="$CANON8" -v file="$f" '
                 function scan(s, n,   tok, hit) {
                     hit = 0
                     while (match(s, /[0-9a-f]{8}/)) {
                         tok = substr(s, RSTART, 8); s = substr(s, RSTART + 8); hit = 1
                         if (tok != canon && index(known, tok) > 0) print file ":" n ":" tok
                     }
                     return hit
                 }
                 /^[[:space:]]*```/ { infence = !infence; carry = 0; next }
                 infence { carry = 0; next }
                 {
                     was = carry; carry = 0
                     # A line that says "superseded" is self-labelling as history — "as of canonical id
                     # X (now superseded by Y)" is exactly the phrasing this repo should keep using, and
                     # flagging it would train people to delete the supersession chain to appease a gate.
                     if (/[Ss]upersed/) next
                     if (/[Cc]urrent|[Cc]anonical|[Ll]atest/) {
                         # THE CLAIM CAN WRAP. docs/ROADMAP.md said "The current canonical id is" at the
                         # end of one line and `4722cec8…` at the start of the next, four re-baselines
                         # after that id was retired, and a per-line rule never saw the two together. So a
                         # claim line naming no id, whose open sentence ENDS by introducing one ("... id
                         # is", "METHOD_ID:"), carries to the next line — up to that line'"'"'s first sentence
                         # break, no further. Any looser rule flags history on the line after an unrelated
                         # "currently" (docs/PROOF_DURABILITY.md, now in docs/history/, did exactly that when this was added).
                         if (!scan($0, NR) && /([Cc]urrent|[Cc]anonical|[Ll]atest)[^.;!?]*([Ii][Dd]|METHOD_ID|is|was|:)[`*]*[[:space:]]*$/) carry = 1
                     } else if (was) {
                         head = $0
                         if (match(head, /[.;!?]( |$)/)) head = substr(head, 1, RSTART)
                         scan(head, NR)
                     }
                 }' "$f"
         done)
[ "$fail" -eq "$prev_fail" ] && note "ok   no superseded id is described as current in prose"

# ── 9. the board's deploy units pin the published libzync image ───────────────────────────────────
# The check-spine and offsite units name the board's image (HAZYNC_METHOD_ID, --method-id), and the offsite copies
# file receipts under proofs-<that id's first 8>/, append-only. On 2026-11-12 the units on the box still named the
# image before the one the new hosts ran (SWITCH.md 4c, d); a release that moves the image must move these with it.
# GENESIS_TIP is a state digest, not an image id, so only these two spellings are read.
# ⚠ ZERO PINS FOUND IS A FAILURE, not a pass: a renamed directory or a changed spelling would otherwise make this
# check pass on nothing.
prev_fail=$fail
npins=0
for f in coordinator/deploy/libzync/*.service coordinator/deploy/watchdog/*.service; do
    [ -f "$f" ] || continue
    while read -r id; do
        [ -n "$id" ] || continue
        npins=$((npins + 1))
        [ "$id" = "${LZ_MAIN:-unset}" ] || bad "$f pins image ${id:0:8}, not the published libzync mainnet id ${LZ_MAIN:0:8} (reproduce/LIBZYNC_IDS)"
    done < <(grep -vE '^\s*#' "$f" | grep -oE '(HAZYNC_METHOD_ID=|--method-id )[0-9a-f]{64}' | grep -oE '[0-9a-f]{64}')
done
[ "$npins" -gt 0 ] || bad "no image pin (HAZYNC_METHOD_ID= / --method-id) found in coordinator/deploy/{libzync,watchdog}/*.service: the check read nothing"
[ "$fail" -eq "$prev_fail" ] && note "ok   the board's deploy units pin the published libzync mainnet id ${LZ_MAIN:0:8} ($npins pins)"

# ── 9b. the engine board's deploy units pin the published core mainnet image ─────────────────────────────────────
# The same check for coordinator/deploy/engine (check-spine's HAZYNC_METHOD_ID, the offsite units' --method-id, whose
# first 8 hex name the append-only bucket prefix), against reproduce/engine-release.tsv's `core mainnet` line.
prev_fail=$fail
ENG_CORE=$(awk '$1 == "core" && $2 == "mainnet" { print $3 }' reproduce/engine-release.tsv 2>/dev/null)
[ ${#ENG_CORE} -eq 64 ] || bad "reproduce/engine-release.tsv has no 'core mainnet <64 hex id> <pin>' line"
npins=0
for f in coordinator/deploy/engine/*.service; do
    [ -f "$f" ] || continue
    while read -r id; do
        [ -n "$id" ] || continue
        npins=$((npins + 1))
        [ "$id" = "${ENG_CORE:-unset}" ] || bad "$f pins image ${id:0:8}, not the published core mainnet id ${ENG_CORE:0:8} (reproduce/engine-release.tsv)"
    done < <(grep -vE '^\s*#' "$f" | grep -oE '(HAZYNC_METHOD_ID=|--method-id )[0-9a-f]{64}' | grep -oE '[0-9a-f]{64}')
done
[ "$npins" -gt 0 ] || bad "no image pin (HAZYNC_METHOD_ID= / --method-id) found in coordinator/deploy/engine/*.service: the check read nothing"
[ "$fail" -eq "$prev_fail" ] && note "ok   the engine board's deploy units pin the published core mainnet id ${ENG_CORE:0:8} ($npins pins)"

# ── 9c. the engine board installer's configs pin the published images and key pins ───────────────────────────────
# coordinator/deploy/engine/board-<network>.conf (install-board.sh): IMAGE and VK_PIN must be reproduce/engine-release.tsv's
# line for that network's core image (core mainnet / core-signet signet). The installer refuses a host or key that
# disagrees with the config, so a stale config would refuse the release's own artefacts on the day.
prev_fail=$fail
nconf=0
for f in coordinator/deploy/engine/board-*.conf; do
    [ -f "$f" ] || continue
    net=$(sed -n 's/^NETWORK=//p' "$f"); img=$(sed -n 's/^IMAGE=//p' "$f"); pin=$(sed -n 's/^VK_PIN=//p' "$f")
    case "$net" in mainnet) want=$(awk '$1 == "core" && $2 == "mainnet" { print $3, $4 }' reproduce/engine-release.tsv);;
                   signet) want=$(awk '$1 == "core-signet" && $2 == "signet" { print $3, $4 }' reproduce/engine-release.tsv);;
                   *) bad "$f: NETWORK=$net has no core image in reproduce/engine-release.tsv"; continue;; esac
    nconf=$((nconf + 1))
    [ "$img $pin" = "$want" ] || bad "$f pins image ${img:0:8} / key ${pin:0:8}, not reproduce/engine-release.tsv's $net core ${want:0:8} / ${want:65:8}"
done
[ "$nconf" -gt 0 ] || bad "no coordinator/deploy/engine/board-*.conf found: the check read nothing"
[ "$fail" -eq "$prev_fail" ] && note "ok   the engine board installer's configs pin the published core images ($nconf configs)"

if [ "$fail" -ne 0 ]; then
    echo
    echo "Version/id drift detected. If this was an intentional re-baseline, update reproduce/METHOD_ID"
    echo "FIRST (it is the source of truth), then the docs that state the current id and release."
    exit 1
fi
echo "versions consistent."
