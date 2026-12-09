# The data-embedding surface of untyped PQC leaves (P2MR 0xc2)

Draft note for the Delving thread / SHRINCSnet. Argues the case for *typed* PQC outputs over
free-form script, grounded in the live SHRINCSnet signet (height ~643, 09.12.2026). Honest about
bounds so it survives the obvious rebuttals.

## The mechanism

P2MR commits an output to a Merkle tree of leaves: `OP_2 <32-byte root>` (a 34-byte scriptPubKey,
`tb1z…`). Leaf version 0xc2 is a BIP342 tapscript for post-quantum keys; 0xc4 is for P-521. A real
0xc2 spend (signet tx `02a5896f…`) reveals a leaf script that ends in a typed `OP_CHECKSIG` over a
SHRINCS key, with a 565–581-byte SHRINCS signature as a witness item.

To fit SHRINCS signatures (stateless **5,777 B**, stateful up to 4,619 B), the 0xc2 leaf raises the
**per-stack-element limit to 6,000 bytes** — versus **520 bytes** in standard BIP342 tapscript and in
the 0xc4 (P-521) leaf (which further caps spends at 197-byte standardness). That raised limit is the
surface:

1. **A bigger general-purpose push.** The 6,000-byte limit applies to *every* push in a 0xc2 script,
   not only to signatures — an ~11.5× larger single-element data primitive than Bitcoin has today.
2. **Untyped positions.** 0xc2 is free-form script, so bytes in push positions are not constrained to
   *be* signatures. Arbitrary data in an `OP_FALSE OP_IF … OP_ENDIF` envelope (the inscription
   pattern) rides alongside a valid spend, each push up to 6,000 B.
3. **Spend-without-execution.** The spec itself notes single-leaf trees (m=0) and *unknown* leaf
   versions are consensus-valid **without running the script** — anyone-can-spend leaves whose
   revealed bytes consensus never validates. (Non-standard to relay today, but valid in a block.)

## Honest bounds (so we don't overclaim "disaster")

- **Total data per tx is still weight-bounded** — same block-weight ceiling as today's inscriptions.
  P2MR does not raise it. The delta is the *per-push* size and the *untyped* surface, not a new
  bulk-data capability.
- **Witness bytes are fee-paying** (4× discounted), so embedding is economically self-limiting, as
  now. Embedding 6,000 B costs ~1,500 vB (~1,500 sat at 1 sat/vB).
- **The 6,000-byte limit is not gratuitous** — stateless SHRINCS genuinely needs it. The criticism is
  not "big limit bad"; it is "an *untyped* big limit creates a general data primitive a *typed* field
  would not."
- **Mainnet already permits arbitrary embedding** (ordinals). This is an incremental widening, not a
  categorical new power.

## The point (ties to the typed-output / rung_tx proposal)

A typed output carries the identical 5,777-byte SHRINCS signature in a field that only deserialises
as a signature — same PQ security, same sizes — **without** handing every user a 6,000-byte
general-purpose push as a side effect, and **without** leaves that consensus skips. Untyped script
turns an unavoidable big-signature requirement into an avoidable big-data primitive; typing it closes
the surface at zero cost to legitimate users. That is the whole argument for the rung, now with
numbers: 520 → 6,000 B per push, plus unvalidated leaf bytes, versus a signature-only typed field.

## Evidence (proof txs) — pending

Constructed P2MR txs that embed arbitrary data, with the node's own verdict (`testmempoolaccept` via
SHRINCSnet's MCP), to show the surface is real and not theoretical:

- [ ] 0xc2 envelope: `OP_FALSE OP_IF <6000 B data> OP_ENDIF <key> OP_CHECKSIG` — standard/relayable,
      but needs a SHRINCS signature over the custom script (signer constraint; see below).
- [ ] Unknown-leaf-version data leaf — needs no signer (consensus-valid without execution), but
      non-standard to relay; the `testmempoolaccept` verdict (valid-but-nonstandard) is itself the
      finding.
- [ ] Record each txid / verdict and the embedded byte count here.

Signer note: SHRINCSnet's hosted wallet signs only its own fixed leaf scripts (`wallet_send`), so a
*signature-carrying* custom-script embed needs an independent SHRINCS signer; the no-signer
unknown-version path is constructable directly.
