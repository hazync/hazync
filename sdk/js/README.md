# Hazync for JavaScript

Ask a question about Bitcoin and get an answer you checked yourself. Browsers and Node 22+, no dependencies.

```js
import { connect } from './hazync.js';

const hz = await connect();
const r = await hz.deposit('f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16', { vout: 1, amount: 4000000000 });

if (r.ok) credit(r.answer.amount);   // proven, and the proof reaches the network's current tip
console.log(r.summary);
// 40 BTC to output 1 of f4184fc5…1e9e16, in block 170 (fully validated), 8,787 confirmations.
// Proven from genesis, below block 970,000, so not yet compared with the live chain (genesis to block 8,956).
```

The answers come from a server you don't have to trust: the public board at api.hazync.org, or your own. For each
question the library fetches the board's proof of Bitcoin's history from genesis and the server's answer. It then checks
both on your device, with the zAPP's own WebAssembly module, the one each Hazync release publishes and signs. If a server
lies, or answers a different question than the one you asked, you get a failed check, never a wrong answer.

## Questions

| Call | Answers | zAPP |
|---|---|---|
| `hz.proof()` | how far Bitcoin is proven from genesis | the core |
| `hz.balance(address)` | what an address holds, and in how many coins | Coin check |
| `hz.history(address)` | how many coins were ever paid to it, how many are spent, and what's left | Coin check |
| `hz.coin('<txid>:<vout>')` | is this coin unspent, or what spent it | Liveness |
| `hz.deposit(txid, { vout, amount, minDepth })` | is this payment in a fully validated block, and how deep | Deposit |
| `hz.assumevalid()` | a block hash a node may give `-assumevalid`, and why it is safe | Assume |
| `hz.statement(json, { purpose, nonce, maxAge })` | a signed balance statement someone sent you | Statement |

An address can be any mainnet address (`1…`, `3…`, `bc1q…`, `bc1p…`) or an output script in hex. A bad checksum or
another network's address is refused, never "corrected" into a different script.

## What you get back

Every call returns the same shape:

| Field | Meaning |
|---|---|
| `ok` | `true` only when the answer is proven and the proof reaches the network's current tip, or is behind it by `behind` blocks. Gate anything that matters on this. |
| `verdict` | `current`, `behind`, `tip-unchecked`, `not-on-your-chain`, `from-genesis`, `demo` or `fail` |
| `proven` | the answer holds on the proof's chain |
| `provenTo` | the block the proof reaches from genesis |
| `answer` | the answer as data, or `null` when nothing was proven |
| `summary` | one plain sentence |
| `failed` | the checks that failed, in the module's words |
| `raw` | the module's full result |

`from-genesis` means every block from genesis to `provenTo` is proven, but the proof is still below block 970,000 (Bitcoin
Core's minimum chain work and the image's checkpoint), so it isn't compared with the live chain yet. The answer is true
about the chain the proof covers. `ok` stays `false` until the board's proof passes that point.

A question about a block the board's proof hasn't reached yet is refused with the board's reason (for example "not
proven yet"). The reach climbs as the board proves the chain.

## Options

```js
const hz = await connect({
  api: 'https://api.hazync.org/api',   // the board; your own board or a mirror works the same
  tip: 'mempool',                       // where the live tip comes from (below)
  modules: './',                        // where the zAPP modules are: a base URL, or async (file) => bytes
  apiKey: 'hzapi_…',                    // optional: your API key, sent only to the board
});
```

- `tip: 'mempool'` (the default) asks mempool.space two things per check: its tip height, and its block hash at the
  proof's height. Nothing about your question is sent there.
- `tip: false` makes no comparison, so verdicts stop at `tip-unchecked` or `from-genesis` and `ok` is never true.
- `tip: async (height) => '<height>:<hash>@<tip height>'` uses your own node. Return `'@<tip height>'` when its chain
  ends below `height`.

- `apiKey`: answers are free today and need no key. A key, sent as the `X-API-Key` header and only to `api`, is for
  higher limits and for business plans once those start: see [Ask for a zApp](../../docs/ASK_FOR_A_ZAPP.md), or
  write to defenwycke@hazync.org.

The board learns which question you asked. To keep that private, run your own board.

## The modules

The library loads each zAPP's module the first time you use it: `hazync-verify`, `hazync-zapp-liveness`,
`hazync-zapp-deposit`, `hazync-zapp-assume` and `hazync-zapp-statement`, each a `.js` and a `.wasm` file. They're in every
Hazync release, signed with the rest (`SHA256SUMS.txt`). Download them from the release, check them against its signed
checksums, and put them next to `hazync.js` (or point `modules` at them).

## Tests

```sh
node test.mjs <modules dir>                    # addresses: BIP 173 / 350 vectors, base58, refusals
node test.mjs <modules dir> --live             # every question against the live board, true and false,
                                               # and four lies a server could tell (each must be refused)
node test.mjs <modules dir> --live --control   # the library's checks switched off: the four lie checks MUST fail
```
