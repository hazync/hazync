#!/bin/bash
# engine-ids.sh [--out DIR] [--rev REV]: the ENGINE (OpenVM) image ids of this checkout's COMMIT, built in reproduce/engine.Dockerfile
# (engine/ROADMAP.md 4.1, engine/results/reproduce_engine). Prints, for each image, the exe commitment, the vm commitment
# and the image id SHA-256(exe || vm), and writes them with each image.json, baseline.json, guest.vmexe hash and key pin to DIR
# (default reproduce/out-engine). IMAGES (space-separated, default "core zeroconf"): core (the production core guest,
# mainnet, default features), core-signet (the same with the signet feature), zeroconf, hints, utreexo, utreexo-tip,
# headers, handover-verifier.
#
# Fixed inside the container: the commit's tracked files (`git archive HEAD`: uncommitted edits never reach an id) at
# /root/engine-kit, the C/C++ base at /hz/base, the assembled guests at /hz/asm (core), /root/engine/zg/<zAPP>, /root/engine/hdr/guest29 (headers) and
# /root/engine/hv/w (the handover verifier): the build box's reference layout. Keys at /hz/keys-*, HOME /root.
# The keys are made here by `hzengine keygen` with HZ_GUEST_MEM_BITS=29 (the production VM config, the build box's
# keys-rt29); the vm commitment depends only on them. The guests build with their pinned locks (reproduce/engine-locks,
# OPENVM_BUILD_LOCKED=1: cargo --locked), never re-resolved.
# Where the kit and the guests are does NOT reach an id (ROADMAP 4.1, 30.11.2026; it did until then: on 27.11.2026 the
# kit at /root/r41/src/engine gave the core exe 56d9b208..., at /root/engine-kit/engine 0ddcb255...; zeroconf under
# /root/engine/zg/ b16bc53d..., under /root/r41/deep/a/b/ 2c7ab404..., at /hz/zc 4bc80f6d...). The engine crates are
# copied into each guest (engine/platform/copy_into.sh), so cargo hashes their paths relative to the guest, and
# engine.rs remap_flags maps each guest's own tree (the core guest's assembled root, a zAPP's own directory).
# LAYOUT=alt builds at another layout (every path and depth different) for that check: the same lines must come out
# (engine/results/reproduce_engine). The reference layout above is kept as the default.
# Needs docker and the network (crates, OpenVM, Core, libsecp).
# Each line also carries the image's KEY PIN ("... vmexe <SHA-256 of guest.vmexe> pin <SHA-256 of vk.bin>"): vk.bin is
# what `hzengine key` makes from the image's agg.vk + baseline.json (the bytes `pack --key` writes, what every reader
# pins); a metering image's line says "pin -" (it has no reader key). Review round 5: the pin is reproduced with the id.
# KEEP_VMEXE=1 also writes each guest.vmexe to DIR/<image>/.
# EXPORT_KEYS=1 exports each image's key files for the release (engine/RELEASE_TOOLING.md): DIR/<image>/ then holds the
# seven (sdk.pk agg.vk openvm.toml guest.vmexe baseline.json image.json, and vk.bin from `hzengine key`: the bytes
# `pack --key` writes, whose SHA-256 is the pin), DIR/hazync-keys-<image>.tar.gz packs them (scripts/pack-keys.sh:
# sorted, owner 0, mode 0644, mtime 0, gzip -n), and DIR/ENGINE_KEYS has one record per image in
# reproduce/engine-release.tsv's format, "<name> <network> <image id> <key pin>". DIR is then an ENGINE_KEYS_ROOT for
# scripts/package-release.sh.
# The REGTEST image (core-regtest: the core guest with the regtest feature) is built only when named: the zeroconf
# zAPP's test fixture proves on regtest (a block not yet mined); never a release image (engine-release.tsv lists none).
# The METERING images (core-meter, core-regtest-meter, core-signet-meter: the core guest with the feature bench-noverify,
# env::verify accepts a child without a proof; marked BENCH_NOVERIFY, never a reader's image) are built only when named:
# CI's soundness jobs run the host's engine dev mode (HAZYNC_ENGINE_DEV=1) on them. They are not reproducibility records.
# The SELF-TEST images (core-selftest: the core guest with the test feature selftest, guest modes 8, 9 and 10;
# core-signet-selftest: the same on signet, with mode 16 too; a release image refuses them: hazync#793) are built only
# when named, for the tests that run those modes (Core's vectors, the BIP68 lock matrix, host signet-check-test,
# scripts/libzync/ci/selftest_modes.sh). Each key directory is marked SELFTEST, its line says
# "pin -" (no reader key) and EXPORT_KEYS refuses it: never a reproducibility record or a release image.
# KEEP_KEYS=1 also writes each image's whole key directory to DIR/<image>/keys/ (for tests: hzengine execute --dir).
# HZENGINE_BIN=<file>: build the keys and images with that hzengine instead of building one here (CI's hosts job passes
# the release CPU build, reproduce/hzengine-release.sh); never for the reproducibility check, which builds its own.
# DOCKER_CPUS (docker run --cpus) caps the container on a shared box.
# A cargo cache volume (hazync-engine-cargo) keeps downloads between runs; HAZYNC_ENGINE_FRESH=1 starts from an empty one.
set -euo pipefail
SELF=$(realpath "${BASH_SOURCE[0]}")
REPO=$(cd "$(dirname "$SELF")/.." && pwd)
if [ -n "${HAZYNC_ENGINE_IN_CONTAINER:-}" ]; then
    [ -f /etc/hazync-engine-build-container ] || { echo "$0: not the build container" >&2; exit 1; }
    for v in $(compgen -e | grep "^HAZYNC_\|^HZ_"); do [ "$v" = HAZYNC_ENGINE_IN_CONTAINER ] || unset "$v"; done
    t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
    # the reference layout, or (LAYOUT=alt) another one: every path different, every depth different, for the check
    # that no id depends on where the kit and the guests are (ROADMAP 4.1, 30.11.2026); the ids must be the same
    K=/root/engine-kit; ASM=/hz/asm; ZG=/root/engine/zg; HDR=/root/engine/hdr/guest29; HV=/root/engine/hv/w
    [ "${LAYOUT:-}" != alt ] || { K=/opt/alt/kit/x/y; ASM=/srv/a/asm; ZG=/hz/z; HDR=/opt/h; HV=/srv/hv/q/r/s; }
    # ALTHOME=1 (Fable rc.1 F9, the home-independence check): also vary the remap targets LAYOUT=alt leaves fixed —
    # CARGO_HOME and HZ_BASE — so the check positively exercises them, not only the kit/guest roots. CARGO_HOME is where
    # the historical guest-id leak lived (the guest id followed ~/.cargo before the 4.1 remap). The ids must still come
    # out identical. RUSTUP_HOME is left at its install path: the pinned toolchains live there and relocating them is
    # disproportionate; the nesting guard below still covers it, and nothing records the toolchain's path reaching an id.
    HZB=/hz/base
    [ -z "${ALTHOME:-}" ] || { export CARGO_HOME=/altcargo; HZB=/altbase; }
    # Fable rc.1 review (F9): the ids are layout-independent only because every build path is remapped to a fixed virtual
    # prefix (engine.rs remap_flags, -ffile-prefix-map). A remap set in which one source prefix is an ANCESTOR of another
    # is order-dependent and could leave a real path — hence the layout — inside an id. Refuse any nesting among the
    # build-tree roots and the remap targets (CARGO_HOME, RUSTUP_HOME, HZ_BASE; CARGO_HOME and HZ_BASE are varied by
    # ALTHOME, the kit/guest roots by LAYOUT=alt). None nest in the reference, the alt or the alt-home layout, so this
    # never changes an id; it catches a future layout that would.
    _nest() { case "$2" in "$1"|"$1"/*) return 0;; *) return 1;; esac; }   # is $1 an ancestor of (or equal to) $2?
    _roots=("$K" "$ASM" "$ZG" "$HDR" "$HV" "${CARGO_HOME:-/root/.cargo}" "${RUSTUP_HOME:-/root/.rustup}" "$HZB")
    for _a in "${_roots[@]}"; do for _b in "${_roots[@]}"; do
        [ "$_a" = "$_b" ] && continue
        ! _nest "$_a" "$_b" || { echo "layout ${LAYOUT:-reference}: build root $_a nests $_b — a remap with nested roots can leak a path into an id (F9)" >&2; exit 1; }
    done; done
    rm -rf /hz "$HZB" $K /root/engine $ASM $ZG $HDR $HV && mkdir -p /hz $K
    [ -z "${ALTHOME:-}" ] || mkdir -p "$HZB"
    tar -x -f /in/src.tar -C $K
    commit=$COMMIT
    say "commit $commit (git archive); rustc $(rustc --version | cut -d' ' -f2), guest $(rustc +nightly-2026-02-28 --version | cut -d' ' -f2-4)"
    say "layout ${LAYOUT:-reference}: kit $K, core $ASM, zAPPs $ZG, headers $HDR, handover verifier $HV"
    [ -z "${ALTHOME:-}" ] || say "althome: CARGO_HOME $CARGO_HOME, HZ_BASE $HZB (RUSTUP_HOME ${RUSTUP_HOME:-/root/.rustup})"
    if [ -f /in/hzengine ]; then
        E=/root/hzengine-given; install -m 0755 /in/hzengine $E
        say "hzengine given (HZENGINE_BIN): $(sha256sum $E | cut -c1-16)"
    else
        cd $K/engine/host && cargo build --release --locked -q 2>&1 | grep -v '^warning' | tail -3 || true
        E=$K/engine/host/target/release/hzengine; [ -x $E ] || { echo "hzengine did not build" >&2; exit 1; }
        say "hzengine built"
    fi
    $K/engine/guest/base.sh "$HZB" > /hz/base.log 2>&1 || { tail -5 /hz/base.log; exit 1; }
    HZ_GUEST_MEM_BITS=29 $E keygen --dir /hz/keys > /hz/keygen.log 2>&1 || { tail -5 /hz/keygen.log; exit 1; }
    say "keygen: $(grep -a '^keygen:' /hz/keygen.log); sdk.pk $(sha256sum /hz/keys/sdk.pk | cut -c1-16) agg.vk $(sha256sum /hz/keys/agg.vk | cut -c1-16) openvm.toml $(sha256sum /hz/keys/openvm.toml | cut -c1-16)"
    mkdir -p /out
    # name:guest dir:lock:guest features. The guest dirs are the build box's reference layout (see the header).
    C=$ASM/prover/methods/guest
    ALL="core:$C:core: core-signet:$C:core:signet
         core-regtest:$C:core:regtest
         zeroconf:$ZG/zeroconf:zeroconf: hints:$ZG/hints:hints: utreexo:$ZG/utreexo:utreexo:
         utreexo-tip:$ZG/utreexo-tip:utreexo-tip: headers:$HDR:headers:
         handover-verifier:$HV/guest:handover-verifier:
         core-meter:$C:core:bench-noverify
         core-regtest-meter:$C:core:regtest,bench-noverify
         core-signet-meter:$C:core:signet,bench-noverify
         core-selftest:$C:core:selftest
         core-signet-selftest:$C:core:signet,selftest"
    for spec in $ALL; do
        IFS=: read -r n g lock feats <<< "$spec"
        case " ${IMAGES:-core zeroconf} " in *" $n "*) ;; *) continue;; esac
        # the test feature selftest exactly in the images named *-selftest (hazync#793): a release name never carries it
        st=; case ",$feats," in *,selftest,*) st=1;; esac
        case $n in *-selftest) [ -n "$st" ];; *) [ -z "$st" ];; esac || { echo "$n: the selftest feature and the image name disagree" >&2; exit 1; }
        case $n in
            core|core-*) [ -d $ASM ] || { $K/engine/guest/assemble.sh $ASM > /hz/asm.log 2>&1 || { tail -5 /hz/asm.log; exit 1; }; } ;;
            headers) $K/engine/zapps/headers/assemble.sh "$g" > /hz/$n-asm.log 2>&1 || { tail -5 /hz/$n-asm.log; exit 1; } ;;
            handover-verifier) $K/engine/handover/assemble.sh "${g%/guest}" > /hz/$n-asm.log 2>&1 || { tail -5 /hz/$n-asm.log; exit 1; } ;;
            *) $K/engine/zapps/assemble_guest.sh "$n" "$g" > /hz/$n-asm.log 2>&1 || { tail -5 /hz/$n-asm.log; exit 1; } ;;
        esac
        # the pinned lock (the assemble scripts write it too, once they do: the same file)
        cp $K/reproduce/engine-locks/$lock.Cargo.lock "$g/Cargo.lock"
        k=/hz/keys-$n; rm -rf $k && mkdir $k && cp /hz/keys/{sdk.pk,agg.vk,openvm.toml} $k/
        # the guest's build.rs requires HAZYNC_NETWORK to agree with a network feature
        net=; case ",$feats," in *,signet,*) net=signet;; *,regtest,*) net=regtest;; esac
        HAZYNC_NETWORK=$net HZ_GUEST_FEATURES=$feats OPENVM_BUILD_LOCKED=1 HZ_BASE="$HZB" $E build --dir $k --guest "$g" > /hz/$n.build.log 2>&1 \
            || { echo "$n: build failed; the log's last 60 lines:"; sed 's/\x1b\[[0-9;]*m//g' /hz/$n.build.log | tail -60; exit 1; }
        [ -z "$st" ] || echo "self-test image (guest feature selftest, modes 8, 9, 10, and 16 on signet; hazync#793): never a reader's image" > $k/SELFTEST
        id=$(python3 -c "import json,hashlib;i=json.load(open('$k/image.json'));print(hashlib.sha256(bytes.fromhex(i['exe']+i['vm'])).hexdigest())")
        exe=$(python3 -c "import json;print(json.load(open('$k/image.json'))['exe'])"); vm=$(python3 -c "import json;print(json.load(open('$k/image.json'))['vm'])")
        mkdir -p /out/$n && cp $k/image.json $k/baseline.json /out/$n/ && echo "$id" > /out/$n/image_id
        sha256sum $k/guest.vmexe | cut -d' ' -f1 > /out/$n/guest.vmexe.sha256
        # KEEP_VMEXE=1: the guest itself too (to execute it: hzengine execute --dir <a keys dir with it>)
        [ -z "${KEEP_VMEXE:-}" ] || cp $k/guest.vmexe /out/$n/guest.vmexe
        # KEEP_KEYS=1: the whole key directory (a test's HAZYNC_ENGINE_KEYS)
        [ -z "${KEEP_KEYS:-}" ] || cp -r $k /out/$n/keys
        # the key pin (SHA-256 of vk.bin, the key file `hzengine key` writes and every reader pins), for every reader
        # image; a metering image (BENCH_NOVERIFY) has none: `hzengine key` refuses it, and its line says "pin -"; nor
        # has a self-test image (SELFTEST): no reader may pin one
        pin=-
        if [ ! -e $k/BENCH_NOVERIFY ] && [ ! -e $k/SELFTEST ]; then
            $E key --dir $k --out $k/vk.bin > /hz/$n.key.log 2>&1 || { cat /hz/$n.key.log; exit 1; }
            pin=$(sha256sum $k/vk.bin | cut -d' ' -f1)
            grep -q "^image $id\$" /hz/$n.key.log && grep -q "^key_pin $pin " /hz/$n.key.log \
                || { echo "$n: hzengine key printed another image or pin:"; cat /hz/$n.key.log; exit 1; }
        fi
        printf '%s %s exe %s vm %s vmexe %s pin %s\n' "$n" "$id" "$exe" "$vm" "$(cat /out/$n/guest.vmexe.sha256)" "$pin" | tee -a /out/ENGINE_IDS
        if [ -n "${EXPORT_KEYS:-}" ]; then
            [ "$pin" != - ] || { echo "$n: a metering or self-test image has no reader key: never exported" >&2; exit 1; }
            cp $k/sdk.pk $k/agg.vk $k/openvm.toml $k/guest.vmexe $k/vk.bin /out/$n/
            $K/scripts/pack-keys.sh /out/$n /out/hazync-keys-$n.tar.gz
            echo "$n ${net:-mainnet} $id $pin" >> /out/ENGINE_KEYS
            say "$n keys exported: pin ${pin:0:16}, hazync-keys-$n.tar.gz $(sha256sum /out/hazync-keys-$n.tar.gz | cut -c1-16)"
        fi
        say "$n built"
    done
    echo "commit $commit" >> /out/ENGINE_IDS
    chown -R "${OUT_UID:-0}:${OUT_GID:-0}" /out
    exit 0
fi
OUT=$REPO/reproduce/out-engine; REV=HEAD
while [ $# -gt 0 ]; do case $1 in --out) OUT=$(realpath -m "$2"); shift 2;; --rev) REV=$2; shift 2;; *) echo "usage: $0 [--out DIR] [--rev REV]" >&2; exit 1;; esac; done
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] || echo "note: the checkout has uncommitted changes; the build uses the commit ($REV, git archive)" >&2
# the archive is made HERE, not in the container: a worktree's .git points outside the mounted checkout
COMMIT=$(git -C "$REPO" rev-parse --verify "$REV^{commit}")
IN=$(mktemp -d); trap 'rm -rf "$IN"' EXIT
git -C "$REPO" archive --format=tar "$COMMIT" > "$IN/src.tar"
if [ -n "${HZENGINE_BIN:-}" ]; then install -m 0755 "$HZENGINE_BIN" "$IN/hzengine"; fi
# the recipe (this script's container half and the Dockerfile) from the COMMIT too, as hzengine-release.sh does: an
# uncommitted edit to either must not reach an id that ENGINE_IDS says is the commit's (review round 5)
mkdir -p "$IN/recipe"
git -C "$REPO" show "$COMMIT:reproduce/engine-ids.sh" > "$IN/engine-ids.sh"
git -C "$REPO" show "$COMMIT:reproduce/engine.Dockerfile" > "$IN/recipe/engine.Dockerfile"
TAG=hazync-engine-repro:$(sha256sum "$IN/recipe/engine.Dockerfile" | cut -c1-16)
docker image inspect "$TAG" > /dev/null 2>&1 || docker build -t "$TAG" -f "$IN/recipe/engine.Dockerfile" "$IN/recipe" >&2
# ALTHOME=1 (the F9 home-independence check) varies CARGO_HOME and HZ_BASE inside the container; its cargo cache is a
# separate volume mounted at the alt CARGO_HOME, so the check never shares state with the reference build's cache.
VOL=hazync-engine-cargo; REG=/root/.cargo/registry
[ -z "${ALTHOME:-}" ] || { VOL=hazync-engine-cargo-alt; REG=/altcargo/registry; }
[ "${HAZYNC_ENGINE_FRESH:-0}" = 1 ] && { docker volume rm -f "$VOL" > /dev/null; }
rm -rf "$OUT" && mkdir -p "$OUT"
docker run --rm -e HAZYNC_ENGINE_IN_CONTAINER=1 -e KEEP_VMEXE="${KEEP_VMEXE:-}" -e EXPORT_KEYS="${EXPORT_KEYS:-}" -e KEEP_KEYS="${KEEP_KEYS:-}" -e LAYOUT="${LAYOUT:-}" -e ALTHOME="${ALTHOME:-}" -e COMMIT="$COMMIT" -e IMAGES="${IMAGES:-core zeroconf}" -e OUT_UID="$(id -u)" -e OUT_GID="$(id -g)" \
    ${DOCKER_CPUS:+--cpus "$DOCKER_CPUS"} -v "$REPO":/src:ro -v "$IN":/in:ro -v "$OUT":/out -v "$VOL":"$REG" \
    "$TAG" bash /in/engine-ids.sh
cat "$OUT/ENGINE_IDS"
[ -z "${EXPORT_KEYS:-}" ] || cat "$OUT/ENGINE_KEYS"
