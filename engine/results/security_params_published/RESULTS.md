# Security parameters on the published images (ROADMAP 4.4; 02.12.2026)

The 27.11 measurement (engine/results/security_params) redone on the keys v1.0.0-beta.1 actually publishes: the eight
`hazync-keys-<image>.tar.gz` of the release (built at commit 3f300611, per hazync-engine-build.txt beside them on the
release box, /root/hz-beta1/dist), not a local or S1 keygen.

## How

- Calculator: `engine/host/examples/soundness.rs`, unchanged since 27.11 (stark-backend's own
  `SoundnessCalculator::calculate_from_vk` on every verifying key in `sdk.pk`, plus the pinned `vk.bin` decoded as
  every reader decodes it). Built at the release commit 3f300611 with `--locked`: OpenVM v2.1.0 (05f3b73e),
  stark-backend v2.1.0 (a6b4761a), the same versions and settings as 27.11 and 01.12.
- Script: `run.sh` (this dir). For each line of reproduce/engine-release.tsv it unpacks the released tarball, checks
  SHA-256(vk.bin) against the key pin and SHA-256(exe || vm) from image.json against the image id (it stops on any
  mismatch), then runs the calculator on the keys dir and its vk.bin. Output: `soundness_published.out`.
- Run on hazync-coord, CPUs 0-7, nice 10, from /root/hz-beta1/dist/hazync-keys-*.tar.gz. Every pin and every image
  id matched the tsv.

## Results

| image | network | image id | key pin (SHA-256 vk.bin) | app VM | leaf | internal (for leaf) | internal recursive | deferral leaf / internal / internal rec. / hook | deferral agg leaf / internal rec. | reader's key (vk.bin) |
|---|---|---|---|---|---|---|---|---|---|---|
| core | mainnet | b65280b6 | 550a26cf | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| core-signet | signet | 4d7e85ba | b85307ad | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| zeroconf | mainnet | 60f49da3 | 800604f3 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| hints | mainnet | 4b871b42 | 66ef9c74 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| utreexo | mainnet | c43609d5 | 5cb55df3 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| utreexo-tip | mainnet | 15b04231 | 255e13c9 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| headers | mainnet | 77d89201 | 85606113 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| handover-verifier | mainnet | 0559de2b | d84f320d | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |

88 keys (11 per image), 24 at 100.0 bits and 64 at 100.1; none below. The per-component figures, AIR counts,
constraints, interactions, columns and stacked heights are in soundness_published.out. WHIR is again the binding
component (100.0-100.1); every other component is at 100.9 or more.

## Changed vs the earlier figures?

No. Each image's 11 rows are byte-for-byte the rows of the 27.11 run (security_params/soundness.out, core image
keys-ch) and of the 01.12 run on the S1 builds (soundness_08f9e2fe.out). That run had no vk.bin, so the reader's-key
row is now measured on the published keys for the first time for all eight images; it equals the internal-recursive
row, as 27.11 found for core and headers.

Why nothing moved: the parameters are a function of the VM configuration and the aggregation stack, not of the guest
program. All eight images share one `vm` hash (00e00077, in image.json), one openvm.toml, and byte-identical sdk.pk
and agg.vk files; the vk.bin files differ only in what binds the image (the pins differ, the sizes and parameters do
not). The versions (OpenVM / stark-backend v2.1.0) and the production parameter functions are unchanged since 27.11.

The caveats of security_params/RESULTS.md stand unchanged: a printed 100.0 lies in 99.95-100.05 ("about 100", not
"at least 100"); the figures are per circuit and per proof, not for the whole recursive composition; the app VM sits
exactly at the stacked-height limit (2^24); this is the backend's own calculation, not a review of it (ROADMAP 1.7).

## 07.12.2026: the moved handover-verifier (hazync#850)

