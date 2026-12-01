# Reproducible engine image ids (ROADMAP 4.1 groundwork, 27.11.2026)

`reproduce/engine-ids.sh` builds the engine core image and the zeroconf zAPP image of a commit in a pinned container
(`reproduce/engine.Dockerfile`) and prints each image's exe commitment, vm commitment and image id SHA-256(exe || vm).
Nothing here is published: no record in swiftsync-verify's IMAGES and no LIBZYNC_IDS line. The ids are chosen at the
Stage 4 freeze.

## Result

Commit 92e23ef0, on two machines (the laptop, WSL2; hazync-coord, a fresh clone), both in the container:

| image | image id | exe | vm | guest.vmexe sha256 |
|---|---|---|---|---|
| core (mainnet, default features) | c7fe0eb8 5d2d4c10... | 0ddcb255... | 00e00077... | a2734c5a... |
| zeroconf | 1ee5f2d7 a8d10a2a... | b16bc53d... | 00e00077... | 0c7b1509... |

- The two machines agree byte for byte (the vmexe files too), and both equal the build box's native reference builds:
  keys-ch (c7fe0eb8, the image of swiftsync-verify/tests/data/engine200) and keys-z-zeroconf3 (1ee5f2d7, the image of
  zapps/zeroconf/tests/data/engine), vmexe sha256 equal to those dirs' guest.vmexe.
- Keygen in the container (`hzengine keygen`, HZ_GUEST_MEM_BITS=29, 33-35 s) gave the box's keys-rt29 byte for byte:
  sdk.pk f0155abe..., agg.vk 15d415ec..., openvm.toml 75b745db.... The vm commitment depends only on these keys.
- Time per run: laptop 7 min 16 s, box 5 min 49 s (image cached, cargo cache warm); the box from an empty cargo cache
  13 min 35 s (image build included); the laptop's first image build 26 min (a slow link: the image fetches two Rust
  toolchains and RISC Zero's 304 MB riscv32 C toolchain).

## What reaches the id

- **exe**: the guest program (ELF -> VmExe). Inputs: the guest source (assembled from prover/methods/guest, libzync,
  coinbase-smt and the engine's edits), the C/C++ base (Core v28.0 and libsecp v0.5.1 by commit, plus patches), the
  guest toolchain nightly-2026-02-28, the riscv32 gcc/g++ 13.2 (RISC Zero toolchain release 2024.01.05; its gcc and cc1
  are byte-identical on the laptop, the box and in the release tarball), the guest's crates (pinned:
  reproduce/engine-locks), and two PATHS (below).
