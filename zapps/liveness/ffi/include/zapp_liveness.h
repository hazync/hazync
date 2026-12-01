/* zapp_liveness.h: the C ABI of the coin-liveness zyncAPP (zapps/liveness, docs/libzync/LIVENESS_ZAPP.md and
   ZYNCAPPS.md §9), a module of its own on the core verifier. Link zapps/liveness/ffi's libzapp_liveness_ffi.a
   (and -lpthread -ldl -lm) on its own; beside the core verifier's libswiftsync_verify.a, link libzapp_liveness_ffi.so
   instead: two Rust static archives in one binary each carry a Rust std and clash at link time (multiple definitions).
   ffi/test_with_core.c, run by ../test.sh, does that. Thread-safe; never aborts on bad input. */
#ifndef ZAPP_LIVENESS_H
#define ZAPP_LIVENESS_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* The verdicts (engine/VERIFIER.md "Verdicts", 28.11.2026; the CLI's exit codes, as swiftsync_verify.h's). There is no
 * ZAPP_LIVENESS_OK any more: a valid chain says what `expect`, your tip source, said about its tip. */
#define ZAPP_LIVENESS_CURRENT           0  /* every claim holds, and the proof's tip is the tip expect names ("h:hash@h"):
                                              the ONLY code under which the claims are current */
#define ZAPP_LIVENESS_FAIL              1
#define ZAPP_LIVENESS_DEMO              2  /* the claims hold, but from an anchor or below the minimum work */
#define ZAPP_LIVENESS_BEHIND            3  /* the claims hold, the tip is in expect's chain below its tip: an "unspent" is
                                              as of the proof's tip, a spend since is not covered */
#define ZAPP_LIVENESS_TIP_UNCHECKED     4  /* the claims held at the proof's height, but no expect placed the tip at
                                              yours (none, or a bare "h:hash": a block, not your tip height) */
#define ZAPP_LIVENESS_NOT_ON_YOUR_CHAIN 5  /* valid blocks, the tip not in expect's chain: do not rely on the claims */
#define ZAPP_LIVENESS_OWN_IMAGE         0x80  /* OR into network: you built the core image you name (see network) */

/* Verify a core receipt (or .sspf bundle) as swiftsync_verify does, then each liveness proof against it.
 * network: 0 mainnet, 1 signet; | 0x10 a coin-log image, | 0x20 the product image (as swiftsync_verify_facts);
 *   | ZAPP_LIVENESS_OWN_IMAGE (0x80): you built the core image image_hex names yourself. Without it an image id you name
 *   that is not a published one caps the code at ZAPP_LIVENESS_DEMO (CURRENT, BEHIND, TIP_UNCHECKED become DEMO; FAIL
 *   and NOT_ON_YOUR_CHAIN stay; msg says why); with it the codes are a published image's (decided 29.11.2026).
 * image_hex, vk, vk_len, vk_pin: NULL (all four) for the network's published core image, its key built in (since the
 *   Stage 4 freeze, 01.12.2026). For another image: its id (64 hex digits), its verifying key file and that file's
 *   32-byte SHA-256, your own build's; a key whose SHA-256 is not vk_pin is FAIL. anchor_json: a ChainState, or NULL for genesis.
 * facts_json: {"liveness": [{"proof": "<lower-case hex>", "ask": "<txid>:<vout>@<height|tip>=unspent|=spent[:<h>[:<tx>:<vin>]]
 *   [,value=<sat>][,script=<hex>][,created=<h>][,coinbase=0|1]"}]}, that key only (any other, or one given twice, is
 *   refused): one outpoint's state after a height each. The ask is
 *   YOURS and must claim its answer: the proof must be about exactly that outpoint and height, and the claimed state,
 *   amount, script, creation height and coinbase flag must be the proof's. Give created=: an outpoint created again over
 *   its own spent coin has two coins, and without it a true answer about the other one passes. Lower-case hex, decimal
 *   numbers without sign or leading zeros. expect: NUL-terminated, your tip from a source YOU trust, or NULL (then
 *   TIP_UNCHECKED); never inside facts_json (refused there). "<height>:<hash>@<tip height>" your block at the proof's
 *   height and your tip's height (CURRENT, BEHIND or NOT_ON_YOUR_CHAIN), "@<tip height>" your chain ends below the
 *   proof's tip, a bare "<height>:<hash>" a block of your chain but not your tip height (at most TIP_UNCHECKED, never
 *   CURRENT) (swiftsync_verify.h's grammar). The claims are current only under CURRENT (0). An ask about a height below
 *   the proof's tip ("@169" on a proof to 200) is FAIL here, with the reason in msg: it held at that block only, and
 *   this result cannot say so (the CLI and the WASM module mark it NOT CURRENT with its block; Fable f2 #2, 30.11.2026).
 * Returns a ZAPP_LIVENESS_* verdict (reason in msg). */
int zapp_liveness_verify(const uint8_t* receipt, size_t receipt_len, uint8_t network, uint64_t now, const char* image_hex,
                         const uint8_t* vk, size_t vk_len, const uint8_t* vk_pin, const char* anchor_json, const char* facts_json, const char* expect, char* msg, size_t msg_len);

#ifdef __cplusplus
}
#endif
#endif
