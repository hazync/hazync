/* swiftsync_verify.h: check a libzync chain proof (the chain from genesis, its coin log, and with the product image its
 * counting trie and live-coin hash) and facts about it, from C or C++. The same checks as the swiftsync-verify CLI;
 * link libswiftsync_verify.a (and -lpthread -ldl -lm). Thread-safe; no global state; never aborts on bad input.
 * Engine (OpenVM) proofs only since the cutover (27.11.2026): a RISC Zero receipt is checked with v0.27.1's library.
 * (E2 retired the SwiftSync hints file: no proof takes one, and the hints arguments are gone from both calls.) */
#ifndef HAZYNC_VERIFY_H
#define HAZYNC_VERIFY_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* The verdicts (engine/VERIFIER.md "Verdicts", 28.11.2026; the CLI's exit codes). SWIFTSYNC_VERIFY_OK is gone: a proof
 * alone cannot know it is stale, so a valid chain says what `expect` (your tip source) said about its tip. */
#define HAZYNC_VERIFY_CURRENT           0  /* genesis-anchored, enough work, and the tip is the tip `expect` names: only
                                                 "h:hash@h" (a stated tip height) gives it, never a bare "h:hash" */
#define HAZYNC_VERIFY_FAIL              1
#define HAZYNC_VERIFY_DEMO              2  /* a valid chain, but from a supplied anchor or below the minimum work;
                                                 also PROVEN FROM GENESIS TO h (01.12.2026): a chain from genesis under a
                                                 published image, not yet at the minimum work and the checkpoint (msg says
                                                 "PROVEN FROM GENESIS TO h") */
#define HAZYNC_VERIFY_BEHIND            3  /* as CURRENT, but the tip is in `expect`'s chain below its tip ("h:hash@t":
                                                 t - out->height blocks): a stale proof, it shows nothing after out->height */
#define HAZYNC_VERIFY_TIP_UNCHECKED     4  /* as CURRENT, but no `expect` stated where it stands: none, or a bare
                                                 "h:hash" (on your chain, your tip height not known; or at another
                                                 height); pass "h:hash@<your tip height>" */
#define HAZYNC_VERIFY_NOT_ON_YOUR_CHAIN 5  /* valid blocks, but the tip is not in `expect`'s chain (a fork, privately
                                                 mined blocks): a failure for anything that depends on the tip */

/* Back-compatible aliases: these verdict macros were SWIFTSYNC_VERIFY_* before v1.0.1 (15.12.2026), when the
 * verifier's verdict tokens were renamed HAZYNC_VERIFY_*. The values are unchanged; a C host that used the old
 * names still compiles. */
#define SWIFTSYNC_VERIFY_CURRENT           HAZYNC_VERIFY_CURRENT
#define SWIFTSYNC_VERIFY_FAIL              HAZYNC_VERIFY_FAIL
#define SWIFTSYNC_VERIFY_DEMO              HAZYNC_VERIFY_DEMO
#define SWIFTSYNC_VERIFY_BEHIND            HAZYNC_VERIFY_BEHIND
#define SWIFTSYNC_VERIFY_TIP_UNCHECKED     HAZYNC_VERIFY_TIP_UNCHECKED
#define SWIFTSYNC_VERIFY_NOT_ON_YOUR_CHAIN HAZYNC_VERIFY_NOT_ON_YOUR_CHAIN

#define SWIFTSYNC_NET_MAINNET 0
#define SWIFTSYNC_NET_SIGNET  1
#define SWIFTSYNC_IMG_COINLOG 0x10  /* OR into network: a coin-log image */
#define SWIFTSYNC_IMG_PRODUCT 0x20  /* OR into network: the product image (coin log, counting trie, live-coin hash) */
#define SWIFTSYNC_IMG_OWN     0x80  /* OR into network: you built the image image_hex names yourself. Without it an image
                                       id you name that is not a published one caps the result at HAZYNC_VERIFY_DEMO
                                       (CURRENT, BEHIND and TIP_UNCHECKED become DEMO; FAIL and NOT_ON_YOUR_CHAIN stay;
                                       msg says why); with it the codes are those of a published image (decided
                                       29.11.2026). A library before the bit refuses it (unknown network: FAIL). */

typedef struct {
    uint32_t height;         /* H */
    uint8_t  tip_hash[32];   /* the proven block at H, internal byte order (as uint256 holds it) */
    uint8_t  chainwork[32];  /* cumulative work at H, 32 bytes little-endian (as arith_uint256 serialises) */
    uint64_t utxo_leaves;    /* coins in the UTXO set at H */
    uint32_t profile;        /* bit 0 libzync, 1 scripts NOT checked (assumevalid), 2 signet, 4 coin log, 5 trie, 6 live-coin hash, 7 node format 2 */
} swiftsync_result;

/* Verify `receipt` (an engine proof file, .hze, or a .sspf bundle) under the image's PUBLISHED key, built into this
 * library since the Stage 4 freeze (reproduce/engine-release.tsv, 01.12.2026). For an image you rebuilt yourself, use
 * swiftsync_verify_engine_facts with its image id and key.
 *   network:     SWIFTSYNC_NET_*, OR SWIFTSYNC_IMG_COINLOG / SWIFTSYNC_IMG_PRODUCT.
 *   now:         the caller's clock, unix seconds (for time-too-new, §5 step 11).
 *   image_hex:   NULL for the published image id, or 64 hex digits (an id you rebuilt, §5 step 9): the result is
 *                then at most HAZYNC_VERIFY_DEMO unless network has SWIFTSYNC_IMG_OWN.
 *   anchor_json: NULL for genesis, or a ChainState JSON; the result is then at best HAZYNC_VERIFY_DEMO.
 *   out:         filled under every verdict but FAIL (under FAIL its fields would be the prover's word); may be NULL.
 *   msg/msg_len: optional buffer for a NUL-terminated description of the first failed check.
 * Step 7 of §5 is the caller's: `out->tip_hash` must be the block at `out->height` on its own most-work chain,
 * with `out->chainwork`. Returns HAZYNC_VERIFY_TIP_UNCHECKED (no tip source here: pass one as swiftsync_verify_facts'
 * `expect`), _DEMO or _FAIL. */
