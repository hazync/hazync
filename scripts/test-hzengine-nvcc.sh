#!/bin/bash
# test-hzengine-nvcc.sh [--control]: reproduce/hzengine-nvcc.sh (the release hzengine build's nvcc) seeds every compile
# it passes on and REFUSES what it cannot seed (review round 5), against a fake nvcc that records its arguments.
#   - `-o FILE` compiles run with --frandom-seed=FILE and a keep directory; queries (--version, -E to stdout) pass as is;
#   - --output-file, -o=FILE, -oFILE, -odir, --options-file / -optf, a trailing -o, two -o, and a compile with no -o
#     are refused (exit 2) and never reach nvcc.
# --control cuts the refusals out (refuse() returns): the refused cases then reach nvcc unseeded and must fail; it
# exits 0 when they all do (CONTROL OK), 1 when the test would prove nothing.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cat > "$T/nvcc" <<EOF
#!/bin/bash
printf '%s\n' "\$*" > "$T/called"
EOF
chmod +x "$T/nvcc"
sed "s|/usr/local/cuda/bin/nvcc|$T/nvcc|g" reproduce/hzengine-nvcc.sh > "$T/wrap"
[ "${1:-}" = --control ] && sed -i 's|^refuse() {.*|refuse() { return 0; }|' "$T/wrap"
grep -q "$T/nvcc" "$T/wrap" && ! grep -q /usr/local/cuda/bin/nvcc "$T/wrap" || { echo "could not point the wrapper at the fake nvcc"; exit 1; }
fail=0
# seeded <args...>: passed on, with the output as the seed and a keep directory
seeded() {
    rm -f "$T/called"; rc=0; bash "$T/wrap" "$@" 2> "$T/err" || rc=$?
    local out=''; local p=''; for a in "$@"; do [ "$p" = -o ] && out=$a; p=$a; done
    if [ "$rc" = 0 ] && [ -f "$T/called" ] && grep -q -- "--frandom-seed=$out -keep -keep-dir /tmp/hznvcc\." "$T/called"; then
        echo "ok    seeded:  $*"
    else echo "FAIL  seeded:  $* (rc $rc, called: $(cat "$T/called" 2>/dev/null))"; fail=$((fail + 1)); fi
}
# passed <args...>: a query, passed on unchanged
passed() {
    rm -f "$T/called"; rc=0; bash "$T/wrap" "$@" 2> "$T/err" || rc=$?
    if [ "$rc" = 0 ] && [ "$(cat "$T/called" 2>/dev/null)" = "$*" ]; then echo "ok    passed:  $*"
    else echo "FAIL  passed:  $* (rc $rc, called: $(cat "$T/called" 2>/dev/null))"; fail=$((fail + 1)); fi
}
# refused <args...>: exit 2, a message, nvcc never run
refused() {
    rm -f "$T/called"; rc=0; bash "$T/wrap" "$@" 2> "$T/err" || rc=$?
    if [ "$rc" = 2 ] && [ ! -f "$T/called" ] && grep -q '^hzengine-nvcc: refused' "$T/err"; then echo "ok    refused: $*"
    else echo "FAIL  refused: $* (rc $rc, called: $(cat "$T/called" 2>/dev/null))"; fail=$((fail + 1)); fi
}
# the forms the release build uses (cc and openvm-cuda-builder: `-o <obj> -c <src>`, the device link with -o)
seeded -ccbin=c++ -Xcompiler -O3 -o /out/a.o -c a.cu
seeded -c a.cu -o /out/b.o --std=c++17
seeded -dlink -o /out/dlink.o /out/a.o /out/b.o
seeded -E -o /out/a.ii a.cu
passed --version
passed -E a.cu
passed -V
passed --list-gpu-arch
refused -c a.cu --output-file /out/a.o
refused -c a.cu --output-file=/out/a.o
refused -c a.cu -o=/out/a.o
refused -c a.cu -o/out/a.o
refused -c a.cu -odir /out
refused -c a.cu --output-directory=/out
refused -optf opts.txt
refused --options-file opts.txt
refused -c a.cu -o
refused -c a.cu -o /out/a.o -o /out/b.o
refused -c a.cu
refused a.cu
if [ "${1:-}" = --control ]; then
    # every refused case must now fail (12 of them)
    if [ "$fail" -ge 12 ]; then echo "CONTROL OK: $fail cases fail without the refusals, as they must"; exit 0; fi
    echo "CONTROL BROKEN: only $fail failed -- this test proves nothing"; exit 1
fi
if [ "$fail" = 0 ]; then echo "HZENGINE_NVCC_OK"; exit 0; fi
echo "HZENGINE_NVCC_FAILED $fail"; exit 1
