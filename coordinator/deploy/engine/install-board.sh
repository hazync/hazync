#!/bin/bash
# install-board.sh: install (or update, or remove) the engine board on one box, from one config file. Idempotent: a
# second run with the same inputs changes nothing and restarts nothing. docs/ENGINE_BOARD_INSTALL.md is the runbook.
#
#   install-board.sh <board.conf> [--host <host>] [--host-lz <host_lz>] [--verify <hazync-verify>] [--keys <dir|tar.gz>]
#                    [--ref <git ref>] [--dry-run] [--start]
#   install-board.sh <board.conf> --remove        units and drop-ins of this board only; never a database, proof or store
#
# What it installs (board-mainnet.conf / board-signet.conf say which, for which network):
#   - the code: $OPT is a git checkout at --ref (deploy-coordinator.sh's rule: the checkout is the deployment); $OPT/bin
#     the coordinator's host (--host) and the release verifier (--verify); $OPT/keys the image's key dir (--keys).
#     $ETC/board.env = the pinned key (HAZYNC_ENGINE_VK + _PIN). Refuses a key whose SHA-256 is not VK_PIN, a host whose
#     `method-id` under that key is not IMAGE, and a host whose `libzync-genesis-tip` is not GENESIS_TIP (when set).
#   - the units, from this directory's files (the reviewed mainnet units) under the board's names, each with ONE drop-in
#     (50-board.conf) that sets everything this config decides: the environment (reset, then set), paths, user, port.
#     NAME empty: the mainnet names (hazync-engine-coordinator, ...); NAME=signet: hazync-engine-signet-coordinator, ...
#     coordinator; board pass (boardprep + boardfetch, BOARD_PASS=install); check-reorg, check-proofs (CHECKS=1);
#     check-spine (CHECK_SPINE=1, mainnet only: check-spine.py has no network setting); leaf pruner (PRUNE=1); node tip
#     (NODE_TIP_UNIT=install); offsite R2 + B2 (OFFSITE=1, mainnet names only: their buckets and prefixes are mainnet's).
#   - the tip run's ack (D1, REORG.md §19): a drop-in zzz-board-ack.conf on the EXISTING tip prep unit (TIP_PREP_UNIT)
#     with HAZYNC_REORG_ACK=$REORG_ACK and the coordinator's tip ack dir. It sorts after every other drop-in (the mainnet
#     prep's zz-reorg-auto.conf sets ACK=0), so it wins.
#   - directories: $STATE (the coordinator's: db, proofs, spine, reorg-acks, reorg-acks-tip; owned by COORD_USER), the
#     board pass's $BOARD_ROOT (blocks, leaves, bin; cl/trie/out on $BOARD_FAST when set). Existing ones are kept as
#     they are: nothing here deletes or moves data.
# --start: start in the order the reorg protocol needs (REORG.md §17, "the coordinator deployed first"): the coordinator
# (and wait for /api/meta), the timers, the board pass, then restart the tip prep only if its ack drop-in changed (a
# prep restart replays from its newest save point: up to SAVE_EVERY blocks). Without --start nothing is started or
# restarted; the summary says what would need it.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); DEPLOY=$(cd "$HERE/.." && pwd)
die() { echo "install-board: $*" >&2; exit 1; }
CONF=${1:?usage: install-board.sh <board.conf> [options] (docs/ENGINE_BOARD_INSTALL.md)}; shift
HOSTBIN=""; HOSTLZ=""; VERIFY=""; KEYS=""; REF=""; DRY=0; START=0; REMOVE=0
while [ $# -gt 0 ]; do
    case "$1" in
        --host) HOSTBIN=$(readlink -f "$2"); shift 2;;
        --host-lz) HOSTLZ=$(readlink -f "$2"); shift 2;;
        --verify) VERIFY=$(readlink -f "$2"); shift 2;;
        --keys) KEYS=$(readlink -f "$2"); shift 2;;
        --ref) REF=$2; shift 2;;
        --dry-run) DRY=1; shift;;
        --start) START=1; shift;;
        --remove) REMOVE=1; shift;;
        *) die "unknown option $1";;
    esac
done
[ "$(id -u)" = 0 ] || die "run as root (it writes /etc/systemd/system)"
# shellcheck disable=SC1090
. "$CONF"
for v in NETWORK IMAGE VK_PIN OPT ETC STATE COORD_USER COORD_PORT COORD_BIND TIP_FROM TIP_ROOT; do
    [ -n "${!v:-}" ] || die "$CONF sets no $v"