serde_json 1.0.154 -> 1.0.157 (RUSTSEC-2026-0649, -0650) moved the handover-verifier image: serde_json is compiled
into that guest. Its new keys were made by `IMAGES=handover-verifier EXPORT_KEYS=1 reproduce/engine-ids.sh` in a fresh
clone of deps/serde-json-1.0.157 at 67c09e11 on hazync-coord (DOCKER_CPUS=4): image 28bdc153, pin efd2e60b,
hazync-keys-handover-verifier.tar.gz 61f1b91f..., the same line and tarball as CI's reproducible-image-id job. `run.sh`
(unchanged) then ran on the same checkout (cores 0-7, nice 10) over a dist dir holding that tarball and the seven
beta.1 tarballs of the other images (/root/hz-beta1/dist), checked against reproduce/engine-release.tsv as updated
in #850: every pin and id matched. Output: `soundness_published_07-12-2026.out`.

| image | network | image id | key pin (SHA-256 vk.bin) | app VM | leaf | internal (for leaf) | internal recursive | deferral leaf / internal / internal rec. / hook | deferral agg leaf / internal rec. | reader's key (vk.bin) |
|---|---|---|---|---|---|---|---|---|---|---|
| handover-verifier | mainnet | 28bdc153 | efd2e60b | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |

Unchanged: the output differs from `soundness_published.out` only in the handover-verifier header line (image and pin);
all 88 rows (8 images x 11 keys) are byte for byte the 02.12 figures, 24 at 100.0 bits and 64 at 100.1. The table
above keeps the 02.12 row for 0559de2b / d84f320d as it was measured.

## 07.12.2026: the beta.3 core images (core, core-signet, zeroconf)

hazync#816/#829 (each chunk carries only its own prevouts) and hazync#833 (the collect line on the stack) moved the core
guest, and with it core, core-signet and zeroconf (which reads chunk records). Their keys were made by
`IMAGES="core core-signet zeroconf" EXPORT_KEYS=1 DOCKER_CPUS=4 reproduce/engine-ids.sh` in a fresh clone at cec9d5a5
(deps/serde-json-1.0.157) on hazync-coord: every line equal to reproduce/engine-ids.expected's, pins included;
hazync-keys-core.tar.gz 812b5c70..., hazync-keys-core-signet.tar.gz 6c5f3e2a..., hazync-keys-zeroconf.tar.gz
d5844862.... `run.sh` (unchanged) then ran on a checkout of release/beta3-published-records at f0d0572a (its
reproduce/engine-release.tsv names the moved records; cores 6, 7, 12, 13, nice 10, next to the long fuzz and the
memsafety rounds) over a dist dir holding those three tarballs, the beta.1 tarballs of hints, utreexo, utreexo-tip and
headers (/root/hz-beta1/dist) and #850's handover-verifier tarball: every pin and id matched the tsv. Output:
`soundness_published_beta3_07-12-2026.out`.

| image | network | image id | key pin (SHA-256 vk.bin) | app VM | leaf | internal (for leaf) | internal recursive | deferral leaf / internal / internal rec. / hook | deferral agg leaf / internal rec. | reader's key (vk.bin) |
|---|---|---|---|---|---|---|---|---|---|---|
| core | mainnet | f59101e1 | 69ed5f10 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| core-signet | signet | 2834ce59 | b264316d | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |
| zeroconf | mainnet | 154551da | a592d1a4 | 100.1 | 100.0 | 100.1 | 100.1 | 100.0 / 100.1 / 100.1 / 100.1 | 100.0 / 100.1 | 100.1 |

Unchanged: the output differs from `soundness_published_07-12-2026.out` only in the three moved header lines (image and
pin); all 88 rows (8 images x 11 keys) are byte for byte the 02.12 figures, 24 at 100.0 bits and 64 at 100.1, none
below. As above, the parameters follow the VM configuration and the aggregation stack, not the guest program: the
moved images keep the one `vm` hash 00e00077. The rows above for b65280b6, 4d7e85ba and 60f49da3 stay as measured.
