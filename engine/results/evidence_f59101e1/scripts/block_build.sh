#!/bin/bash
export PATH=/root/.cargo/bin:$PATH HOME=/root
F=/root/evidence-b3; L=$F/build.log; cd $F/repo || exit 1
say(){ echo "[$(date -u +%FT%TZ)] $*" | tee -a $L; }
for net in regtest mainnet; do say "block guest $net"; HZ_BASE=$F/base M32=$F/m32/bin OUT=$F/blockbuild JOBS=8 CARGO_BUILD_JOBS=8 bash engine/fuzz/block/build.sh $net >> $L 2>&1 && say "block $net OK" || say "BLOCK $net FAILED"; done
say BLOCK_BUILD_DONE
