// Hazync for JavaScript: ask a question about Bitcoin, get an answer you checked yourself. Browsers and Node 22+.
//
//   import { connect } from './hazync.js';
//   const hz = await connect();                              // the public board, tips compared with mempool.space
//   const r = await hz.deposit(txid, { vout: 1, amount: 4000000000 });
//   if (r.ok) credit(r.answer.amount);                        // ok: proven AND current (see "ok" below)
//   console.log(r.summary);                                   // one plain sentence
//
// Every answer comes from a server you do not have to trust (the public board, or your own). The library fetches the
// board's proof of Bitcoin's history from genesis and the answer, and checks both ON THIS DEVICE with the zAPP's own
// WebAssembly module, the same one each release publishes and signs. A server that lies, or answers another question
// than the one asked, gets a failed check, never a wrong answer.
//
// Questions (each returns a Result):
//   hz.proof()                                  the board's proof itself: how far Bitcoin is proven from genesis
//   hz.balance(addressOrScript)                 what an address holds, and in how many coins            (Coin check)
//   hz.history(addressOrScript)                 how many coins were ever paid to it, spent, and unspent   (Coin check)
//   hz.coin('<txid>:<vout>')                    is this coin unspent, or what spent it                  (Liveness)
//   hz.deposit(txid, { vout, amount, minDepth })  is this payment in a fully validated block, how deep     (Deposit)
//   hz.assumevalid()                            a block hash a node may give -assumevalid, and why        (Assume)
//   hz.statement(json, { purpose, nonce, maxAge })  a signed balance statement someone sent you          (Statement)
//
// A Result:
//   ok          true ONLY when the answer is proven AND the proof reaches the network's current tip (or is behind it
//               by the number of blocks in .behind), as your tip source says. Gate anything that matters on this.
//   verdict     'current' | 'behind' | 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' | 'demo' | 'fail'
//               (engine/VERIFIER.md "Verdicts"). 'from-genesis': proven from genesis, but the proof is still below
//               block 970,000 (Bitcoin Core's minimum chain work and the image's checkpoint), so it is not compared
//               with the live chain: true about the chain it proves, not yet shown to be the network's.
//   proven      true when the answer holds on the proof's chain (under any verdict but 'fail' / 'not-on-your-chain')
//   provenTo    the block the proof reaches from genesis
//   behind      blocks between the proof's tip and your tip source's ('behind'), else null
//   answer      the answer, as data (see each question), or null when nothing was proven
//   summary     one plain sentence, for a person
//   failed      the checks that failed, in the module's words ([] when none)
//   raw         the module's full result
//
// connect(options):
//   api      the board's API (default https://api.hazync.org/api); your own board or a mirror works the same
//   tip      where the live chain's tip comes from: 'mempool' (default: mempool.space, two questions per check: its
//            tip height and its block hash at the proof's height), false (no comparison: verdicts stop at
//            'tip-unchecked' / 'from-genesis', never ok), or async (height) => '<height>:<hash>@<tip height>' (your
//            own node; '@<tip height>' when its chain ends below height)
//   modules  where the zAPP modules are: a base URL (default: next to this file) or async (name) => bytes/Response;
//            names are hazync-verify, hazync-zapp-liveness, … ; files <name>.js and <name>.wasm
//   fetch    the fetch to use (default globalThis.fetch)

import { toScript } from './address.js';

const API = 'https://api.hazync.org/api';
const MEMPOOL = 'https://mempool.space/api';
const ACCEPTED = new Set(['current', 'behind']);
const WORDS = {
  current: 'proven, and the proof reaches the network\'s current tip',
  behind: 'proven, as of a proof some blocks behind the network\'s tip',
  'tip-unchecked': 'proven from genesis, but the tip was not compared with the live chain',
  'not-on-your-chain': 'NOT on the chain your tip source follows',
  'from-genesis': 'proven from genesis, below block 970,000, so not yet compared with the live chain',
  demo: 'a valid chain, not shown to be the network\'s',
  fail: 'NOT proven: a check failed',
};
const fmt = (n) => Number(n).toLocaleString('en-GB');
const btc = (sat) => `${(Number(sat) / 1e8).toLocaleString('en-GB', { maximumFractionDigits: 8 })} BTC`;
const short = (h) => `${h.slice(0, 8)}…${h.slice(-6)}`;
// the module's failed checks, and its per-fact refusals (a fact that does not hold says why, in its 'what')
const failedOf = (r) => [...(r?.checks || []).filter((c) => !c.ok),
  ...(r?.verdict === 'fail' ? (r?.facts || []).filter((c) => !c.ok && c.holds_at == null) : [])].map((c) => c.what);