- **vm**: poseidon2 over the app, leaf and internal-for-leaf vk commitments: the keys alone (the VM config, guest
  memory 2^29, the SDK's parameters). No guest input. Not the heavy part: keygen is ~35 s on CPU, sdk.pk 1.6 MB.
- The host toolchain that builds hzengine (1.97.1 here, the box's) did not move anything: HEAD's hzengine rebuilt the
  26.11 source tree to keys-ch's exe exactly. Not tested: another host toolchain.

## Two paths reach the exe (measured on the build box)

1. **The engine kit's path.** The guests' platform crates (engine/platform, verify-core) are path dependencies at the
   kit's absolute path, and cargo hashes a path dependency's location into its `-C metadata` (symbol names), which
   `--remap-path-prefix` does not touch. Same source, same everything else: kit at /root/engine-kit/engine gives exe
   0ddcb255... (keys-ch), at /root/r41/src/engine 56d9b208.... The box's references were built with the kit at
   /root/engine-kit, so the container stages the checkout there. (FEASIBILITY Q15's two builds had the same kit path.)
2. **A zAPP guest's location.** engine.rs `remap_flags` maps `guest/../../..` as "the tree". For the core guest
   (asm/prover/methods/guest) that is the assembled tree's root; for a zAPP guest (one directory) it is the directory
   two above it. zeroconf assembled under /root/engine/zg/ gives exe b16bc53d... (the leaf name does not matter: two
   names, same exe), under /root/r41/deep/a/b/ 2c7ab404..., at /hz/zc 4bc80f6d.... The container assembles it under
   /root/engine/zg/, as the reference was.

The assembled CORE tree's own path does not reach the id (remapped): the 26.11 tree rebuilt at /root/r41/old gave
keys-ch's exe.

## The guests' locks

engine/guest/assemble.sh and engine/zapps/assemble_guest.sh write no Cargo.lock, so a build resolves crates.io at build
time. The container builds with OPENVM_BUILD_LOCKED=1 (cargo --locked) from reproduce/engine-locks: zeroconf's is the
box's lock behind keys-z-zeroconf3; the core's is the box's lock behind keys-ch, extended for HEAD's manifest (7aca585c
added the optional verify-core dependency, which a lock lists) without any package changing version.

## Open, for the freeze

- Make both paths not matter, or decide them: a layout-independent remap for zAPP guests (moves every zAPP id once), and
  either a fixed kit path in the published recipe (as now) or a build that copies the platform crates into the
  assembled tree. Either way the published ids are the container's.
- The other images: utreexo, utreexo-tip, hints, headers, the handover verifier, signet/regtest variants. The script
  takes core and zeroconf only.
- The assemble scripts could write the pinned lock themselves, so a native build cannot drift either.
- A third machine, and a second host toolchain.
- reproduce/engine.Dockerfile pulls apt packages from snapshot.ubuntu.com: one box run failed on a transient 503 and
  passed when re-run; apt retries would help (a Dockerfile change gives a new image tag, nothing else).

## Every engine image, and the assemble scripts pin the lock (27.11.2026, later)

`reproduce/engine-ids.sh` builds any of eight images (IMAGES="core core-signet zeroconf hints utreexo utreexo-tip
headers handover-verifier"), each assembled at the build box's reference layout (core /hz/asm, zAPPs
/root/engine/zg/<zAPP>, headers /root/engine/hdr/guest29, the handover verifier /root/engine/hv/w) with its lock pinned
in reproduce/engine-locks (the box's locks behind the reference keys dirs, 26.11.2026). core-signet is the core guest
with the `signet` feature and HAZYNC_NETWORK=signet (the guest's build.rs requires both). Laptop only (the box was busy).

| image | run 1 (ab376686) | run 2 (750db597) | reference (build box) |
|---|---|---|---|
| core | c7fe0eb8... (exe 0ddcb255) | the same | keys-ch c7fe0eb8: equal |
| core-signet | d8ed9383... (exe e7490552) | the same | none built |
| zeroconf | 1ee5f2d7... (exe b16bc53d) | the same | keys-z-zeroconf3 1ee5f2d7: equal |
| hints | 84b54258... (exe d1c3c572) | the same | keys-z-hints 84b54258: equal |
| utreexo | 340f6675... (exe feb4b140) | the same | keys-z-utreexo 340f6675: equal |
| utreexo-tip | 6ecf6f43... (exe b640b916) | the same | keys-z-utreexo-tip 6ecf6f43: equal |
| headers | 25b32ac5... (exe a080482e) | the same | keys-hdr29 25b32ac5: equal |
| handover verifier | 7992e373... (exe a5382774) | the same | keys-hv 7992e373: equal |

vm 00e00077... for all (the 2^29 production keys; keygen 33.4 s, sdk.pk f0155abe, agg.vk 15d415ec). Every reference
agrees, so no input differs. Run 1 and run 2 give the same ENGINE_IDS line for every image (exe, vm, guest.vmexe
sha256) and the same baseline.json; each run 808 / 811 s on the laptop with a warm cargo cache. Full ids:
reproduce/out-engine after a run, or the table's run directories in the session.

The reference images were built on 26.11.2026 morning; later source changes (libzync/src/coinlog.rs 90d8fef0, the
zAPP manifest's `bench-noverify` feature ecfbf940) did not move hints', utreexo's or utreexo-tip's ids (measured above).

**The assemble scripts write the pinned lock** (750db597): engine/guest/assemble.sh (not for an ovm-xver build, whose
manifest differs), engine/zapps/assemble_guest.sh (when the zAPP has one), engine/zapps/headers/assemble.sh and
engine/handover/assemble.sh copy reproduce/engine-locks/<image>.Cargo.lock; HZ_UNPINNED_LOCK=1 leaves it out (a
manifest change that needs a new lock). Checked natively: each zAPP's and the headers guest's assembled lock is
byte-identical to the pinned one; with HZ_UNPINNED_LOCK=1 none is written. Run 2 builds on that commit: ids unchanged.

Still open: a second machine for the six new images IN the container (the references agree, but they are native box
builds, a second machine only for the native path); the layout-independent remap (moves every zAPP id: a freeze-time
decision); a third machine and a second host toolchain; regtest-test (not built: a test image).

## All eight images on a second machine, in the container (28.11.2026)

Commit b203967a (after review round 2's guest fix 0880427c; with the Dockerfile's apt / curl retries, 6bb144b1, so a
new image tag): `IMAGES="core core-signet zeroconf hints utreexo utreexo-tip headers handover-verifier"
reproduce/engine-ids.sh`, hazync-coord, a fresh clone, the container limited to 8 CPUs. Compared with the laptop's
container builds of the same source.

| image | hazync-coord, container (b203967a) | laptop, container | |
|---|---|---|---|
| core | e3729469... exe e6d76a5f, vmexe 07a1152e | e3729469..., exe e6d76a5f, vmexe 07a1152e (e053e1f8, round 2 fixes.md) | equal |
| core-signet | 848c4dd3... exe 369cde74, vmexe b39f5253 | 848c4dd3..., exe 369cde74, vmexe b39f5253 (b203967a, this day) | equal |
| zeroconf | 1ee5f2d7... exe b16bc53d | 1ee5f2d7... (above) | equal |
| hints | 84b54258... exe d1c3c572 | 84b54258... (above) | equal |
| utreexo | 340f6675... exe feb4b140 | 340f6675... (above) | equal |
| utreexo-tip | 6ecf6f43... exe b640b916 | 6ecf6f43... (above) | equal |
| headers | 25b32ac5... exe a080482e | 25b32ac5... (above) | equal |
| handover verifier | 7992e373... exe a5382774, vmexe 313c1b61 | 7992e373... (above) | equal |

vm 00e00077... for all; keygen in the container 39-42 s, sdk.pk f0155abe, agg.vk 15d415ec, openvm.toml 75b745db (the
keys-rt29 bytes). Times on the box: hzengine 156-171 s, then 66-107 s per image.

- **core-signet moved** with round 2's guest fix (the secp patch is in every core build): d8ed9383 above is the older
  source (750db597). 848c4dd3 is its id at b203967a, the same on both machines.
- **One failed build, not reproduced.** In the eight-image run the handover verifier stopped with `cannot update the
  lock file ... because --locked was passed` (the seven before it built). Run alone it built (7992e373), and after
  headers in one container as well (7992e373): the source and its pinned lock are not the cause, and locally `cargo
  metadata --locked` on the assembled guest with the pinned lock passes. Cause not found; if it comes back, the build
  log inside the container (/hz/handover-verifier.build.log) is the place to look.
- The apt / curl retries changed the image tag only: every id equals the earlier image's.

### Later ids (other agents' builds, 28.11.2026; not rebuilt here)

| image | id | from | built |
|---|---|---|---|
| zeroconf | 132969d821982852161a4a4a92833980438992d12e0e21cf9695cf98c9629084 (exe 68ad2f6e) | 977439f0 (the genesis anchor pinned in the guest, review R2-6 #4) | container, 977439f0 |
| core | 755f5c5af4688606ac17e516161d870077ef40fdfe39f104c79f253845119c77 (exe 0ee7ff3e, vm 00e00077) | 5cb6724e (review round 3's guest fix) | laptop container (IMAGES=core) and hazync-coord's reference layout, equal; 27/27 honest chunks byte-identical |

At heads from those commits on, zeroconf is 132969d8 (not 1ee5f2d7) and core 755f5c5a (not e3729469). core-signet is
built from the same core guest, so 5cb6724e moves it too; its id there is not measured.

Still open: a third machine and a second host toolchain; the layout-independent remap (moves every zAPP id: a
freeze-time decision); core-signet at 5cb6724e; regtest-test (a test image, not built).

## Review round 4 fixes: every image id moves (28.11.2026)

Commit 2753ddeb (branch r4-integration, not merged): review round 4 fixes (details withheld pending disclosure to a
dependency) and the batch in engine/reviews/round4/fixes.md. `IMAGES="core core-signet zeroconf hints utreexo utreexo-tip
headers handover-verifier" reproduce/engine-ids.sh`, laptop container (hzengine 384 s, keygen 39.5 s, then 75-115 s
per image; 1,133 s in all). Keygen unchanged (sdk.pk f0155abe, agg.vk 15d415ec, openvm.toml 75b745db), so vm
00e00077... for all. Every build passed hzengine build's new allocator gate (engine/host/src/elfgate.rs).

| image | image id | exe | guest.vmexe sha256 |
|---|---|---|---|
| core | a9a65f560f92e81e00cb7e140f54fd0c33379c4bf34d7ac6fb38030f10a8a8ae | fcb20326e1391522... | 69e27a03633a25e4... |
| core-signet | 3f1055bc17318c7a7c95bd98763b9d18ca44f731f3076bb6d1153acd0ab6044f | be5ebc007f25543e... | f2e814ef687680d0... |
| zeroconf | 7962637573d918de641b297a2f03e690c48267583da133d7fb379e28589e9d11 | 496fab3418a25900... | 82c60d9a7ee2f826... |
| hints | ba54c0ec31457d2219283deee432791b9e5a0d3f36343dd64ab5fd4c8de31cf4 | abbb8648092e6777... | 96fdcddab712f6ab... |
| utreexo | 3d6c45381df58340a7739cdf2db884ad9bdb8b2be75471820c9e25a2562aa144 | 63fa345ff9262c3c... | 720843d2c9c02617... |
| utreexo-tip | 652ae7f1ebb2e9f83201d714cb1a0731a53facaf7302d84ad5214591f4e73164 | 7cb999442ae2e429... | 82d4555ce484de97... |
| headers | f80ff27ce95117c6d879f7be22d8208ad07b00b83b565be4f09f9ba82bbe7fa3 | 79d9164a9e7ba236... | ff3e4645d5be772c... |
| handover verifier | c7686741ad21081d9042fedada825cd65df39fe0f4a6d64fb0798cf6ebef012d | 4454244a4fd3d631... | cf53f682d9d5321b... |

A second run on the laptop (IMAGES="core zeroconf", KEEP_VMEXE=1, 634 s) gave the same ids, the same guest.vmexe
sha256 and byte-identical baseline.json for both. Not yet built on a second machine.

These replace, at heads from 2753ddeb on: core 755f5c5a, zeroconf 132969d8, core-signet (not measured at 5cb6724e),
hints 84b54258, utreexo 340f6675, utreexo-tip 6ecf6f43, headers 25b32ac5, handover verifier 7992e373. The fixtures
that name the old ids (zapps/*/tests/data/engine*, swiftsync-verify/tests/data/engine200 and its vectors) are proofs
OF those images and test them as such: unchanged. No test needs the current image's id, so no fixture was regenerated.

## Round 4's ids and the wasm pins on a second machine (29.11.2026)

Commit 53c03bf8 (the merge of r4-integration), hazync-coord, a fresh clone, every docker run limited to 8 CPUs.

**Engine images.** `IMAGES="core core-signet zeroconf hints utreexo utreexo-tip headers handover-verifier" KEEP_VMEXE=1
DOCKER_CPUS=8 reproduce/engine-ids.sh`, one run, 1,046 s (hzengine 242 s, keygen 64.0 s, then 72-136 s per image).
Keygen gave sdk.pk f0155abe, agg.vk 15d415ec, openvm.toml 75b745db, so vm 00e00077... for all.

| image | hazync-coord, container (53c03bf8) | laptop, container (2753ddeb, above) | |
|---|---|---|---|
| core | a9a65f56..., exe fcb20326, vmexe 69e27a03 | a9a65f56..., exe fcb20326, vmexe 69e27a03 | equal |
| core-signet | 3f1055bc..., exe be5ebc00, vmexe f2e814ef | the same | equal |
| zeroconf | 79626375..., exe 496fab34, vmexe 82c60d9a | the same | equal |
| hints | ba54c0ec..., exe abbb8648, vmexe 96fdcdda | the same | equal |
| utreexo | 3d6c4538..., exe 63fa345f, vmexe 720843d2 | the same | equal |
| utreexo-tip | 652ae7f1..., exe 7cb99944, vmexe 82d4555c | the same | equal |
| headers | f80ff27c..., exe 79d9164a, vmexe ff3e4645 | the same | equal |
| handover verifier | c7686741..., exe 4454244a, vmexe cf53f682 | the same | equal |

Every full image id equals the 64-hex id in the round 4 table above. The handover verifier's `--locked` failure of
28.11.2026 did not come back (it built eighth in the run).

**WASM modules.** Each build.sh in the same clone, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1 (the
published build image), 28-37 s each; the tree was clean after. No wasm input changed between 13206a7e (the laptop's
pins) and 53c03bf8: the only changed staged file, swiftsync-verify/src (zync_serve.rs, zync_path.rs), gave the same
bytes.

| module | sha256 (hazync-coord, 53c03bf8) | bytes | pin (laptop, 13206a7e) | |
|---|---|---|---|---|
| core (swiftsync-verify-wasm) | ed29ea19b3edff70e0d2ec38223475ec722291f5ec763bf587633b3413415cb4 | 429,328 | ed29ea19 | equal |
| assume | d8c157f0152e54ecc046cdbb2e8bdd8d8aeb28ce8b03c0b0022e397aedd5839e | 356,100 | d8c157f0 | equal |
| deposit | 77a49dfef53d5382fed95c73acc3550b9cf76d4a10891187603172c818aed023 | 397,061 | 77a49dfe | equal |
| headers | 76a73e1b543161563c2e56c9559d461eb2e1f7ba15beb9158e3c4030ee23cf3f | 337,002 | 76a73e1b | equal |
| hints | 53a2ef46c3d1a8e963ec49dceefa05e9dc6b65f1504a3c377154b84419407e7c | 293,078 | 53a2ef46 | equal |
| liveness | 844f86f2fa79a6a663bc0724e4dfb80b10b26be71751dad663611bad838b0e6d | 388,530 | 844f86f2 | equal |
| statement | 0e08e54947ef221933c8c6dbfd270b96cd6fa318241161c8c694abe45e9c02c4 | 1,688,174 | 0e08e549 | equal |
| utreexo | 4b0fe466d20770d4aa4baeab9711aeed30faa606f2965c96ec564edcefbc91bb | 306,361 | 4b0fe466 | equal |
| zeroconf | fd6b898690c9c25b4fe32e0e91532a31c94b8b151f7069145354dfd212906c0c | 340,384 | fd6b8986 | equal |

Still open: a third machine and a second host toolchain; the layout-independent remap (a freeze-time decision);
regtest-test (a test image, not built).

## After review round 5's fixes (29.11.2026)

All eight images rebuilt on hazync-coord from a fresh clone at 4cdb9905 (engine-ids.sh now takes its recipe from the
commit; the handover assembly's patch lists rewritten; the ELF gate's list extended), 4 cores: the output equals
reproduce/engine-ids.expected line for line (core a9a65f56..., handover-verifier c7686741...). No id moved.

## The nine wasm modules after the exact tip verdicts (29.11.2026)

engine/openvm a43232e8 (a bare h:hash is never CURRENT; facts ok only under CURRENT, with holds_at / behind): each
module's ./build.sh in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop
(a clean detached worktree of a43232e8) and on hazync-coord (a fresh clone of a43232e8): **equal, byte for byte**.

| module | sha256 | bytes |
|---|---|---|
| swiftsync-verify-wasm (core) | a9c037cc3335b9a380e089bc85c4bb79ffbc26f8a021c480c57d548c4b3d426e | 429,034 |
| assume | b5bf0472d056c45f24673d403cce8da5e004e91d58b8bbd5f1b2ec5db75b28c3 | 355,837 |
| deposit | 20c7444d8f2541ef864e3bbbf4bd52723018b8d80e95ac5582d75675f22f63da | 396,795 |
| headers | 0b7b914b7cd6c26e9db55ef98ea6374a30c04ed8e49b8f77a434d29a9409b3df | 336,753 |
| hints | e52e7e6755cbf51d9e54b73116d9e4b7f6a6e55cec3ddc8a035fc494092f4581 | 295,776 |
| liveness | 4b87989dbd353ad2d5c089cbc5b31724af3b26b247cdb7a2b06b6e4bcfb79e20 | 387,949 |
| statement | bc3f07613b63e7839b763d55775eee568528017e1e48f513387bd87836a9b6af | 1,689,207 |
| utreexo | 86cac4fb4a62a3126df3cf75d82b673916e78b3f23169e9db6675952ca7289f2 | 308,955 |
| zeroconf | 3f641737ddfc1cc4d8af2b43dc594ab086d9ceb141d2ce84d93476d6df7d779e | 340,142 |

Then statement alone at 7e4f6a93 (review round 5 R5-2 #3: its max age from the tip `expect` states): 8fbda136d1bb06b9b7f8cc619a628a39ba48e4909ac31c07455f3cb79448441b,
1,689,575 bytes, on the laptop and on hazync-coord (a fresh clone), equal. Its wasm/test-statement.mjs on that module:
23/23 (three new age cases), test_statement.sh 46/46.

## The nine wasm modules after the caller-named image cap (29.11.2026)

engine/openvm 0d7f0291 (a caller-named image caps the verdict at DEMO unless --own-image / ownImage): each module's
./build.sh in the published image, clean + published required, on the laptop (a clean detached worktree) and on
hazync-coord (a fresh clone): **equal, byte for byte**.

| module | sha256 | bytes |
|---|---|---|
| swiftsync-verify-wasm (core) | 7be3f697b07bb5d8a5da091aa96a9abc99625c31f9a563b92049ee106bdf9354 | 430,588 |
| assume | 52c7c873a0fe63849a438ab7849c8efcdf325e38b66ba98444bafb624245ce32 | 357,419 |
| deposit | 3e5000e0636351b9e40d72a59255e112b56d058192e1ea4092e03d8392cbbcf7 | 398,744 |
| headers | 75685d6171babd6fd8bba3f1b3d2f16b3bf816daf560cd9929e6ce4284eda4cd | 337,765 |
| hints | 557a94caedd7f105363ddb33d49dbfd356120732144a5d2cb62deac652af1f3e | 297,020 |
| liveness | dbc7b0270dad30448fb6d3401a57154360ce516dfe2fdb5732d53574e9e378c4 | 389,339 |
| statement | dfd6238832d5900c7b8ed8e9845158b19fb60da056626ffd99c9681108b64760 | 1,691,696 |
| utreexo | f0e2c55e0675d3210e6072ee8e9b6be2d7b1459c4640f5739c53468f1c4eb7fb | 310,068 |
| zeroconf | fe246916044a04b310a2f2c19f85d6dbb23d725034066729a39c288bc16921f0 | 341,572 |

## The nine wasm modules after the Fable f2 reader fixes (30.11.2026)

fable/readers 9dd9b732 (a fact below the tip is never ok; a published record's key takes only its own pin; hints and
utreexo use a placement's @t and decode whole words first): each module's ./build.sh in the published image, clean +
published required, **on the laptop only**. One machine's build: the second machine's check (hazync-coord, a fresh
clone) is PENDING. hints and utreexo were built at 9dd9b732, the other seven at 1bc03829 (no input of theirs changed
between the two). headers' bytes did not change.

| module | sha256 | bytes |
|---|---|---|
| swiftsync-verify-wasm (core) | 325db44e0f334d4d9989efd801e02877665cf731ee0db783c3141de2e27675b3 | 432,305 |
| assume | 3eb234114b707e295e8d1e366d09dac27ca184674661d60a7a8e91b3168b3b79 | 357,982 |
| deposit | 93ff5668e6e422fc31e3090f8f8f6352327bad02fa00a31e7d5ea0c7126a39bf | 399,343 |
| headers | 75685d6171babd6fd8bba3f1b3d2f16b3bf816daf560cd9929e6ce4284eda4cd | 337,765 |
| hints | 452b5cf070138ac04e3ab164482798dac8a9e3d8bdbea911ce2f71ea4832f712 | 299,215 |
| liveness | cf8b2a8ddabb49e5f20839be3d436c81ea7f9e596abe62e1eb6e8f87aa1a47a3 | 392,094 |
| statement | df8161ce3c0a6c6825ded874d1f8fdc50043009b0f82012a27fe3d1aca966479 | 1,693,208 |
| utreexo | 22e7ac7755a00b1cb40a1a3238c1f8af9e02496c6a32ee3875cdac5995932c6b | 312,113 |
| zeroconf | 94607e1a6d57b0a396a860f15d7783fa49edcb84d8ee6f7c67cbfbc9033978bb | 341,739 |

## hazync#793 and the layout-independent remap: every id moves once (30.11.2026)

Two changes in one move (branch fix/793-selftest-modes, commit 578c8efa):

- hazync#793: the core guest's self-test modes 8, 9 and 10 only under the test feature `selftest` (the image
  core-selftest, never recorded); a release image accepts modes 4, 5, 16, 17, 18, 19, 20.
- ROADMAP 4.1's remap: the engine crates are copied into each guest (engine/platform/copy_into.sh) and named by
  relative paths, as are the handover verifier's patched OpenVM trees; engine.rs remap_flags maps the guest's own tree
  (the core guest's assembled root, any other guest's own directory) and refuses a path dependency outside it.

Builds on hazync-coord, the pinned container (hazync-engine-repro:1407daf57dc161c0, cached), 4 CPUs (docker --cpus 4):

| build | commit | layout | images | result |
|---|---|---|---|---|
| A | 578c8efa | reference (/root/engine-kit, /hz/asm, /root/engine/zg, /root/engine/hdr/guest29, /root/engine/hv/w) | the eight + core-selftest | the lines below |
| B | 578c8efa | LAYOUT=alt (/opt/alt/kit/x/y, /srv/a/asm, /hz/z, /opt/h, /srv/hv/q/r/s) | the eight | all eight lines byte-identical to A's (id, exe, vm, vmexe, pin) |
| C (control) | engine/openvm 71327426 + this engine-ids.sh | LAYOUT=alt | core, zeroconf | core bc8ee16a... (= the recorded reference-layout id); zeroconf 4128faee... (reference layout: 79626375...) |

So, before the change, the zAPP's layout reached its id and the core's did not (for this pair of layouts: the old
code already gave the core the same id with the kit at /opt/alt/kit/x/y and at /root/engine-kit; the 27.11.2026
difference, 56d9b208 vs 0ddcb255, was measured on an older guest). After it, no image's id depends on the layout.

| image | id | key pin |
|---|---|---|
| core | badae14403734d238e983d3f710818c60f295cf0441f7e1642a569fd419043f7 | c1adad710d26fd457011b499260a87d0ae46b93d5bffd023a6ada36f3e0ea5fd |
| core-signet | 44da6c596c458a32e5495274c4659d77efb776b92fee901b2fe7ae36f5b18661 | ed673bc4f102f7857dcf38927b12f6d3bb18fba6d3e3a2c2c48c3492e516001e |
| zeroconf | 60f49da31f457d42bda6764a7964c25bc818ff6019d6c855afdc558c271970b6 | 800604f393f1879a9f207baaac510ebea4c24195f12b101648521dcad4dadb15 |
| hints | 4b871b42b6319aef5dcf23bf59c1f7d066a824f9c504dd3779f2d5d069136585 | 66ef9c748930270fae313d46e17a07dba11b2f26b299225746c8103d618c29a9 |
| utreexo | c43609d556968a5bddcc0fa5d54f609b4179320b2bc4c954a68a59d59fce0543 | 5cb55df3bc44ee547cf9c15d84f8718e88aca563faf09a5f58a4b8f8bb966fe8 |
| utreexo-tip | 15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3 | 255e13c9ef87f3e827bfecf31dd80cc93f2eb0c759c66dd8ab62b3d6e0092e73 |
| headers | 77d89201bec893277dba2b3d22c28288219956cf7913c36717534fbfa2b48cfe | 856061133fa2c437cf3b6385f30ebfc03eb29b44222055b0bd1fb70e501180bb |
| handover-verifier | 0559de2b2695d8d94d19d0ac5b484c3b125df50c7787bead5cd83a64801ce92c | d84f320dcaed9b419ef5576f83c1c033236ccc3a09c2a02b3d236d44f3717344 |
| core-selftest (TEST image, not recorded) | f66533d730b0dbf973016161411826c753cb4369be0e5158373a72bf91d7de61 | - |

vm 00e00077... unchanged (the keys). Build A2, after rebasing onto engine/openvm 1bf8fddd (the apt-retrying
engine.Dockerfile, image 70c2263c..., built on the box), commit 8494ff75, reference layout: all nine lines (core-selftest
included) identical to A's. One machine (two layouts, two Dockerfiles); a second machine's build is still to come.

The release hzengine moves with engine.rs: two fresh reproduce/hzengine-release.sh builds of 8494ff75 on hazync-coord,
equal: CPU 83be7c44... (254,111,296 B), CUDA 5c055f58... (290,707,400 B) (reproduce/hzengine.expected).

**01.12.2026, after 08f9e2fe** (hazync#793 follow-up: signet's mode 16 is a self-test mode too, now only under the
guest feature selftest). Builds S1 (reference layout, with the two test images) and S2 (LAYOUT=alt) of 08f9e2fe on
hazync-coord: the eight release lines byte-identical between the two (id, exe, vm, vmexe, pin). core and core-signet
moved; the six others are as above.

| image | id | key pin |
|---|---|---|
| core | b65280b6ca504eded846fcae266a0ea463841f05930176de879d020f5d695bb2 | 550a26cfe07426f174e07487a736d664f4bf469ea9554b3068c9538e00ade753 |
| core-signet | 4d7e85baa1d32232b518327ad34dbce4a3301f77b43a9844f73fe2184177d48c | b85307ad21a9f8270b880b3818102b0500c42c6e841c167d4bd4de5ce9f28956 |
| core-selftest (TEST image, not recorded) | fc438eaa0cecf70df211b6e5df849784417c578a396eee0f808d385fcabf9412 | - |
| core-signet-selftest (TEST image, not recorded) | 49ea620b811aade6c23194d6fe8f127b23e681c0776f0c52a04f07af50d88da0 | - |

One machine (two layouts); a second machine's build is still to come.
