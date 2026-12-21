# rc.1 Windows GPU prove — ROADMAP 2.9 gate

**Result: PASS.** The rc.1 Windows CUDA engine proved a real mainnet block on a real
Windows GPU, and the proof verifies on an independent Linux machine against the pinned
f59101e1 image.

Date: 13.12.2026.

## Environment (the real Windows GPU box)
- A rented Windows desktop (Xesktop), Windows 10 22H2 (10.0.19045.6466).
- GPU: **NVIDIA RTX PRO 6000 Blackwell Server Edition**, 96 GiB, driver **595.97**, compute cap 12.0 (sm_120).
- Reached over Xesktop (RDP-only) via a reverse SSH tunnel through hazync-proof; torn down after.

## Binaries & keys (all matched the signed beta.3 manifest / rc.1 records)
- Engine: `hazync-engine-x86_64-windows-cuda.zip` sha256 `bf2c72469ffdfba0f07b2f15292b7d295f94c243815b188f32671900eae7b260` (= SHA256SUMS.txt, GPG-signed) → `hzengine.exe`.
- Keys: `hazync-keys-core.tar.gz` sha256 `812b5c70c7cfd7145fd85351ce6c4fa500ef10fa3034f330a38dec7ba116c39b`.
  - `vk.bin` sha256 `69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea` = the pinned core vk.
  - `image.json` exe `3be4f413…` / vm `00e00077…` → image id **f59101e1…** (the rc proving image).

## Block proved
- Height **400,000** (mainnet), export taken from the f59101e1 era bundle (MANIFEST image f59101e1, hzengine a0e14c3e).
- Command: `hzengine.exe prove-block --dir keys --export blkin\h400000 --out block --verify-each`

## Prove (on the Windows GPU)
- `PROVE_RC 0`, wall **96.3 s** (compute 93.3 s: leaves 69.2 s + aggregate 23.5 s).
- 3 chunks + trie, all proved; each component journal **r0 IDENTICAL** to the reference (see REPORT.txt).
- aggregate: 4 children verified in-guest; journal 4368 B sha256 `d3984b92b5bb833ee6f653501a3e978bfa0d23699e8934d005e90625c6dac541`.
- Self-verified on the box: `final proof verified in 0.02 s`.
- No "Rust cannot catch foreign exceptions" abort — the OpenVM CUDA path works on native Windows + Blackwell.

## Independent Linux verification
- `hzengine (linux) verify --dir keys-core --proof block` → `verify: OK (0.06 s)`,
  journal 4368 B sha256 `d3984b92b5bb833ee6f653501a3e978bfa0d23699e8934d005e90625c6dac541`
  — **identical** to the Windows-reported journal, checked against agg.vk + baseline + image.

## Artifacts here
- `block.proof.json` (546,306 B) — the aggregate block proof produced on Windows.
- `block.journal` (4,368 B) — its public journal.
- `REPORT.txt` — per-component timings + journal shas (all r0 IDENTICAL).
- `block_prove.log` — full prove transcript (9,062 lines).