done
NAME=${NAME:-}; BOARD_PASS=${BOARD_PASS:-install}; CHECKS=${CHECKS:-1}; CHECK_SPINE=${CHECK_SPINE:-0}; PRUNE=${PRUNE:-1}
OFFSITE=${OFFSITE:-0}; ALERTS=${ALERTS:-1}; NODE_TIP_UNIT=${NODE_TIP_UNIT:-existing}; REORG_ACK=${REORG_ACK:-1}
BIND_RO=${BIND_RO:-}; GENESIS_TIP=${GENESIS_TIP:-}; REPO_URL=${REPO_URL:-https://github.com/hazync/hazync.git}
NODE_TIP_FILE=${NODE_TIP_FILE:-/var/lib/hazync/node_tip}; PRUNE_TIP_LEAVES=${PRUNE_TIP_LEAVES:-1}
case "$NETWORK" in main|mainnet) NETWORK=mainnet;; signet|testnet4|regtest) ;; *) die "NETWORK=$NETWORK: mainnet or signet";; esac
[ -z "$NAME" ] || [ "$OFFSITE" = 0 ] || die "OFFSITE=1 needs the mainnet names (NAME empty): the offsite units' buckets and prefixes are mainnet's"
[ "$NETWORK" = mainnet ] || [ "$CHECK_SPINE" = 0 ] || die "CHECK_SPINE=1 on $NETWORK: check-spine.py compares with mainnet explorers and passes no --network to the verifier"
[ "$NETWORK" != mainnet ] || [ -z "$NAME" ] || die "mainnet uses the mainnet unit names: leave NAME empty"
[ -z "$BIND_RO" ] || [ "$PRUNE" = 0 ] || [ "${PRUNE_TIP_LEAVES:-1}" = 0 ] || die "BIND_RO with PRUNE_TIP_LEAVES=1: the pruner cannot delete through a read-only bind"
SD=/etc/systemd/system
unit() { local b=$1; [ -n "$NAME" ] && b=${b/hazync-engine-/hazync-engine-$NAME-} && b=${b/hazync-node-tip/hazync-engine-$NAME-node-tip}; echo "$b"; }
COORD_UNIT=$(unit hazync-engine-coordinator.service)
TIPDIR=${TIP_ROOT:-}; TSTATE=${TIP_STATE:-$TIPDIR/out}
ACK=$STATE/reorg-acks; ACK_TIP=$STATE/reorg-acks-tip
URL=http://127.0.0.1:$COORD_PORT

# the board's units: base file (this directory or deploy/) and the drop-in maker for it
UNITS=("hazync-engine-coordinator.service:dropin_coord")
[ "$BOARD_PASS" = install ] && UNITS+=("hazync-engine-boardprep.service:dropin_boardprep" "hazync-engine-boardfetch.service:dropin_boardfetch")
[ "$CHECKS" = 1 ] && UNITS+=("hazync-engine-check-reorg.service:dropin_check_reorg" "hazync-engine-check-reorg.timer:"
                              "hazync-engine-check-proofs.service:dropin_check_proofs" "hazync-engine-check-proofs.timer:")
[ "$CHECK_SPINE" = 1 ] && UNITS+=("hazync-engine-check-spine.service:dropin_check_spine" "hazync-engine-check-spine.timer:")
[ "$PRUNE" = 1 ] && UNITS+=("hazync-engine-prune-leaves.service:dropin_prune" "hazync-engine-prune-leaves.timer:")
[ "$NODE_TIP_UNIT" = install ] && UNITS+=("hazync-node-tip.service:dropin_node_tip" "hazync-node-tip.timer:")
if [ "$OFFSITE" = 1 ]; then
    for u in offsite-proofs offsite-proofs-b2 offsite-spine offsite-spine-b2; do UNITS+=("hazync-engine-$u.service:" "hazync-engine-$u.timer:"); done
fi

