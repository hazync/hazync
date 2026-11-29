/* zapp_assume.h: the C ABI of the assumevalid and assumeutxo zyncAPPs (zapps/assume, docs/libzync/ASSUME_ZAPPS.md and
   ZYNCAPPS.md §9), a module of its own on the core verifier. Link zapps/assume/ffi's libzapp_assume_ffi.a (and
   -lpthread -ldl -lm) on its own; beside the core verifier's libswiftsync_verify.a, link libzapp_assume_ffi.so instead:
   two Rust static archives in one binary each carry a Rust std and clash at link time (multiple definitions).
   ffi/test_with_core.c, run by ../test.sh, does that. Thread-safe; never aborts on bad input. */
#ifndef ZAPP_ASSUME_H
#define ZAPP_ASSUME_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* The verdicts (engine/VERIFIER.md "Verdicts", 28.11.2026; the CLI's exit codes, as swiftsync_verify.h's). There is no
 * ZAPP_ASSUME_OK any more: a valid chain says what `expect`, your tip source, said about its tip. */
#define ZAPP_ASSUME_CURRENT           0  /* proven, and the tip is the tip expect names ("h:hash@h") */
#define ZAPP_ASSUME_FAIL              1
#define ZAPP_ASSUME_DEMO              2  /* the checks hold, but below the minimum work or the checkpoint */
#define ZAPP_ASSUME_BEHIND            3  /* the tip is in expect's chain below its tip: the checks are about the chain to out->height */
#define ZAPP_ASSUME_TIP_UNCHECKED     4  /* no expect placed the tip (none, or a bare "h:hash": a block, not your tip height) */
#define ZAPP_ASSUME_NOT_ON_YOUR_CHAIN 5  /* valid blocks, the tip not in expect's chain: do not take the block or snapshot */
#define ZAPP_ASSUME_NET_MAINNET 0
#define ZAPP_ASSUME_NET_SIGNET 1
#define ZAPP_ASSUME_OWN_IMAGE 0x80  /* OR into network: you built the core image image_hex names yourself (see image_hex) */

/* The verified chain: the core's swiftsync_result, field for field. */
typedef struct {
    uint32_t height;
    uint8_t  tip_hash[32];   /* internal byte order */
    uint8_t  chainwork[32];  /* little-endian */
    uint64_t utxo_leaves;
    uint32_t profile;
} zapp_assume_chain;

/* The assumevalid and assumeutxo checks (docs/libzync/ASSUME_ZAPPS.md), after the core verifier's receipt checks (as
 * swiftsync_verify_facts makes them) (genesis only: no anchor; a .rcpt receipt, not a bundle).
 *   image_hex, vk, vk_len, vk_pin: the core image id (64 hex digits), its verifying key file and that file's 32-byte
 *                      SHA-256, which you hold as the image's published pin (or your own build's); a key whose SHA-256 is
 *                      not vk_pin is FAIL. Engine (OpenVM) proofs only; no engine image is published yet, so all four
 *                      are required (as swiftsync_verify_engine_facts). An image id you name that is not a published
 *                      one caps the code at ZAPP_ASSUME_DEMO (CURRENT, BEHIND, TIP_UNCHECKED become DEMO; FAIL and
 *                      NOT_ON_YOUR_CHAIN stay; msg says why) unless network has ZAPP_ASSUME_OWN_IMAGE (0x80): you built
 *                      it yourself, and the codes are a published image's (decided 29.11.2026).
 *   expect:            as swiftsync_verify_facts (your tip: "<h>:<hash>@<tip height>" or "@<tip height>"; a bare
 *                      "<h>:<hash>" names a block, not your tip height: at most TIP_UNCHECKED); CURRENT needs
 *                      "<proof height>:<hash>@<proof height>" (and enough work); NULL: TIP_UNCHECKED.
 *   assumevalid_block: NULL for no assumevalid check; 32 bytes, internal order: the block to name as -assumevalid,
 *                      or 32 zero bytes for the proven tip. Any block but the tip needs `headers` from it to the tip.
 *   headers:           raw 80-byte headers, oldest first, the last one the proven tip (NULL for none). The snapshot
 *                      check needs them from genesis: they give each coin's creation MTP.
 *   snapshot:          a Core `dumptxoutset` file (NULL for no assumeutxo check). Its base block must be the proven tip.
 *   tracked:           NUL-terminated "<txid>:<vout>" lines, the BIP30-tracked coins (scripts/libzync/assume_inputs.py), or NULL.
 *   aout:              under every verdict but FAIL: the block and height named, the snapshot's coin count and amount, and Core's
 *                      hash_serialized_3 of it (64 hex digits and a NUL; the value a node pins in m_assumeutxo_data).
 * Optional inputs (assumevalid_block, headers, snapshot, tracked) are ABSENT only when NULL: a non-NULL pointer with
 * length 0 is an input given and empty (an empty snapshot or headers file), which FAILs. The WASM frame has no NULL, so
 * there an empty chunk means absent (review R3-5 L3).
 * A wrong headers file or tracked list can only make a true snapshot fail. Returns a ZAPP_ASSUME_* verdict (reason in msg). */
typedef struct {
    uint8_t  assumevalid_block[32];  /* internal order */
    uint32_t assumevalid_height;
    uint64_t snapshot_coins;
    uint64_t snapshot_value;         /* satoshis */
    char     hash_serialized_3[65];
} swiftsync_assume_result;

int swiftsync_verify_assume(const uint8_t* receipt, size_t receipt_len, uint8_t network, uint64_t now,
                            const char* image_hex, const uint8_t* vk, size_t vk_len, const uint8_t* vk_pin,
                            const char* expect, const uint8_t* assumevalid_block,
                            const uint8_t* headers, size_t headers_len, const uint8_t* snapshot, size_t snapshot_len,
                            const char* tracked, zapp_assume_chain* out, swiftsync_assume_result* aout,
                            char* msg, size_t msg_len);

#ifdef __cplusplus
}
#endif
#endif
