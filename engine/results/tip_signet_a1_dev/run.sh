#!/bin/bash
# dev-mode (HAZYNC_ENGINE_DEV=1: executions, no proofs) of the A1 chain: block A anchored (a leaf, base step on prep S(A-1)),
# block A+1 chained (HAZYNC_LEAF_PREV = block A s output: a recursive step), then two refusals.
set -u
A=${1:?}; B=$((A + 1)); L=/root/signet-prep/leaves; H=/root/a1-agent/dist/hazync-host-x86_64-linux-gnu-signet
export HAZYNC_ENGINE=/root/a1-agent/hzengine-cpu HAZYNC_ENGINE_KEYS=/root/a1-agent/keys-signet-meter HAZYNC_ENGINE_DEV=1
unset HAZYNC_ENGINE_GPUS HAZYNC_LEAF_PREV
cd /root/a1-agent/dev || exit 1
cp $L/leaf_$A.bin $L/leaf_$B.bin $L/leaf_$((B + 1)).bin .
rm -rf a b neg1 neg2
s=$(date +%s); HAZYNC_LEAF_BUNDLE=$PWD/leaf_$A.bin taskset -c 8-15 nice -n 10 $H libzync-prove-range $A $A a leaf a > a.log 2>&1; echo "ANCHORED $A rc=$? $(( $(date +%s) - s )) s"
s=$(date +%s); HAZYNC_LEAF_BUNDLE=$PWD/leaf_$B.bin HAZYNC_LEAF_PREV=$PWD/a/block_$A.ovm taskset -c 8-15 nice -n 10 $H libzync-prove-range $B $B b leaf b > b.log 2>&1; echo "CHAINED $B rc=$? $(( $(date +%s) - s )) s"
# refusal 1: the chain proof up to A offered for block B+1 (a gap)
HAZYNC_LEAF_BUNDLE=$PWD/leaf_$((B + 1)).bin HAZYNC_LEAF_PREV=$PWD/a/block_$A.ovm taskset -c 8-15 $H libzync-prove-range $((B + 1)) $((B + 1)) neg1 leaf neg1 > neg1.log 2>&1; echo "NEG1 gap rc=$?"
# refusal 2: a proof whose state is not prep s S(A) (one byte of the journal changed)
mkdir -p negp && cp a/block_$A.ovm.proof.json negp/p.proof.json && python3 -c "import sys; b=bytearray(open(sys.argv[1],\"rb\").read()); b[200]^=1; open(sys.argv[2],\"wb\").write(b)" a/block_$A.ovm.journal negp/p.journal
HAZYNC_LEAF_BUNDLE=$PWD/leaf_$B.bin HAZYNC_LEAF_PREV=$PWD/negp/p taskset -c 8-15 $H libzync-prove-range $B $B neg2 leaf neg2 > neg2.log 2>&1; echo "NEG2 altered prev rc=$?"
echo DEV_DONE
