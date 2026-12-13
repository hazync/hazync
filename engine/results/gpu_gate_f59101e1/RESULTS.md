# The Linux GPU gate on the rc.1 binaries (12.12.2026)

The release rule: the exact release binaries prove real blocks on a real Linux GPU, Blackwell included, before a release
(engine/RELEASE_PLAN.md, "GPU gate"). Here: the rc.1 CUDA hzengine (reproduce/hzengine.expected
`b4380bab...`) and the core image f59101e1 / pin 69ed5f10 (reproduce/engine-release.tsv), staged from the release commit
166a391d, on a Blackwell card and an Ampere one in parallel. Every proof was verified again on the laptop with the
release verifier (reproduce/verifiers.expected `1b21abf1...`) under the published record.

This supersedes two earlier gate runs that are no longer on the shipped bytes: gpu_gate_08f9e2fe (01.12.2026, the old
core image b65280b6), and a 11.12.2026 run on the same image f59101e1 but at commit e64c2029, whose CUDA hzengine was
13b07d70 — before hazync#860 (hide the dev-only `wasm-inputs` from `--help`) rebuilt the engine to b4380bab and hazync#864
added the verifier's `--version`. Neither change touches the proving or verification path or the guest image, but the
recorded binary hashes moved, so the gate was re-run on the exact rc.1 bytes. GATE PASS; the machine-readable record is
gate-report.json (and gate.log is the run's own log).

## Block 170 and the header chain 0..975,278

Both entries are engine/gpu-gate/GATE's: block 170 from an engine export (`hzengine prove-block`, then `hzengine pack`
to the HZE1 file a reader verifies), and the whole header chain from genesis as the headers zAPP's guest reads it. The
laptop verified each HZE1 file with the staged verifier for its kind — hazync-verify for the block, hazync-zapp-headers
for the chain — under the published record (f59101e1 / 69ed5f10 for the block, the headers record 77d89201 / 85606113
for the chain).

| card | $/hr | block 170 prove | header chain prove | vs this card's reference |
|---|---|---|---|---|
| RTX PRO 6000 Blackwell Workstation Edition | 2.79 | 8.8 s | 286.2 s | 1.068x (268.0 s) |
| RTX A6000 (Ampere) | 0.69 | 18.0 s | 702.1 s | 0.972x (722.0 s) |

Block 170 verifies as SWIFTSYNC_VERIFY_DEMO (from the given anchor only: it is below Core's minimum chainwork and the
pinned checkpoint, as every early-height block is). The header chain verifies as SWIFTSYNC_VERIFY_CURRENT to tip 975,278
`00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3` (MMR root `bb22154abf3cf886ebcb512fc0901401fb9ae8362b9f40e6c7b09711a8ceb29a`),
the same tip, chainwork and MMR root the earlier runs reached. Both pods were harvested and terminated. Total about
$0.82.

## Not covered here

Windows: the Windows build is proved on a real card separately (engine/RELEASE_PLAN.md, the Windows gate), not in this
Linux run.
