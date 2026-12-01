/* zapp_hints.h: the C ABI of the SwiftSync hints zyncAPP (zapps/hints, docs/libzync/ZYNCAPPS.md §9), a module of its
   own on the core verifier. Link zapps/hints/ffi's libzapp_hints_ffi.a (and -lpthread -ldl -lm) on its own; beside the
   core verifier's libswiftsync_verify.a, link libzapp_hints_ffi.so instead: two Rust static archives in one binary each
   carry a Rust std and clash at link time (multiple definitions). ffi/test_with_core.c, run by ../test.sh, does that. */
#ifndef ZAPP_HINTS_H
#define ZAPP_HINTS_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#define ZAPP_HINTS_OWN_IMAGE 0x80  /* OR into format: you built the images you name yourself (see format) */

/* The SwiftSync hints zyncAPP (docs/libzync/HINTS_ZAPP.md): `receipt` proves that `file` is the hints file for block H
   of a chain a trusted core image proved from genesis. `undo` (may be NULL) is the per-block undo-hash file 1..H. `expect`
   (NUL-terminated, may be NULL) is block H from YOUR node's header chain, "H:hash"; when the core tip T is H it is your
   tip source too (swiftsync_verify's TipClaim grammar: "H:hash@<tip height>" your block H and your tip's height,
   "@<tip height>" a chain ending below H; a bare "H:hash" places block H but states no tip height: TIP UNCHECKED, never
   CURRENT). Returns the verdict (engine/VERIFIER.md "Verdicts", the
   CLI's exit codes): 0 CURRENT, 3 BEHIND (the core proof is behind your tip: the file stands while block H stays in your
   chain), 4 TIP UNCHECKED (no expect, a bare "H:hash", or a core tip above H: this call takes no tip source, use the CLI's
   --expect-tip),
   5 NOT ON YOUR CHAIN, 2 DEMO, 1 FAIL (reason in msg); `out` is filled unless FAIL. The file is current only under
   CURRENT (0); under another code it was proven for block H only (engine/VERIFIER.md "Facts under a verdict").
   `network` (NUL-terminated "mainnet" or "signet"; NULL: mainnet) is YOUR node's network, compared with the proof's;
   `format` the hints format your node reads (1: bip, 2: crate; 0: not compared, and the verdict is at most DEMO), ORed
   with ZAPP_HINTS_OWN_IMAGE (0x80) when you built the images you name (image_hex, core_image_hex) yourself: without
   it an image you name that is not a published one caps the code at DEMO (CURRENT, BEHIND, TIP UNCHECKED become DEMO;
   FAIL and NOT ON YOUR CHAIN stay; msg says why; decided 29.11.2026); a published image is never capped. A library
   before the bit refuses it (FAIL).
   Pointers that are optional (undo, expect, network, image_hex, core_image_hex, vk) are absent when NULL; undo with
   undo_len 0 is absent too. */
typedef struct {
    uint32_t height;
    uint8_t block_hash[32];   /* internal byte order */
    uint32_t format;          /* 1: hintsfile.md, the BIP vectors' bit order; 2: the hintsfile crate 0.2.0's */
    uint64_t n_unspent;
    uint64_t unspent_value;
} SwiftsyncHints;
/* receipt: an engine (OpenVM) proof file of the hints image image_hex (64 hex digits; NULL: the published hints image,
 * its key built into this library since the Stage 4 freeze, 01.12.2026), resting on the engine core image
 * core_image_hex (NULL: the network's published core image); vk/vk_len: for an image you rebuilt, its verifying key
 * file and vk_pin its 32-byte SHA-256, your own build's pin (NULL vk: the published image's built-in key); a key whose
 * SHA-256 is not vk_pin is FAIL, and the published hints id takes only its own key. Engine proofs only since 27.11.2026. */
int swiftsync_verify_hints(const uint8_t* receipt, size_t receipt_len, const uint8_t* file, size_t file_len,
                           const uint8_t* undo, size_t undo_len, const char* image_hex, const char* core_image_hex,
                           const uint8_t* vk, size_t vk_len, const uint8_t* vk_pin, const char* network, uint32_t format,
                           uint64_t now, const char* expect,
                           SwiftsyncHints* out, char* msg, size_t msg_len);

#ifdef __cplusplus
}
#endif
#endif