int swiftsync_verify(const uint8_t* receipt, size_t receipt_len,
                     uint8_t network, uint64_t now, const char* image_hex, const char* anchor_json,
                     swiftsync_result* out, char* msg, size_t msg_len);

/* As swiftsync_verify, plus zyncAPP facts (docs/libzync/ZYNCAPPS.md section 8). network: 0 mainnet, 1 signet, OR
 * 0x10 for a coin-log image, OR 0x20 for the product image (coin log + counting trie + live-coin hash). facts_json:
 * NUL-terminated JSON {"coins": [CoinFact], "journeys": [CoinJourney], "tries": [TrieFact] (counting-trie facts at the
 * tip: coin unspent / spent by / absent, a script's balance or complete history)}, or NULL; any other key, a value
 * that is not an object, or an unknown field inside a fact is FAIL (never read as "no facts"). expect: NUL-terminated,
 * from a source YOU trust (your node, an explorer), or NULL (TIP UNCHECKED); never take it from the fact server (an
 * "expect" key inside facts_json is FAIL). One of: "<height>:<hash>@<tip height>", your block at the proof's height and
 * your tip's height (getblockhash + getblockcount: CURRENT, BEHIND or NOT_ON_YOUR_CHAIN); "<height>:<hash>" (bare), a
 * block of your chain, NOT your tip height (the proof's tip there: TIP_UNCHECKED, never CURRENT; another block there:
 * NOT_ON_YOUR_CHAIN; a block at another height: TIP_UNCHECKED, it cannot place the tip); "@<tip height>", your chain ends below the proof's tip (NOT_ON_YOUR_CHAIN). Malformed: FAIL. A TrieFact that finds a coin
 * must carry its creating transaction ("origin", a TxFact; ZYNCAPPS.md).
 * Each TrieFact must carry its claimed answer in its own "expect" ("absent", "unspent:<sat>",
 * "spent:<sat>:<height>:<tx>:<input>"; for balance / history "never" or "<count>:<sat>"): this result returns only
 * whether the claim holds, so a trie fact without one is FAIL. Any fact that does not hold is FAIL (1), with its
 * reason in msg. THE FACTS ARE CURRENT ONLY WHEN THE RESULT IS HAZYNC_VERIFY_CURRENT (0): under any other code they
 * held at block out->height of a chain whose tip is not your current one (BEHIND: t - out->height blocks ago; an
 * unspent coin or a balance may have changed since), or not placed in yours (TIP_UNCHECKED, NOT_ON_YOUR_CHAIN, DEMO):
 * gate on 0, as the WASM modules' per-fact "ok" does (engine/VERIFIER.md "Facts under a verdict").
 *
 * CURRENT SAYS THE FACTS HOLD, NOT THAT THEY ANSWER YOUR QUESTION. The question's fields come inside facts_json, from the
 * fact server, so a server can truthfully answer a different one. A CoinFact or CoinJourney whose "at" is below the
 * proof's tip is FAIL here, with the reason in msg (a true UNSPENT at a lower height can be from before the spend, and
 * this result has no per-fact output to say so; Fable f2 #1, 30.11.2026): every fact this call accepts is about block
 * out->height. Before acting on a fact, check yourself that its script / txid / vout / position are the ones YOU
 * asked about, and read a TrieFact's answer from its own "expect" (unspent or spent: CURRENT means only that the form
 * the server sent holds). A fact about an earlier block: the CLI or the WASM verify_facts, which mark it NOT CURRENT
 * with the block it held at. docs/libzync/ZYNCAPPS.md section 8. */
int swiftsync_verify_facts(const uint8_t* receipt, size_t receipt_len,
                           uint8_t network, uint64_t now, const char* image_hex, const char* anchor_json,
                           const char* facts_json, const char* expect, swiftsync_result* out, char* msg, size_t msg_len);

/* As swiftsync_verify_facts, with the image's key (an engine proof file `HZE1` or a .sspf bundle, engine/VERIFIER.md).
 * image_hex is required. vk/vk_len: the image's verifying key file. vk_pin: 32 bytes, SHA-256 of that file, which you
 * must hold as the image's PUBLISHED pin (or your own build's): never compute it from the key you were handed, because
 * OpenVM's verifier trusts the key it is given (the image id does not authenticate a key). A key whose SHA-256 is not
 * vk_pin is FAIL. When image_hex names a published image whose record carries its own key (the published images
 * do), a vk_pin that is not that record's pin is FAIL too: a published id never vouches for a caller's key (Fable
 * f2 #3). out->profile has bit 7 (node format 2). */
int swiftsync_verify_engine_facts(const uint8_t* proof, size_t proof_len,
                                  uint8_t network, uint64_t now, const char* image_hex, const char* anchor_json,
                                  const uint8_t* vk, size_t vk_len, const uint8_t* vk_pin,
                                  const char* facts_json, const char* expect, swiftsync_result* out, char* msg, size_t msg_len);

/* The published engine image id for `network`, as 64 hex digits and a NUL; NULL for an unknown network. Static
 * storage. */
const char* swiftsync_image_id(uint8_t network);

#ifdef __cplusplus
}
#endif
#endif