# ---- remove ---------------------------------------------------------------------------------------------------------
if [ "$REMOVE" = 1 ]; then
    for e in "${UNITS[@]}"; do
        u=$(unit "${e%%:*}")
        [ -e "$SD/$u" ] || continue
        echo "remove $u"; [ "$DRY" = 1 ] && continue
        systemctl disable --now "$u" 2>/dev/null || true
        rm -f "$SD/$u"; rm -rf "${SD:?}/$u.d"
    done
    if [ -n "${TIP_PREP_UNIT:-}" ] && [ -e "$SD/$TIP_PREP_UNIT.service.d/zzz-board-ack.conf" ]; then
        echo "remove the tip prep's ack drop-in: restart $TIP_PREP_UNIT yourself (it then runs with its own HAZYNC_REORG_ACK)"
        [ "$DRY" = 1 ] || rm -f "$SD/$TIP_PREP_UNIT.service.d/zzz-board-ack.conf"
    fi
    [ "$DRY" = 1 ] || systemctl daemon-reload
    echo "removed (data kept: $STATE ${BOARD_ROOT:-} $OPT $ETC)"; exit 0
fi

# ---- writes that change nothing when nothing changed ----------------------------------------------------------------
CHANGED=()
# never in a pipeline (`cmd | put`): put then runs in a subshell and CHANGED loses the path; use put ... < <(cmd)
put() {   # put <dest> <mode> < content: write only if different; records the path
    local dest=$1 mode=$2 tmp; tmp=$(mktemp)
    cat > "$tmp"
    if [ -e "$dest" ] && cmp -s "$tmp" "$dest"; then rm -f "$tmp"; return 0; fi
    CHANGED+=("$dest")
    if [ "$DRY" = 1 ]; then
        echo "--- would write $dest"
        if [ -e "$dest" ]; then diff -u "$dest" "$tmp" | sed -n '1,60p'; else sed -n '1,60p' "$tmp"; fi
        rm -f "$tmp"; return 0
    fi
    mkdir -p "$(dirname "$dest")"; install -m "$mode" "$tmp" "$dest"; rm -f "$tmp"
}
mkd() {   # mkd <owner> <dir>...: create missing dirs; an existing one is left as it is (owner included)
    # `d` MUST be local: a caller that loops over its own `d` (BOARD_FAST builds cl/trie/out that way) and
    # calls mkd inside that loop otherwise has its loop variable clobbered here, and builds broken symlinks.
    local o=$1 d; shift
    for d in "$@"; do [ -d "$d" ] && continue; echo "mkdir $d ($o)"; [ "$DRY" = 1 ] || install -d -o "${o%%:*}" -g "${o##*:}" "$d"; done
}

# ---- code, binaries, key --------------------------------------------------------------------------------------------
if [ ! -d "$OPT/.git" ]; then
    [ -n "$REF" ] || die "$OPT is not a checkout yet: give --ref"
    echo "clone $REPO_URL -> $OPT"; [ "$DRY" = 1 ] || git clone -q "$REPO_URL" "$OPT"
fi
if [ -n "$REF" ] && [ -d "$OPT/.git" ]; then
    [ -z "$(git -C "$OPT" status --porcelain --untracked-files=no)" ] || die "$OPT has local changes to tracked files: refusing to move it (deploy-coordinator.sh's rule)"
    git -C "$OPT" fetch -q origin
    want=$(git -C "$OPT" rev-parse --verify -q "origin/$REF^{commit}" || git -C "$OPT" rev-parse --verify "$REF^{commit}")
    if [ "$(git -C "$OPT" rev-parse HEAD)" != "$want" ]; then
        CHANGED+=("$OPT@$want"); echo "checkout $OPT at ${want:0:12} ($REF)"; [ "$DRY" = 1 ] || git -C "$OPT" checkout -q --detach "$want"
    fi
