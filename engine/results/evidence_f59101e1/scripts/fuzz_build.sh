#!/bin/bash
# fuzz_build.sh: every short-rerun harness at f253f0d1 (beta.3, core image f59101e1), the same steps as
# /root/fuzz-3f300611/fuzz_build.sh, plus the block-level differential's native guests (engine/fuzz/block/build.sh)
# with an extracted 32-bit toolchain.
set -u
export PATH=/root/.cargo/bin:$PATH HOME=/root CARGO_BUILD_JOBS=8
F=/root/evidence-b3; R=$F/repo; L=$F/build.log
say(){ echo "[$(date -u +%FT%TZ)] $*" | tee -a $L; }
cd $R || exit 1
say "base.sh"; bash engine/guest/base.sh $F/base >> $L 2>&1 && say "base OK" || { say "BASE FAILED"; exit 1; }
say "sigbatch"; (cd engine/fuzz/sigbatch && cargo build --release >> $L 2>&1) && say "sigbatch OK" || say "SIGBATCH FAILED"
for v in plain asan; do say "native $v"; HZ_BASE=$F/base OUT=$F/native-$v bash engine/fuzz/native/build.sh $v >> $L 2>&1 && say "native $v OK" || say "NATIVE $v FAILED"; done
python3 engine/fuzz/native/mkcorpus.py --txs prover/block_*.json > $F/txs.hex 2>>$L; say "txs.hex $(wc -l < $F/txs.hex) lines"
python3 engine/fuzz/native/mkcorpus.py prover/block_*.json > $F/realvector.in 2>>$L; say "realvector.in $(wc -l < $F/realvector.in) lines"
# 32-bit toolchain for the block fuzzer (no gcc-multilib on this box; nothing installed system-wide)
M=$F/m32
if [ ! -x $M/bin/m32-gcc ]; then
  mkdir -p $M/debs $M/root $M/bin
  (cd $M/debs && apt-get download libc6-dev-i386 lib32gcc-13-dev lib32stdc++-13-dev libc6-i386 lib32gcc-s1 lib32stdc++6 >> $L 2>&1)
  for d in $M/debs/*.deb; do dpkg-deb -x $d $M/root; done
  G=$M/root/usr/lib/gcc/x86_64-linux-gnu/13/32
  for c in gcc g++; do
    cat > $M/bin/m32-$c <<W
#!/bin/bash
exec /usr/bin/$c -m32 -isystem $M/root/usr/include/i386-linux-gnu -idirafter /usr/include/x86_64-linux-gnu -B$M/root/usr/lib32 -B$G -L$G -L$M/root/usr/lib32 "\$@"
W
    chmod +x $M/bin/m32-$c
  done
fi
say "m32 $(ls $M/debs | tr '\n' ' ')"
rustup target list --installed | grep -q i686-unknown-linux-gnu || rustup target add i686-unknown-linux-gnu >> $L 2>&1
for net in regtest mainnet; do
  say "block guest $net"
  HZ_BASE=$F/base M32=$M/bin OUT=$F/blockbuild JOBS=8 CARGO_BUILD_JOBS=8 bash engine/fuzz/block/build.sh $net >> $L 2>&1 && say "block $net OK" || say "BLOCK $net FAILED"
done
say "BUILD_DONE"