export async function connect(options = {}) {
  const api = (options.api || API).replace(/\/$/, '');
  const f = options.fetch || globalThis.fetch.bind(globalThis);
  const tipOpt = options.tip === undefined ? 'mempool' : options.tip;
  const loaded = new Map();

  // the zAPP modules, loaded on first use: glue (.js, an ES module) and code (.wasm)
  async function bytesOf(name, ext) {
    if (typeof options.modules === 'function') return options.modules(`${name}.${ext}`);
    const url = new URL(`${name}.${ext}`, options.modules || new URL('./', import.meta.url));
    if (url.protocol === 'file:') {                      // Node: no fetch of file: URLs
      const { readFile } = await import('node:fs/promises');
      return new Uint8Array(await readFile(url));
    }
    return f(url);
  }
  function module(name, loader) {
    if (!loaded.has(name)) {
      loaded.set(name, (async () => {
        let glue;
        if (typeof options.modules === 'function') {
          const src = await options.modules(`${name}.js`);
          const text = typeof src === 'string' ? src : await new Response(src).text();
          glue = await import(`data:text/javascript,${encodeURIComponent(text)}`);
        } else {
          glue = await import(new URL(`${name}.js`, options.modules || new URL('./', import.meta.url)).href);
        }
        const wasm = await bytesOf(name, 'wasm');
        return glue[loader](wasm instanceof Uint8Array ? wasm : Promise.resolve(wasm));
      })());
    }
    return loaded.get(name);
  }

  async function get(path, what) {
    // an API key goes only to the Hazync API, never to the tip source or the module host
    const r = await f(`${api}${path}`, options.apiKey ? { cache: 'no-cache', headers: { 'X-API-Key': options.apiKey } } : { cache: 'no-cache' });
    if (!r.ok) {
      let why = `${r.status}`;
      try { why = (await r.json()).error || why; } catch { /* not JSON */ }
      const e = new Error(`${what}: ${why}`); e.status = r.status; throw e;
    }
    return r;
  }
  let proofCache = null;   // { at: ms, bytes }: the board's proof, refetched after 60 s (it moves every ~10 min)
  async function boardProof() {
    if (proofCache && Date.now() - proofCache.at < 60000) return proofCache.bytes;
    const bytes = new Uint8Array(await (await get('/zync/proof', 'the board has no proof')).arrayBuffer());
    proofCache = { at: Date.now(), bytes };
    return bytes;
  }

  // your tip source, for the proof's tip height H: '<H>:<hash>@<tip>' or '@<tip>'; undefined: no comparison
  async function expectAt(height) {
    if (tipOpt === false || !Number.isInteger(height)) return undefined;
    if (typeof tipOpt === 'function') return tipOpt(height);
    const base = typeof tipOpt === 'string' && tipOpt !== 'mempool' ? tipOpt.replace(/\/$/, '') : MEMPOOL;
    const o = { cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer' };
    const tip = Number((await (await f(`${base}/blocks/tip/height`, o)).text()).trim());
    if (!Number.isInteger(tip) || tip < 0) throw new Error('the tip source gave no tip height');
    if (tip < height) return `@${tip}`;
    const hash = (await (await f(`${base}/block-height/${height}`, o)).text()).trim().toLowerCase();
    if (!/^[0-9a-f]{64}$/.test(hash)) throw new Error('the tip source gave no block hash');
    return `${height}:${hash}@${tip}`;
  }

  function result(raw, verdict, { proven, provenTo, answer, says }) {
    const behind = verdict === 'behind' ? raw?.behind ?? null : null;
    const ok = ACCEPTED.has(verdict) && proven;
    const how = WORDS[verdict] || verdict;
    const summary = proven
      ? `${says}. ${how[0].toUpperCase()}${how.slice(1)}${provenTo != null ? ` (genesis to block ${fmt(provenTo)})` : ''}${behind ? `, ${fmt(behind)} blocks behind` : ''}.`
      : `Not proven: ${failedOf(raw)[0] || (holds(verdict) ? 'the answer does not match the board\'s proof' : how.replace(/^NOT proven: /, ''))}.`;
    return { ok, verdict, proven, provenTo: provenTo ?? null, behind, answer: proven ? answer : null, summary, failed: failedOf(raw), raw };
  }
  const holds = (verdict) => verdict !== 'fail' && verdict !== 'not-on-your-chain';

  // Coin check: a counting-trie fact, bound to the question asked (another script, kind or height is refused)
  async function trieFact(kind, input) {
    const spk = await toScript(input);
    const v = await module('hazync-verify', 'loadVerifier');
    const receipt = await boardProof();
    const base = { network: 'mainnet', image: 'product', receipt };
    const head = v.verify(base);
    if (head.verdict === 'fail') return result(head, 'fail', { proven: false });
    const fact = await (await get(`/zync/trie/${kind}/${spk}`, 'the fact service refused')).json();
    if (fact.kind !== kind || String(fact.script_pubkey || '').toLowerCase() !== spk || fact.at !== head.height) {
      const raw = { checks: [{ ok: false, what: `the server answered another question (kind ${fact.kind}, script ${short(String(fact.script_pubkey || ''))}, height ${fact.at}) than the one asked (${kind}, ${short(spk)}, ${head.height})` }] };
      return result(raw, 'fail', { proven: false });
    }
    const expect = await expectAt(head.height);
    const c = v.verifyFacts({ ...base, facts: { tries: [fact] }, expect });
    const fct = (c.facts || [])[0];
    const proven = holds(c.verdict) && !!fct && (fct.ok || fct.holds_at != null);
    // the numbers come from what the MODULE says holds (its checked words), never from the server's claim alone:
    //   balance  '… holds <n> unspent coin(s), <sat> sat, at height H'
    //   history  '… complete history at height H: <paid> coin(s) ever paid, <spent> spent, <n> unspent holding <sat> sat'
    const w = String(fct?.what || '');
    const bm = w.match(/holds ([0-9]+) unspent coin\(s\), ([0-9]+) sat, at height [0-9]+$/);
    const hm = w.match(/: ([0-9]+) coin\(s\) ever paid, ([0-9]+) spent, ([0-9]+) unspent holding ([0-9]+) sat$/);
    //   either   '… has NEVER been paid a spendable coin (height H)'   (a proven zero)
    const never = /has NEVER been paid a spendable coin \(height [0-9]+\)$/.test(w);
    const m = kind === 'balance' ? bm : hm;
    const read = proven && (!!m || never);
    const answer = !read ? null : never ? { script: spk, coins: 0, amount: 0, ...(kind === 'history' ? { paid: 0, spent: 0 } : {}), at: head.height, text: w }
      : kind === 'balance'
      ? { script: spk, coins: Number(bm[1]), amount: Number(bm[2]), at: head.height, text: w }
      : { script: spk, paid: Number(hm[1]), spent: Number(hm[2]), coins: Number(hm[3]), amount: Number(hm[4]), at: head.height, text: w };
    const pl = (n) => `${fmt(n)} coin${n === 1 ? '' : 's'}`;
    const says = !read ? '' : never ? `${short(spk)} has never been paid a spendable coin` : kind === 'balance' ? `${short(spk)} holds ${btc(answer.amount)} in ${pl(answer.coins)}`
      : `${short(spk)} has been paid ${pl(answer.paid)}: ${fmt(answer.spent)} spent, ${fmt(answer.coins)} unspent holding ${btc(answer.amount)}`;
    if (proven && !read) c.checks = [...(c.checks || []), { ok: false, what: `the module's answer is in a form this library does not read: ${w.slice(0, 160)}` }];
    return result(c, c.verdict, { proven: read, provenTo: head.height, answer, says });
  }

  return {
    async proof() {
      const v = await module('hazync-verify', 'loadVerifier');
      const receipt = await boardProof();
      const base = { network: 'mainnet', image: 'product', receipt };
      const head = v.verify(base);
      const r = head.verdict === 'fail' ? head : v.verify({ ...base, expect: await expectAt(head.height) });
      return result(r, r.verdict, { proven: holds(r.verdict), provenTo: r.height,
        answer: { height: r.height, tip: r.tip, coinsCreated: r.utxo_leaves }, says: `Every block from genesis to ${fmt(r.height)} is valid under Bitcoin Core's own rules` });
    },

    balance: (a) => trieFact('balance', a),
    history: (a) => trieFact('history', a),

    async coin(outpoint) {
      const m = String(outpoint).trim().toLowerCase().match(/^([0-9a-f]{64}):([0-9]{1,6})$/);
      if (!m) throw new Error('a coin is <txid>:<output number>');
      const [, txid, vout] = m;
      const z = await module('hazync-zapp-liveness', 'loadLiveness');
      const [receipt, resp] = await Promise.all([boardProof(), get(`/zapp/live/live/tip/${txid}/${vout}`, 'the liveness service refused')]);
      const a = await resp.json();
      if (typeof a.answer !== 'string' || !/^(unspent|spent:[0-9]+:[0-9]+:[0-9]+)$/.test(a.answer)) throw new Error('the liveness service answered in an unknown form');
      // the question is the caller's coin; the claim is the server's answer, which the proof must show
      const ask = { network: 'mainnet', image: 'product', receipt, liveness: [{ proof: a.proof, ask: `${txid}:${vout}@tip=${a.answer}` }] };
      const r = z.verifyLiveness({ ...ask, expect: await expectAt(a.at) });
      const s = a.answer.split(':');
      const answer = a.answer === 'unspent' ? { state: 'unspent', at: a.at }
        : { state: 'spent', at: a.at, spentIn: { height: Number(s[1]), tx: Number(s[2]), input: Number(s[3]) } };
      const says = answer.state === 'unspent' ? `${short(txid)}:${vout} is unspent after block ${fmt(a.at)}`
        : `${short(txid)}:${vout} was spent in block ${fmt(answer.spentIn.height)} (that block's transaction ${answer.spentIn.tx}, input ${answer.spentIn.input})`;
      return result(r, r.verdict, { proven: holds(r.verdict), provenTo: a.at, answer, says });
    },

    async deposit(txid, { vout = 0, amount, minDepth } = {}) {
      txid = String(txid).trim().toLowerCase();
      if (!/^[0-9a-f]{64}$/.test(txid)) throw new Error('a transaction ID is 64 hex characters');
      const z = await module('hazync-zapp-deposit', 'loadDeposit');
      const bundle = await (await get(`/zapp/deposit/deposit/${txid}`, 'no deposit bundle')).text();
      const ask = { txid, vout: Number(vout), allow_demo: true };
      if (amount !== undefined) ask.amount = Number(amount);
      if (minDepth !== undefined) ask.min_depth = Number(minDepth);
      let r = z.verifyDeposit({ bundle, ask });
      const H = r.statement?.tip_height;
      if (r.verdict !== 'fail' && Number.isInteger(H)) r = z.verifyDeposit({ bundle, ask: { ...ask, expect: await expectAt(H) } });
      const s = r.statement;
      const answer = s && { txid: s.txid, vout: s.output.vout, amount: s.output.amount, script: s.output.script, height: s.height,
        blockHash: s.block_hash, confirmations: s.confirmations, fullyValidated: s.block_fully_validated };
      const out = result(r, r.verdict, { proven: holds(r.verdict) && !!s, provenTo: s?.tip_height ?? r.proven_to,
        answer, says: s ? `${btc(s.output.amount)} to output ${s.output.vout} of ${short(s.txid)}, in block ${fmt(s.height)} (${s.block_fully_validated ? 'fully validated' : 'proof of work only'}), ${fmt(s.confirmations)} confirmations` : '' });
      out.ok = r.accepted === true;              // the module's own gate: the one field a deposit is credited on
      return out;
    },

    async assumevalid() {
      const z = await module('hazync-zapp-assume', 'loadAssume');
      const receipt = await boardProof();
      let r = z.verifyAssume({ network: 'mainnet', image: 'product', receipt, assumevalid: 'tip' });
      if (r.verdict !== 'fail') r = z.verifyAssume({ network: 'mainnet', image: 'product', receipt, assumevalid: 'tip', expect: await expectAt(r.height) });
      const av = r.assume?.assumevalid;
      const hash = av?.block;
      r.checks = [...(r.checks || []), ...(r.assume?.checks || [])];
      return result(r, r.verdict, { proven: holds(r.verdict) && !!hash, provenTo: r.height,
        answer: hash && { hash, height: av.height, flag: `-assumevalid=${hash}` },
        says: `A node may skip script checks up to block ${fmt(r.height)} with -assumevalid=${hash ? short(hash) : '?'}` });
    },

    async statement(json, { purpose, nonce, maxAge } = {}) {
      if (!purpose || !nonce) throw new Error('give the purpose and nonce YOU asked the holder to sign');
      const text = typeof json === 'string' ? json : JSON.stringify(json);
      const st = JSON.parse(text);
      const v = await module('hazync-zapp-statement', 'loadStatementVerifier');
      const receipt = await boardProof();
      const args = { network: 'mainnet', receipt, statement: text, purpose, nonce };
      const exp = await expectAt(st.height);
      const tipHeight = exp ? Number(exp.split('@')[1]) : undefined;
      const r = v.verifyStatement({ ...args, expect: exp, maxAge, tipHeight });
      const s = r.statement || {};
      const proven = holds(r.verdict) && s.holds_at != null;
      return result(r, r.verdict, { proven, provenTo: st.height,
        answer: { total: s.total, scripts: s.scripts, height: st.height, ageChecked: !!r.age_checked },
        says: `The holder of these scripts had ${btc(s.total ?? 0)} at block ${fmt(st.height)}` });
    },
  };
}