fi
[ -d "$OPT/coordinator" ] || [ "$DRY" = 1 ] || die "$OPT/coordinator is missing"
mkd root:root "$OPT/bin" "$ETC"
if [ -n "$HOSTBIN" ]; then put "$OPT/bin/host" 0755 < "$HOSTBIN"; fi
if [ -n "$VERIFY" ]; then put "$OPT/bin/hazync-verify" 0755 < "$VERIFY"; fi
# the offsite spine units' --verify (hazync-engine-offsite-spine*.service). ⛔ 21.12.2026: it was never installed, so
# both spine copies failed every run from the cutover on and the board's genesis-anchored spine had no offsite copy
[ "$OFFSITE" = 1 ] && put /usr/local/sbin/hazync-engine-verify-spine 0755 < "$HERE/hazync-engine-verify-spine.sh"
if [ -n "$KEYS" ]; then
    if [ -d "$KEYS" ]; then src=$KEYS; else src=$(mktemp -d); tar -xzf "$KEYS" -C "$src"; src=$(dirname "$(find "$src" -name vk.bin | head -1)"); fi
    [ "$(sha256sum "$src/vk.bin" | cut -c1-64)" = "$VK_PIN" ] || die "$KEYS: vk.bin's SHA-256 is not VK_PIN $VK_PIN"
    mkd root:root "$OPT/keys"
    for f in "$src"/*; do put "$OPT/keys/$(basename "$f")" 0644 < "$f"; done
fi
VK=$OPT/keys/vk.bin
put "$ETC/board.env" 0644 <<EOF
# install-board.sh ($CONF): the $NETWORK board's pinned key. The coordinator and the check units read it
# (EnvironmentFile); the host refuses a key file whose SHA-256 is not the pin.
HAZYNC_ENGINE_VK=$VK
HAZYNC_ENGINE_VK_PIN=$VK_PIN
EOF
if [ "$DRY" = 0 ]; then
    [ -x "$OPT/bin/host" ] || die "$OPT/bin/host is missing: give --host"
    [ "$(sha256sum "$VK" | cut -c1-64)" = "$VK_PIN" ] || die "$VK's SHA-256 is not VK_PIN (give --keys)"
    mid=$(env -i PATH=/usr/bin:/bin HAZYNC_ENGINE_VK="$VK" HAZYNC_ENGINE_VK_PIN="$VK_PIN" "$OPT/bin/host" method-id 2>/dev/null | awk '$1 == "METHOD_ID" { print $2 }')
    [ "$mid" = "$IMAGE" ] || die "the host's method-id under the board's key is '$mid', not IMAGE $IMAGE (another network's host?)"
    gt=$(env -i PATH=/usr/bin:/bin "$OPT/bin/host" libzync-genesis-tip 2>/dev/null | tail -1)
    [ -z "$GENESIS_TIP" ] || [ "$gt" = "$GENESIS_TIP" ] || die "the host's genesis tip $gt is not GENESIS_TIP $GENESIS_TIP"
    GENESIS_TIP=$gt
fi

# ---- directories ----------------------------------------------------------------------------------------------------
CU="$COORD_USER:$(id -gn "$COORD_USER")"
mkd "$CU" "$STATE" "$STATE/coord_state" "$STATE/proofs" "$STATE/spine" "$STATE/witnesses" "$ACK" "$ACK_TIP"
if [ "$BOARD_PASS" = install ]; then
    [ -n "${BOARD_ROOT:-}" ] && [ -n "${BOARD_HI:-}" ] || die "BOARD_PASS=install needs BOARD_ROOT and BOARD_HI"
    [ "$BOARD_HI" -eq $((TIP_FROM - 1)) ] || die "BOARD_HI=$BOARD_HI must be TIP_FROM - 1 = $((TIP_FROM - 1)) (REORG.md §19)"
    mkd root:root "$BOARD_ROOT" "$BOARD_ROOT/bin" "$BOARD_ROOT/blocks" "$BOARD_ROOT/leaves"
    for d in cl trie out; do
        if [ -n "${BOARD_FAST:-}" ]; then
            mkd root:root "$BOARD_FAST" "$BOARD_FAST/$d"
            [ -e "$BOARD_ROOT/$d" ] || { echo "link $BOARD_ROOT/$d -> $BOARD_FAST/$d"; [ "$DRY" = 1 ] || ln -s "$BOARD_FAST/$d" "$BOARD_ROOT/$d"; }
        else
            mkd root:root "$BOARD_ROOT/$d"
        fi
    done
    [ -z "$HOSTLZ" ] || put "$BOARD_ROOT/bin/host_lz" 0755 < "$HOSTLZ"
    put "$BOARD_ROOT/bin/libzync-prep-run.sh" 0755 < "$DEPLOY/libzync/libzync-prep-run.sh"
    put "$BOARD_ROOT/bin/fetch_block_rpc.py" 0644 < "$DEPLOY/../../prover/fetch_block_rpc.py"
    [ -x "$BOARD_ROOT/bin/host_lz" ] || [ "$DRY" = 1 ] || die "$BOARD_ROOT/bin/host_lz is missing: give --host-lz (the $NETWORK prep host)"
fi
BSTATE=${BOARD_STATE:-$BOARD_ROOT/out}
BLEAVES=${BOARD_LEAVES:-$BOARD_ROOT/leaves}
BBLOCKS=${BOARD_BLOCKS:-$BOARD_ROOT/blocks}

# ---- drop-ins -------------------------------------------------------------------------------------------------------
binds() { local b; for b in $BIND_RO; do echo "BindReadOnlyPaths=$b"; done; }
env_lines() { local kv; echo "Environment="; for kv in "$@"; do echo "Environment=$kv"; done; }
hdr() { printf '# install-board.sh %s (%s): written by the installer; change the config and run it again, not this file.\n' "$(basename "$CONF")" "$NETWORK"; }
dropin_coord() {
    hdr; printf '[Unit]\nDescription=Hazync engine board coordinator (%s, %s:%s)\n[Service]\nUser=%s\nWorkingDirectory=%s/coordinator\n' \
        "$NETWORK" "$COORD_BIND" "$COORD_PORT" "$COORD_USER" "$OPT"
    env_lines HAZYNC_LIBZYNC=1 "COORD_PORT=$COORD_PORT" "COORD_BIND=$COORD_BIND" "COORD_DB=$STATE/coordinator.db" \
        "COORD_STATE=$STATE/coord_state" "COORD_PROOFS=$STATE/proofs" "COORD_SPINE=$STATE/spine" "WITNESS_DIR=$STATE/witnesses" \
        "HAZYNC_BRIDGE_OUT=$BLEAVES" "HAZYNC_HOST=$OPT/bin/host" "GENESIS_TIP=$GENESIS_TIP" VERIFY_MODE=real SEED_RANGES=0 \
        "HAZYNC_LZ_REORG_ACK_DIR=$ACK" "HAZYNC_LZ_STATE_DIR=$BSTATE" "HAZYNC_LZ_BLOCKS_DIR=$BBLOCKS" \
        "HAZYNC_LZ_TIP_FROM=$TIP_FROM" "HAZYNC_LZ_TIP_STATE_DIR=$TSTATE" "HAZYNC_LZ_TIP_BRIDGE_OUT=$TIPDIR/leaves" \
        "HAZYNC_LZ_TIP_BLOCKS_DIR=$TIPDIR/blocks" "HAZYNC_LZ_TIP_REORG_ACK_DIR=$ACK_TIP" TIP_CLAIM_FIRST=1 "TIP_FILE=$NODE_TIP_FILE" \
        ${COORD_TIP_HEIGHT:+"TIP_HEIGHT=$COORD_TIP_HEIGHT"} ${COORD_EXTRA_ENV:-}
    printf 'EnvironmentFile=\nEnvironmentFile=%s/board.env\nExecStart=\nExecStart=/usr/bin/python3 %s/coordinator/server.py\n' "$ETC" "$OPT"
    binds
}
dropin_boardprep() {
    hdr; printf '[Unit]\nDescription=Hazync engine board pass (%s): a leaf bundle for every block 1..%s, paced by the board\n' "$NETWORK" "$BOARD_HI"
    printf 'After=%s\nWants=%s\n[Service]\n' "$(unit hazync-engine-boardfetch.service)" "$(unit hazync-engine-boardfetch.service)"
    env_lines "LZ_ROOT=$BOARD_ROOT" "LZ_HI=$BOARD_HI" "HAZYNC_PREP_SAVE_EVERY=${BOARD_SAVE_EVERY:-1000}" \
        "HAZYNC_PREP_REPORT_EVERY=${BOARD_SAVE_EVERY:-1000}" "HAZYNC_PREP_MIN_FREE_GB=${BOARD_MIN_FREE_GB:-300}" \
        "HAZYNC_PREP_LEAF_WINDOW=${BOARD_LEAF_WINDOW:-20000}" "HAZYNC_REORG_ACK_DIR=$ACK" "HAZYNC_REORG_ACK=$REORG_ACK"
    printf 'MemoryHigh=%s\nMemoryMax=%s\n' "${BOARD_MEM_HIGH:-10G}" "${BOARD_MEM_MAX:-14G}"
}
rpc_env() { echo "HAZYNC_RPC_COOKIE=${RPC_COOKIE:-/var/lib/bitcoind/.cookie}"; [ -z "${RPC_PORT:-}" ] || echo "HAZYNC_RPC_PORT=$RPC_PORT"; }
dropin_boardfetch() {
    hdr; printf '[Unit]\nDescription=Hazync engine board pass block source (%s)\n[Service]\n' "$NETWORK"
    # shellcheck disable=SC2046
    env_lines "LZ_ROOT=$BOARD_ROOT" "LZ_HI=$BOARD_HI" "LZ_WINDOW=${BOARD_WINDOW:-1500}" "LZ_JOBS=${BOARD_JOBS:-2}" $(rpc_env)
}
dropin_check_reorg() {
    hdr; printf '[Service]\nUser=%s\n' "$COORD_USER"
    env_lines "COORD_DB=$STATE/coordinator.db" "CHECK_TIP_RUN_PREP_TIP=$TSTATE/PREP_TIP.json" \
        "CHECK_TIP_RUN_STATE=$STATE/check-tip-run.json" "CHECK_TIP_RUN_LEAVES=$TIPDIR/leaves" "NODE_TIP_FILE=$NODE_TIP_FILE"
    printf 'ExecStart=\nExecStart=/usr/bin/python3 %s/coordinator/deploy/libzync/hazync-lz-check-reorg.py\n' "$OPT"; binds
}
dropin_check_proofs() {
    hdr; printf '[Service]\nUser=%s\n' "$COORD_USER"
    env_lines HAZYNC_LIBZYNC=1 "COORD_DB=$STATE/coordinator.db" "COORD_PROOFS=$STATE/proofs" "HAZYNC_HOST=$OPT/bin/host" \
        "HAZYNC_BRIDGE_OUT=$BLEAVES" "HAZYNC_LZ_STATE_DIR=$BSTATE" "HAZYNC_LZ_TIP_FROM=$TIP_FROM" "HAZYNC_LZ_TIP_STATE_DIR=$TSTATE" \
        "CHECK_PROOFS_COORD=$URL" "CHECK_PROOFS_WORKERS=${CHECK_PROOFS_WORKERS:-4}"
    printf 'EnvironmentFile=\nEnvironmentFile=%s/board.env\nExecStart=\nExecStart=/usr/bin/python3 %s/coordinator/check-proofs.py\n' "$ETC" "$OPT"; binds
}
dropin_check_spine() {
    hdr; printf '[Service]\n'
    env_lines HAZYNC_LIBZYNC=1 "COORD_SPINE=$STATE/spine" "COORD_DB=$STATE/coordinator.db" "HAZYNC_VERIFY=$OPT/bin/hazync-verify" \
        "HAZYNC_METHOD_ID=$IMAGE" "HAZYNC_BITCOIN_DATADIR=${BITCOIN_DATADIR:-/var/lib/hazync/bitcoin-client}"
    printf 'EnvironmentFile=\nEnvironmentFile=%s/board.env\nExecStart=\nExecStart=/usr/bin/python3 %s/coordinator/check-spine.py\n' "$ETC" "$OPT"
}
dropin_prune() {
    local tl=""; [ "$PRUNE_TIP_LEAVES" = 1 ] && tl="$TIPDIR/leaves"
    # as root, as the libzync unit: the bundles are the preps' (root's)
    hdr; printf '[Unit]\nAfter=%s\n[Service]\n' "$COORD_UNIT"
    env_lines "LEAVES=$BLEAVES" "COORD=$URL" "MARGIN=${PRUNE_MARGIN:-1000}" "TIP_LEAVES=$tl" "NODE_TIP_FILE=$NODE_TIP_FILE"
    printf 'ExecStart=\nExecStart=%s/coordinator/deploy/libzync/hazync-lz-prune-leaves.sh --apply\n' "$OPT"; binds
}
dropin_node_tip() {
    hdr; printf '[Unit]\nDescription=Publish the %s node height for the engine board (%s)\n[Service]\n' "$NETWORK" "$NODE_TIP_FILE"
    env_lines "HAZYNC_BITCOIN_DATADIR=${BITCOIN_DATADIR:-/root/.bitcoin}" "HAZYNC_BITCOIN_CHAIN=${BITCOIN_CHAIN:-}" \
        "TIP_FILE=$NODE_TIP_FILE" "TIP_FILE_OWNER=$CU"
    printf 'ExecStart=\nExecStart=%s/coordinator/deploy/hazync-node-tip.sh\n' "$OPT"
}

for e in "${UNITS[@]}"; do
    base=${e%%:*}; fn=${e#*:}; u=$(unit "$base")
    src=$HERE/$base; [ -e "$src" ] || src=$DEPLOY/$base
    [ -e "$src" ] || die "no unit file $base"
    if [ "$ALERTS" = 1 ]; then put "$SD/$u" 0644 < "$src"
    else put "$SD/$u" 0644 < <(grep -v '^OnFailure=' "$src"); fi
    if [ -n "$fn" ]; then
        put "$SD/$u.d/50-board.conf" 0644 < <("$fn")
    fi
done
if [ -n "${TIP_PREP_UNIT:-}" ]; then
    put "$SD/$TIP_PREP_UNIT.service.d/zzz-board-ack.conf" 0644 <<EOF
# install-board.sh $(basename "$CONF") ($NETWORK): the tip run (REORG.md §19) waits for the engine board's ack of each
# rewind (REORG.md §5 step 6). Sorts after every other drop-in, so it wins over an earlier HAZYNC_REORG_ACK=0.
[Service]
Environment=HAZYNC_REORG_ACK=$REORG_ACK
Environment=HAZYNC_REORG_ACK_DIR=$ACK_TIP
EOF
fi

# ---- reload, summary, start -----------------------------------------------------------------------------------------
[ "$DRY" = 1 ] && { echo "dry run: ${#CHANGED[@]} path(s) would change"; exit 0; }
[ "${#CHANGED[@]}" -eq 0 ] || systemctl daemon-reload
echo "install-board: $NETWORK board, coordinator $COORD_UNIT on $COORD_BIND:$COORD_PORT, image ${IMAGE:0:8}, genesis tip ${GENESIS_TIP:0:8}, tip run from $TIP_FROM"
if [ "${#CHANGED[@]}" -eq 0 ]; then echo "nothing changed"; else printf 'changed: %s\n' "${CHANGED[@]}"; fi
changed() { local p; for p in "${CHANGED[@]}"; do case "$p" in *"$1"*) return 0;; esac; done; return 1; }
if [ "$START" = 1 ]; then
    [ "$NODE_TIP_UNIT" != install ] || systemctl start "$(unit hazync-node-tip.service)"
    if ! systemctl is-active -q "$COORD_UNIT" || changed "$COORD_UNIT" || changed "$OPT"; then
        systemctl enable "$COORD_UNIT"; systemctl restart "$COORD_UNIT"
    fi
    for _ in $(seq 120); do curl -sf "$URL/api/meta" > /dev/null && break; sleep 1; done
    curl -sf "$URL/api/meta" > /dev/null || die "$COORD_UNIT does not answer on $URL/api/meta (journalctl -u $COORD_UNIT)"
    for e in "${UNITS[@]}"; do u=$(unit "${e%%:*}"); case "$u" in *.timer) systemctl enable --now "$u";; esac; done
    if [ "$BOARD_PASS" = install ]; then
        for u in "$(unit hazync-engine-boardfetch.service)" "$(unit hazync-engine-boardprep.service)"; do
            if ! systemctl is-active -q "$u" || changed "$u"; then systemctl enable "$u"; systemctl restart "$u"; fi
        done
    fi
    if [ -n "${TIP_PREP_UNIT:-}" ]; then
        # the RUNNING prep's environment, not the unit file's: an earlier run may have written the drop-in without --start
        pid=$(systemctl show -p MainPID --value "$TIP_PREP_UNIT")
        if [ "${pid:-0}" != 0 ] && ! grep -qx "HAZYNC_REORG_ACK_DIR=$ACK_TIP" <<< "$(tr '\0' '\n' < "/proc/$pid/environ")"; then
            echo "restart $TIP_PREP_UNIT (it runs without this board's ack dir; it replays from its newest save point)"
            systemctl restart "$TIP_PREP_UNIT"
        elif [ "${pid:-0}" = 0 ]; then
            echo "$TIP_PREP_UNIT is not running: start it yourself once its data is in place"
        fi
    fi
    echo "started: $(curl -s "$URL/api/meta" | head -c 300)"
else
    echo "nothing started (--start starts the coordinator, the timers and the board pass, and restarts ${TIP_PREP_UNIT:-the tip prep} if it runs without the ack dir)"
fi
