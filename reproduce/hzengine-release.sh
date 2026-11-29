#!/bin/bash
# hzengine-release.sh [--out DIR] [--rev REV] [--pin-lock]: the RELEASE hzengine (the OpenVM prover, engine/host) of a
# COMMIT, Linux x86_64, CPU and CUDA 12.9, built in reproduce/hzengine.Dockerfile (engine/RELEASE_TOOLING.md):
#   DIR/hazync-engine-x86_64-linux-gnu        cargo build --release --locked
#   DIR/hazync-engine-x86_64-linux-gnu-cuda   the same with --features cuda, CUDA_ARCH below, the CUDA runtime static
#   DIR/SHA256SUMS, DIR/HZENGINE_BUILD        their hashes; what built them (commit, toolchains, patches, lock, archs)
# (default DIR reproduce/out-hzengine). VARIANTS="cpu cuda" (default both) picks which.
#
# What fixes the bytes:
#   - the commit's tracked files (`git archive`: uncommitted edits never reach the binary) at /root/hzengine-kit, HOME
#     /root, the OpenVM trees at /root/openvm-src: every path a binary records (debug info, panic locations, cargo's
#     -C metadata of path dependencies) is the same on every machine;
#   - OpenVM v2.1.0 and stark-backend v2.1.0 fetched by engine/scripts/openvm_src.sh (each refused unless it is the
#     pinned commit, the one engine/host/Cargo.lock names), with EVERY engine/ci/*.patch applied, as
#     engine/ci/openvm-patches.sh does for the Windows build. None is MSVC-only in content: stark-backend-pascal.patch
#     (Pascal's 64 KB shared memory, the VPMM reservation, the unfused path's race), openvm-msvc.patch's histogram.cuh
#     (sm_61 has no __match_any_sync: without it the sm_61 code does not compile), its std::array and member-assignment
#     rewrites (portable C++, the same values) and its build.rs change (GCC's warning flag kept when the target is not
#     MSVC). engine/ci/msvc_builtins.h is MSVC-only and is not used here;
#   - the lock: engine/host/Cargo.lock with those crates as path patches is reproduce/engine-locks/hzengine-release.Cargo.lock,
#     re-derived in every build and REFUSED when it differs (engine/host/Cargo.lock moved: re-pin with --pin-lock,
#     which writes DIR/hzengine-release.Cargo.lock to commit and builds nothing), then cargo --locked;
#   - jemalloc's configure-time probes of the BUILD machine, fixed (tikv-jemalloc-sys: JEMALLOC_SYS_WITH_LG_*): it
#     ran a cpuid test for the virtual address width, so the laptop (48 bits) and hazync-coord (57 bits) built
#     different allocators (measured 28.11.2026: .bss 2,140,528 vs 305,520 B, every code section shifted). 48 is
#     jemalloc's own x86_64 default without the probe and what Linux gives a process unless it asks for more; page 4 KiB,
#     huge page 2 MiB;
#   - hzengine's own crate in ONE codegen unit (--config, the release build only): with the default 16, rustc's
#     ThinLTO between them names the functions it promotes `.llvm.<module hash>`, and two of those hashes changed
#     from build to build with the same machine code (measured 28.11.2026: three builds, three .symtab/.strtab, every
#     other section identical). One unit has nothing to promote;
#   - nvcc's temporary names and random symbol names, fixed by reproduce/hzengine-nvcc.sh (the image's nvcc);
#   - CUDA_ARCH 61,70,75,80,86,89,90,120 (engine-windows.yml's default: Pascal to Blackwell, sm_90 for the H100; openvm-cuda-builder adds PTX for the
#     string-largest arch, compute_90, in the modules that carry PTX) and
#     NVCC_THREADS=4, never the machine's core count (nvcc's -t flag).
# CARGO_BUILD_JOBS (passed through) and DOCKER_CPUS (docker run --cpus) only spread the work. Needs docker and the network (crates, OpenVM).
# Cargo caches volumes hazync-hzengine-cargo-{registry,git} keep downloads between runs (downloads only: every file
# is checked against the lock); HAZYNC_HZENGINE_FRESH=1 starts from empty ones.
set -euo pipefail
SELF=$(realpath "${BASH_SOURCE[0]}")
REPO=$(cd "$(dirname "$SELF")/.." && pwd)
CUDA_ARCH_PIN=61,70,75,80,86,89,90,120
NVCC_THREADS_PIN=4
if [ -n "${HAZYNC_HZENGINE_IN_CONTAINER:-}" ]; then
    [ -f /etc/hazync-hzengine-build-container ] || { echo "$0: not the build container" >&2; exit 1; }
    t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
    K=/root/hzengine-kit; O=/root/openvm-src; T=/root/hzengine-target
    rm -rf "$K" "$O" "$T" /out/*; mkdir -p "$K" /out
    tar -x -f /in/src.tar -C "$K"
    say "commit $COMMIT (git archive); rustc $(rustc --version | cut -d' ' -f2); $(nvcc --version | grep -o 'release [0-9.]*, V[0-9.]*')"
    mapfile -t PATCHES < <(ls "$K"/engine/ci/*.patch | sort)
    OVM_CACHE=/root/openvm-clone "$K/engine/scripts/openvm_src.sh" "$O" "${PATCHES[@]}" > /root/openvm-src.log 2>&1 \
        || { cat /root/openvm-src.log >&2; exit 1; }
    grep '^applied\|^OPENVM_SRC_OK' /root/openvm-src.log
    H=$K/engine/host
    mkdir -p "$H/.cargo"; : > "$H/.cargo/config.toml"
    # [patch] entries for EVERY crate the host's lock takes from each repo (openvm-cuda-common declares `links`, so a
    # mix of patched and git copies would not resolve) and for no other: cargo writes unused patches to the lock in
    # an order that changes from run to run (measured 28.11.2026: two runs, two orders), so there must be none.
    patches() { # <git url> <crate dirs...>
        local url=$1 used; shift
        used=$(awk -v u="git+$url" '/^name = /{n=$3} /^source = /{if (index($3, "\"" u "?") == 1) print n}' "$H/Cargo.lock" | tr -d '"' | sort -u)
        echo "[patch.\"$url\"]"
        find "$@" -name Cargo.toml -not -path "*/target/*" -not -path "*/tests/*" -not -path "*/programs/*" \
             -not -path "*/examples/*" -not -path "*/benches/*" -not -path "*/benchmarks/*" | sort | while read -r f; do
            n=$(sed -n '/^\[package\]/,/^\[/{s/^name = "\(.*\)"/\1/p}' "$f" | head -1)
            if [ -n "$n" ] && /usr/bin/grep -qx -- "$n" <<< "$used"; then echo "$n = { path = \"${f%/Cargo.toml}\" }"; fi
        done
        # every crate the lock takes from the repo must have been found in the tree
        for n in $used; do /usr/bin/grep -q "^$n = " "$H/.cargo/config.toml" || echo "$n = MISSING"; done
    }
    { patches https://github.com/openvm-org/stark-backend.git "$O/stark-backend/crates"
      patches https://github.com/openvm-org/openvm.git "$O/openvm/crates" "$O/openvm/extensions" "$O/openvm/guest-libs"; } >> "$H/.cargo/config.toml"
    say "patch entries: $(grep -c ' = { path' "$H/.cargo/config.toml")"
    ! /usr/bin/grep -q ' = MISSING$' "$H/.cargo/config.toml" || { /usr/bin/grep ' = MISSING$' "$H/.cargo/config.toml" >&2; echo "crates of the lock not in the OpenVM trees" >&2; exit 1; }
    # the lock: the host's with the patched crates (cargo moves only those entries), against the pinned one
    (cd "$H" && cargo metadata --format-version 1 > /dev/null 2> /root/lock.log) || { cat /root/lock.log >&2; exit 1; }
    PIN=$K/reproduce/engine-locks/hzengine-release.Cargo.lock
    if [ "${PIN_LOCK:-0}" = 1 ]; then
        cp "$H/Cargo.lock" /out/hzengine-release.Cargo.lock
        say "--pin-lock: wrote DIR/hzengine-release.Cargo.lock ($(sha256sum "$H/Cargo.lock" | cut -c1-16)); commit it as reproduce/engine-locks/hzengine-release.Cargo.lock (nothing built)"
        chown -R "${OUT_UID:-0}:${OUT_GID:-0}" /out; exit 0
    elif [ ! -f "$PIN" ]; then
        echo "no $PIN in the commit: derive it with --pin-lock" >&2; exit 1
    elif ! cmp -s "$PIN" "$H/Cargo.lock"; then
        echo "engine/host/Cargo.lock with the patched crates is not the pinned reproduce/engine-locks/hzengine-release.Cargo.lock" >&2
        diff "$PIN" "$H/Cargo.lock" | head -20 >&2
        echo "(engine/host/Cargo.lock moved: re-pin with --pin-lock)" >&2; exit 1
    fi
    cp "$H/Cargo.lock" /root/lock.used
    # build <variant> <asset> [cargo args]: the whole log is kept and grepped (a failed cargo log's tail is warnings)
    build() {
        local v=$1 asset=$2; shift 2
        (cd "$H" && CARGO_TARGET_DIR=$T/$v JEMALLOC_SYS_WITH_LG_VADDR=48 JEMALLOC_SYS_WITH_LG_PAGE=12 JEMALLOC_SYS_WITH_LG_HUGEPAGE=21 \
             cargo build --release --locked --config 'profile.release.package.hazync-engine.codegen-units=1' "$@" > "/root/build-$v.log" 2>&1) || {
            sed 's/\x1b\[[0-9;]*m//g' "/root/build-$v.log" | grep -n -E '^error|error:|fatal|Killed' | head -40 >&2
            echo "$v build failed (log /root/build-$v.log in the container)" >&2; exit 1; }
        cmp -s /root/lock.used "$H/Cargo.lock" || { echo "$v build changed the lock" >&2; exit 1; }
        install -m 0755 "$T/$v/release/hzengine" "/out/$asset"
        say "$v built: $(sha256sum "/out/$asset" | cut -c1-16) ($(stat -c%s "/out/$asset") B)"
    }
    for v in ${VARIANTS:-cpu cuda}; do
        case $v in
            cpu) build cpu hazync-engine-x86_64-linux-gnu
                 /out/hazync-engine-x86_64-linux-gnu --help > /dev/null ;;
            cuda) CUDA_ARCH=$CUDA_ARCH_PIN NVCC_THREADS=$NVCC_THREADS_PIN CUDA_PATH=/usr/local/cuda CUDA_LIB_DIR=/usr/local/cuda/hzlink \
                      build cuda hazync-engine-x86_64-linux-gnu-cuda --features cuda
                  # the loader finds every library with the driver's libcuda.so.1 present (the stub stands in: no GPU
                  # here). It cannot RUN here: openvm-cuda-common's start-up constructor sets up the device memory
                  # pool and aborts without a device (measured 28.11.2026 with the stub)
                  mkdir -p /root/stub1 && ln -sf /usr/local/cuda/lib/stubs/libcuda.so /root/stub1/libcuda.so.1
                  libs=$(LD_TRACE_LOADED_OBJECTS=1 LD_LIBRARY_PATH=/root/stub1 /out/hazync-engine-x86_64-linux-gnu-cuda)
                  ! /usr/bin/grep -q "not found" <<< "$libs" || { echo "$libs" >&2; echo "the CUDA build needs a library the hosts lack" >&2; exit 1; } ;;
            *) echo "VARIANTS: cpu and/or cuda, not '$v'" >&2; exit 1 ;;
        esac
        echo "$v needs: $(readelf -d "/out/hazync-engine-x86_64-linux-gnu$([ "$v" = cuda ] && echo -cuda)" | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p' | tr '\n' ' ')"
    done
    { echo "commit $COMMIT"
      echo "image reproduce/hzengine.Dockerfile + hzengine-nvcc.sh $DOCKERFILE_SHA256"
      echo "rustc $(rustc --version)"
      echo "nvcc $(nvcc --version | grep -o 'V[0-9][0-9.]*')"
      echo "cuda_arch $CUDA_ARCH_PIN nvcc_threads $NVCC_THREADS_PIN"
      echo "openvm $(sed -n 's/^OPENVM_SRC_OK [^ ]* //p' /root/openvm-src.log)"
      for p in "${PATCHES[@]}"; do echo "patch $(basename "$p") $(sha256sum "$p" | cut -c1-64)"; done
      echo "lock $(sha256sum /root/lock.used | cut -c1-64)"; } > /out/HZENGINE_BUILD
    (cd /out && sha256sum hazync-engine-x86_64-linux-gnu* > SHA256SUMS)
    chown -R "${OUT_UID:-0}:${OUT_GID:-0}" /out
    exit 0
fi
OUT=$REPO/reproduce/out-hzengine; REV=HEAD; PIN_LOCK=0
while [ $# -gt 0 ]; do case $1 in
    --out) OUT=$(realpath -m "$2"); shift 2;; --rev) REV=$2; shift 2;; --pin-lock) PIN_LOCK=1; shift;;
    *) echo "usage: $0 [--out DIR] [--rev REV] [--pin-lock]" >&2; exit 1;; esac; done
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] || echo "note: the checkout has uncommitted changes; the build uses the commit ($REV, git archive)" >&2
COMMIT=$(git -C "$REPO" rev-parse --verify "$REV^{commit}")
IN=$(mktemp -d); trap 'rm -rf "$IN"' EXIT
git -C "$REPO" archive --format=tar "$COMMIT" > "$IN/src.tar"
# the image of the COMMIT's Dockerfile (the one HZENGINE_BUILD names), not the working tree's
git -C "$REPO" show "$COMMIT:reproduce/hzengine.Dockerfile" > "$IN/hzengine.Dockerfile"
git -C "$REPO" show "$COMMIT:reproduce/hzengine-nvcc.sh" > "$IN/hzengine-nvcc.sh"
DSHA=$(cat "$IN/hzengine.Dockerfile" "$IN/hzengine-nvcc.sh" | sha256sum | cut -c1-64)
TAG=hazync-hzengine-build:${DSHA:0:16}
docker image inspect "$TAG" > /dev/null 2>&1 || docker build -t "$TAG" -f "$IN/hzengine.Dockerfile" "$IN" >&2
[ "${HAZYNC_HZENGINE_FRESH:-0}" = 1 ] && docker volume rm -f hazync-hzengine-cargo-registry hazync-hzengine-cargo-git > /dev/null
mkdir -p "$OUT" && rm -rf "${OUT:?}"/*
docker run --rm -e HAZYNC_HZENGINE_IN_CONTAINER=1 -e COMMIT="$COMMIT" -e DOCKERFILE_SHA256="$DSHA" -e PIN_LOCK="$PIN_LOCK" \
    -e VARIANTS="${VARIANTS:-cpu cuda}" -e OUT_UID="$(id -u)" -e OUT_GID="$(id -g)" \
    ${CARGO_BUILD_JOBS:+-e "CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS"} ${DOCKER_CPUS:+--cpus "$DOCKER_CPUS"} \
    -v "$IN":/in:ro -v "$OUT":/out -v hazync-hzengine-cargo-registry:/root/.cargo/registry -v hazync-hzengine-cargo-git:/root/.cargo/git \
    "$TAG" bash -c 'tar -x -O -f /in/src.tar reproduce/hzengine-release.sh > /root/hzengine-release.sh && bash /root/hzengine-release.sh'
[ "$PIN_LOCK" = 0 ] || { echo "wrote $OUT/hzengine-release.Cargo.lock"; exit 0; }
# the hosts' glibc floor, checked here (the checker is the checkout's)
for f in "$OUT"/hazync-engine-x86_64-linux-gnu*; do "$REPO/scripts/check-glibc-floor.sh" "$f"; done
# no test-only forge build ships (feature r41-forge, review R4-1's negative control: it skips the host's constant
# check): its env var name is compiled in only with the feature (review round 5)
for f in "$OUT"/hazync-engine-x86_64-linux-gnu*; do
    if LC_ALL=C /usr/bin/grep -q -a HZ_R41_FORGE "$f"; then echo "$f was built with the test-only r41-forge feature: refused" >&2; exit 1; fi
done
# the CUDA build holds code for EVERY pinned architecture in every module, and no system-scope atomic (the Windows
# driver refuses a whole module over one, hazync#727): read from the binary itself (review round 5)
if [ -e "$OUT/hazync-engine-x86_64-linux-gnu-cuda" ]; then
    arch=$(awk '$1 == "cuda_arch" {print $2}' "$OUT/HZENGINE_BUILD")
    [ -n "$arch" ] || { echo "HZENGINE_BUILD names no cuda_arch" >&2; exit 1; }
    python3 "$REPO/scripts/gpu_code_archs.py" "$OUT/hazync-engine-x86_64-linux-gnu-cuda" --require "$arch" > "$OUT/.gpu_code_archs.log" 2>&1 \
        || { tail -5 "$OUT/.gpu_code_archs.log" >&2; echo "the CUDA build lacks an architecture or has a system-scope atomic" >&2; exit 1; }
    rm -f "$OUT/.gpu_code_archs.log"
    echo "gpu_code_archs: every module holds $arch; no system-scope atomics"
fi
cat "$OUT/HZENGINE_BUILD" "$OUT/SHA256SUMS"
