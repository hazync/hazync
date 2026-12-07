#!/bin/bash
# container build of f253f0d1 images (reference layout), keys kept, for the beta.3 evidence
cd /root/evidence-b3/repo || exit 1
DOCKER_CPUS=8 KEEP_KEYS=1 IMAGES="core core-signet core-selftest core-signet-selftest core-meter core-regtest-meter" reproduce/engine-ids.sh --out /root/evidence-b3/ids
echo "IDS exit $?"
