# SHRINCS test vectors — provenance

`shrincs_vectors.json` (41 vectors: 29 valid, 12 invalid) is vendored unmodified from the
SHRINCSnet Bitcoin Core fork, which ships them as the normative known-answer set for SHRINCS:

- repo:   https://github.com/shrincsnet/bitcoin-dev
- branch: 26-12-08-p2mr-shrincs-p521
- commit: d8b78453361927175ce9c3c4465bd9294659f26a
- path:   src/test/data/shrincs_vectors.json
- fetched 09.12.2026 via `gh api ... -H "Accept: application/vnd.github.raw"` (published DATA, not executed)

Each entry: { pubkey (48 B hex), msg (hex), ctx (hex), sig (hex), valid (bool), comment }.
Coverage: stateful depth 1/3/4/70 (balanced + unbalanced, counters 0-70), stateless (5777 B),
and negatives (other message/context, extended message, complemented indicator, leaf index out of
range, all-zero sigs). Used to validate the Hazync SHRINCS verifier, as the fips205 crate was used
for SLH-DSA. (No trusted published crate exists for SHRINCS's non-standard parameters.)
