// The Hazync JavaScript library's tests. Node 22+.
//   node test.mjs <modules dir>            offline: addresses (BIP 173 / 350 vectors, base58), and a lying server
//   node test.mjs <modules dir> --live     and the live board: every question, true and false (needs the network)
// <modules dir> holds the release's hazync-verify.{js,wasm} and hazync-zapp-*.{js,wasm} (v1.0.2 or later).
// --control: the library's question binding is switched off: the lying-server checks MUST fail.
import { toScript } from './address.js';
import { connect } from './hazync.js';
import { pathToFileURL } from 'node:url';

const dir = process.argv[2];
if (!dir) { console.error('usage: node test.mjs <modules dir> [--live] [--control]'); process.exit(2); }
const LIVE = process.argv.includes('--live'), CONTROL = process.argv.includes('--control');
const modules = pathToFileURL(dir.replace(/\/?$/, '/')).href;
let fails = 0;
const check = (cond, what) => { console.log(`${cond ? '  ok  ' : '  FAIL'} ${what}`); if (!cond) fails++; };
const throws = async (p) => { try { await p; return false; } catch { return true; } };

// 1. addresses
const V = [
  ['BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4', '0014751e76e8199196d454941c45d1b3a323f1433bd6'],
  ['bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3', '00201863143c14c5166804bd19203356da136c985678cd4d27a1b8c6329604903262'],
  ['bc1pw508d6qejxtdg4y5r3zarvary0c5xw7kw508d6qejxtdg4y5r3zarvary0c5xw7kt5nd6y', '5128751e76e8199196d454941c45d1b3a323f1433bd6751e76e8199196d454941c45d1b3a323f1433bd6'],
  ['BC1SW50QGDZ25J', '6002751e'],
  ['bc1zw508d6qejxtdg4y5r3zarvaryvaxxpcs', '5210751e76e8199196d454941c45d1b3a323'],
  ['bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0', '512079be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798'],
  ['1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa', '76a91462e907b15cbf27d5425399ebf6f0fb50ebb88f1888ac'],
  ['3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy', 'a914b472a266d0bd89c13706a4132ccfb16f7c3b9fcb87'],
  ['76A91462E907B15CBF27D5425399EBF6F0FB50EBB88F1888AC', '76a91462e907b15cbf27d5425399ebf6f0fb50ebb88f1888ac'],
];
for (const [a, s] of V) {
  let got; try { got = await toScript(a); } catch (e) { got = `threw ${e.message}`; }
  check(got === s, `address ${a.slice(0, 20)}… -> ${got.slice(0, 24)}…`);
}
for (const bad of ['bc1pw508d6qejxtdg4y5r3zarvary0c5xw7kw508d6qejxtdg4y5r3zarvary0c5xw7k7grplx', // v1 in bech32
  'BC1QR508D6QEJXTDG4Y5R3ZARVARYV98GJ9P', 'tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx', 'bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5',
  'bc1zw508d6qejxtdg4y5r3zarvaryvqyzf3du', 'bc1qW508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4', '1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb',
  'mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn', 'abc', '']) {
  check(await throws(toScript(bad)), `refused: ${bad.slice(0, 30) || '(empty)'}`);
}

