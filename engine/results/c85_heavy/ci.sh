#!/bin/bash
# C8.5 local CI of the heavy jobs on hazync-coord: engine/results/ci_local/runci.py over a fresh detached tree of REV,
# <= 4 cores (taskset; DOCKER_CPUS for the containers), each job in order as CI's needs order them.
# usage: ci.sh <rev> <jobs comma-separated> [event]
set -uo pipefail
REV=${1:?rev}; JOBS=${2:?jobs}; EV=${3:-push}
W=/root/c85; C=$W/ci; mkdir -p $C/logs $C/shim; cd $W || exit 1
git -C repo fetch -q origin c85-heavy
T=$C/tree; if [ ! -d $T/.git ]; then git clone -q repo $T; fi
git -C $T fetch -q $W/repo "$REV" && git -C $T checkout -q -f --detach FETCH_HEAD && git -C $T clean -ffdxq -e target -e hosts  # -ff: nested git checkouts (core-src) too
echo "tree $(git -C $T log --oneline -1 | cut -c1-90)"
cp $T/engine/results/ci_local/shim/sudo $C/shim/sudo
printf '#!/bin/bash\nif [ "$1" = update ]; then echo "[shim] skipped: rustup $*" >&2; exit 0; fi\nexec /root/.cargo/bin/rustup "$@"\n' > $C/shim/rustup
chmod +x $C/shim/*
source ~/.cargo/env
export DOCKER_CPUS=4 RUNCI_EVENT=$EV
for j in ${JOBS//,/ }; do
  while :; do l=$(cut -d' ' -f1 /proc/loadavg); awk -v l=$l 'BEGIN{exit !(l<10)}' && break; sleep 60; done
  echo "== $j $(date +%T)"
  taskset -c 0-3 python3 $T/engine/results/ci_local/runci.py $T $C "$j" 21600
done
echo CI_DONE
