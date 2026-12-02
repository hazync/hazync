#!/bin/sh
# The engine board's spine verifier for hazync-offsite-proofs.py spine --verify (hazync-engine-offsite-spine*.service;
# installed as /usr/local/sbin/hazync-engine-verify-spine; NOT INSTALLED until the engine board goes live): exit 0 only
# when the HZE1 proof verifies under the board's pinned key AND is anchored on the genesis state (`verify-any <proof> 1`:
# the host refuses a proof whose anchor is not the digest of genesis). One argument, as hazync-verify takes.
# Differs from deploy/libzync/hazync-lz-verify-spine.sh in the host (the engine coordinator's) and in needing the key:
# the engine host reads engine proofs only under HAZYNC_ENGINE_VK + HAZYNC_ENGINE_VK_PIN (board.env, the calling unit's
# EnvironmentFile); without them it is said here, not left to the host's refusal.
[ $# -eq 1 ] || { echo "usage: hazync-engine-verify-spine <spine proof>" >&2; exit 2; }
[ -n "${HAZYNC_ENGINE_VK:-}" ] && [ -n "${HAZYNC_ENGINE_VK_PIN:-}" ] || {
    echo "hazync-engine-verify-spine: HAZYNC_ENGINE_VK and HAZYNC_ENGINE_VK_PIN are not set (EnvironmentFile=/etc/hazync-engine/board.env)" >&2; exit 2; }
exec "${HAZYNC_HOST:-/opt/hazync-engine/bin/host}" verify-any "$1" 1