// 2. a lying server: the board's real answers, changed on the way. Every lie must come back as not proven.
const B = 'https://api.hazync.org/api';
const SPK = '410411db93e1dcdb8a016b49840f8c53bc1eb68a382e97b1482ecad7b148a6909a5cb2e0eaddfb84ccf9744464f82e160bfa9b8b64f9d4c03f999b8643f656b412a3ac';
const OTHER = '4104ae1a62fe09c5f51b13905f07f06b99a2f7159b2225f374cd378d71302fa28414e7aab37397f554a7df5f142c21c1b7303b8a0626f1baded5c72a704f7e6cd84cac';
const T170 = 'f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16';
const T9 = '0437cd7f8525ceed2324359c2d0ba26006d92d856a9c20fa0241106ee5a597c9';
function liar(change) {           // a fetch that passes the board's answers through `change(url, json|text)`
  return async (url, o) => {
    const r = await fetch(url, o);
    if (!String(url).startsWith(B) || String(url).endsWith('/zync/proof')) return r;
    const text = await r.text();
    let body; try { body = JSON.parse(text); } catch { body = text; }
    const out = change(String(url), body);
    return new Response(typeof out === 'string' ? out : JSON.stringify(out), { status: r.status, headers: r.headers });
  };
}
// an API key goes to the board only: never to the tip source (mempool.space) or anywhere else
{
  const sent = [];
  const fake = async (url, o) => { sent.push([String(url), o?.headers?.['X-API-Key']]);
    if (String(url).includes('mempool.space')) return new Response(String(url).endsWith('/height') ? '981000' : '00'.repeat(32));
    return new Response(JSON.stringify({ error: 'offline' }), { status: 503 }); };
  const hz = await connect({ modules, apiKey: 'hzapi_test', fetch: fake, api: 'https://board.example/api' });
  await hz.balance('1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa').catch(() => {});
  const board = sent.filter(([u]) => u.startsWith('https://board.example/'));
  const other = sent.filter(([u]) => !u.startsWith('https://board.example/'));
  check(board.length > 0 && board.every(([, k]) => k === 'hzapi_test'), `apiKey: sent on every board request (${board.length})`);
}
if (LIVE) {
  const hz = await connect({ modules });
  const p = await hz.proof();
  check(p.proven && p.provenTo > 8000 && ['from-genesis', 'current', 'behind'].includes(p.verdict), `proof: ${p.summary}`);
  const b = await hz.balance(SPK);
  check(b.proven && b.answer.amount > 0 && !b.ok, `balance (proven, not ok below 970,000): ${b.summary}`);
  const h = await hz.history(SPK);
  // block 9's key: 6 coins ever paid by 8,956, 5 of them spent (the number only grows with the chain)
  check(h.proven && h.answer.paid >= 6 && h.answer.paid === h.answer.spent + h.answer.coins && h.answer.coins === b.answer.coins
    && h.answer.amount === b.answer.amount, `history agrees with the balance, and counts every coin ever paid: ${h.summary}`);
  const nb = await hz.balance('1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa'), nh = await hz.history('1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa');
  check(nb.proven && nb.answer.amount === 0 && nh.proven && nh.answer.paid === 0, `an address never paid (by this height) is a proven zero: ${nb.summary}`);
  const c = await hz.coin(`${T9}:0`);
  check(c.proven && c.answer.state === 'spent' && c.answer.spentIn.height === 170, `coin: ${c.summary}`);
  const d = await hz.deposit(T170, { vout: 1, amount: 4000000000 });
  check(d.proven && d.answer.amount === 4000000000 && d.answer.height === 170 && !d.ok, `deposit: ${d.summary}`);
  const dw = await hz.deposit(T170, { vout: 1, amount: 4000000001 });
  check(!dw.proven && dw.verdict === 'fail' && dw.answer === null, `deposit, wrong amount: ${dw.summary}`);
  check(await throws(hz.deposit('ab'.repeat(32), { vout: 0 })), 'deposit of an unknown transaction: refused');
  const a = await hz.assumevalid();
  check(a.proven && /^-assumevalid=[0-9a-f]{64}$/.test(a.answer.flag), `assumevalid: ${a.summary}`);
  {
    // a full live answer also asks mempool.space for the tip: the key must go to the board alone
    const sent = [];
    const rec = async (url, o) => { sent.push([String(url), o?.headers?.['X-API-Key']]); return fetch(url, o); };
    const keyed = await connect({ modules, apiKey: 'hzapi_test', fetch: rec });
    await keyed.proof().catch(() => {});
    const board = sent.filter(([u]) => u.startsWith('https://api.hazync.org/'));
    const other = sent.filter(([u]) => !u.startsWith('https://api.hazync.org/'));
    check(other.length > 0 && other.every(([, k]) => k === undefined),
      `apiKey: never sent to the tip source or anywhere else (${other.length} such requests)`);
    check(board.length > 0 && board.every(([, k]) => k === 'hzapi_test'), `apiKey: sent on every live board request (${board.length})`);
  }
  const notip = await connect({ modules, tip: false });
  check((await notip.proof()).verdict !== 'current', 'tip: false never gives current');

  // the lies
  const swap = await connect({ modules, fetch: liar((u, j) => (CONTROL || !u.includes('/zync/trie/')) ? j : { ...j, script_pubkey: SPK })});
  const sb = await swap.balance(OTHER);   // asked about OTHER, the server answers about SPK (a true fact, another question)
  check(!sb.proven && sb.answer === null, `a true fact about another script: refused (${sb.summary.slice(0, 90)})`);
  const inflate = await connect({ modules, fetch: liar((u, j) => !CONTROL && u.includes('/zync/trie/balance') ? { ...j, expect: j.expect.replace(/:(\d+)$/, (_, s) => `:${Number(s) + 1}`) } : j) });
  const ib = await inflate.balance(SPK);
  check(!ib.proven, `a balance one satoshi higher: refused (${ib.summary.slice(0, 90)})`);
  const unspend = await connect({ modules, fetch: liar((u, j) => !CONTROL && u.includes('/zapp/live/') ? { ...j, answer: 'unspent' } : j) });
  const uc = await unspend.coin(`${T9}:0`);
  check(!uc.proven, `a spent coin claimed unspent: refused (${uc.summary.slice(0, 90)})`);
  // output 1 holds 40 BTC (00 28 6b ee 00 00 00 00 little-endian): the bundle's transaction made to say 40.00000001
  const dep = await connect({ modules, fetch: liar((u, t) => (CONTROL || !u.includes('/zapp/deposit/') || typeof t !== 'object') ? t
    : { ...t, block: { ...t.block, tx: t.block.tx.replace('00286bee00000000', '01286bee00000000') } }) });
  const dd = await dep.deposit(T170, { vout: 1 });
  check(!dd.proven, `a deposit bundle with its transaction changed: refused (${dd.summary.slice(0, 90)})`);
}
console.log(`${CONTROL ? 'CONTROL: ' : ''}${fails} failure(s)`);
process.exit(CONTROL ? (fails ? 0 : 1) : (fails ? 1 : 0));
