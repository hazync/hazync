// node test-facts-frame.mjs: verify_facts' frame (regression, 15.11.2026). From f713e3a6 the optional lineage chunk was
// read straight after the image id in verify_facts too, so the facts JSON was taken for a lineage: every verifyFacts
// call with facts failed, and so did verify with an expected tip (it goes through verify_facts). Since the cutover
// (27.11.2026): the engine chain's proof of mainnet 1..200 (../swiftsync-verify/tests/data/engine200) and its block-9 balance
// trie fact. Exit 1 on any wrong answer.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
// The glue ships as .js and is an ES module (a browser loads it with type="module"). Node before 22 reads a .js with no
// package.json as CommonJS, so load a .mjs copy: the same bytes, read as what they are, on every Node.
const glueCopy = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'ssv-glue-')), 'swiftsync-verify.mjs');
fs.copyFileSync(new URL('./swiftsync-verify.js', import.meta.url), glueCopy);
const { loadVerifier } = await import(pathToFileURL(glueCopy).href);
const v = await loadVerifier(fs.readFileSync(new URL('./target/wasm32-unknown-unknown/release/swiftsync_verify_wasm.wasm', import.meta.url)));
const D = (f) => fs.readFileSync(new URL(`../swiftsync-verify/tests/data/engine200/${f}`, import.meta.url));
const rcpt = D('proof.hze');
const fact = JSON.parse(D('trie_balance_hal.json').toString());
const TIP = '200:000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320';
const base = { network: 'mainnet', image: 'product', receipt: rcpt, imageHex: D('image_id').toString().trim(), vk: D('vk.bin'),
  pin: Buffer.from(D('vk.sha256').toString().trim(), 'hex') };
let bad = 0;
const check = (name, ok, got) => { bad += !ok; console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}  ${got}`); };

let r = v.verifyFacts({ ...base, facts: { tries: [fact] } });
// A 200-block chain is below Core's minimum chainwork, so the verdict is DEMO and a fact that holds reports ok:false with
// holds_at: 200 (the proof's height), behind: null, "NOT CURRENT: holds at block 200 of this chain, but the chain is not
// shown to be the network's" (engine/VERIFIER.md "Facts under a verdict") -- an answer, not a frame error.
const holds = (r) => r.facts?.length === 1 && r.facts[0].ok === false && r.facts[0].holds_at === 200 && r.facts[0].behind === null
  && /^NOT CURRENT: holds at block 200/.test(r.facts[0].what);
check('verifyFacts with a real balance fact: from-genesis, the fact holds on this chain', r.verdict === 'from-genesis' && holds(r), `${r.verdict} ${JSON.stringify(r.facts ?? r.error)}`);
r = v.verifyFacts({ ...base, facts: { tries: [fact] }, expect: TIP });
check('verifyFacts with the fact and the expected tip', r.verdict !== 'fail' && holds(r), `${r.verdict} ${JSON.stringify(r.facts ?? r.error)}`);
r = v.verify({ ...base, expect: TIP });
check('verify with an expected tip (the facts path, no facts)', r.verdict !== 'fail', `${r.verdict} ${r.error ?? ''}`);
r = v.verify({ ...base, expect: '200:' + '00'.repeat(32) });
// the refusal must be the tip comparison itself, not a frame error (the old wasm also gave 'fail', for the wrong reason)
check('a wrong expected tip is refused, by the tip check', r.verdict === 'fail' && r.checks?.some((c) => !c.ok && /^NOT ON YOUR CHAIN/.test(c.what)),
  `${r.verdict} ${JSON.stringify(r.checks ?? r.error)}`);
// the tip sources' grammar (28.11.2026): under a low-work chain from genesis a tip in the source's chain leaves
// from-genesis (demo before 01.12.2026), a chain that ends
// below it and a malformed source are fail; the verdict names are the new set, never 'ok'
// a bare h:hash names a block of your chain, not your tip height (29.11.2026): it also leaves demo, and its tip line
// says so (TIP UNCHECKED, pass h:hash@<your tip height>)
r = v.verify({ ...base, expect: TIP });
check('verify, expect a bare block of your chain: its tip line is TIP UNCHECKED', r.verdict === 'from-genesis'
  && r.checks?.some((c) => c.ok && /^TIP UNCHECKED: block 200 .*@<your tip height>/.test(c.what)), `${r.verdict} ${JSON.stringify(r.checks?.at(-1))}`);
for (const [name, e, want] of [['your tip at 200', TIP + '@200', 'from-genesis'], ['your tip, 12 blocks on', TIP + '@212', 'from-genesis'], ['a chain ending at 199', '@199', 'fail'], ['a malformed source', '200:abc', 'fail']]) {
  r = v.verify({ ...base, expect: e });
  check(`verify, expect ${name}`, r.verdict === want, `${r.verdict} ${JSON.stringify((r.checks ?? []).filter((c) => !c.ok))}`);
}
r = v.verify(base);
check('verify with no source: from-genesis, never ok', r.verdict === 'from-genesis' && r.behind === null && r.proven_to === 200, `${r.verdict} ${r.behind}`);
const bent = { ...fact, script_pubkey: fact.script_pubkey.replace(/.$/, (c) => (c === '0' ? '1' : '0')) };
r = v.verifyFacts({ ...base, facts: { tries: [bent] } });
// on a DEMO chain a fact that HOLDS also reports ok:false, so assert it does not hold
check('a fact for another script is refused', r.facts?.length === 1 && r.facts[0].ok === false && !holds(r), `${JSON.stringify(r.facts ?? r.error)}`);
// an unknown field in a trie fact is refused (TrieFact is deny_unknown_fields): a misspelled claim must not read as no claim
const { expect: claim, ...rest } = fact;
r = v.verifyFacts({ ...base, facts: { tries: [{ ...rest, expected: claim }] } });
check('a trie fact with an unknown field is refused', r.verdict === 'fail' && (r.checks ?? []).some((c) => !c.ok && /unknown field `expected`/.test(c.what)),
  `${r.verdict} ${JSON.stringify(r.checks ?? r.facts)}`);
// an unknown key in the facts wrapper is refused: `trie` for `tries` used to check ZERO facts
r = v.verifyFacts({ ...base, facts: { trie: [fact] } });
check('a facts wrapper with an unknown key is refused', r.verdict === 'fail' && (r.checks ?? []).some((c) => !c.ok && /unknown key "trie"/.test(c.what)),
  `${r.verdict} ${JSON.stringify(r.checks ?? r.facts)}`);
// Fable f2 #1: a fact about a block below the proof's tip held at that block: holds_at is that block, not the tip.
// The change output of block 170's transaction, UNSPENT after block 180 (spent in 181); Hal's coin at the tip is the control.
const at180 = JSON.parse(D('journey_change_170_at180.json').toString());
const atTip = JSON.parse(D('journey_hal_170.json').toString());
r = v.verifyFacts({ ...base, facts: { journeys: [at180, atTip] }, expect: TIP + '@200' });
check('a journey about block 180 holds at 180, the one about the tip at 200', r.verdict === 'from-genesis' && r.facts?.length === 2
  && r.facts[0].ok === false && r.facts[0].holds_at === 180 && /^NOT CURRENT: holds at block 180 /.test(r.facts[0].what)
  && r.facts[1].ok === false && r.facts[1].holds_at === 200, `${r.verdict} ${JSON.stringify(r.facts ?? r.error)}`);
// Fable f2 #10: ownImage is true or absent; "false", "0", 1 or an object is refused by the glue (by truthiness it
// lifted the DEMO cap); true, false and null are taken
for (const own of ['false', '0', 1, {}, true, false, null]) {
  let threw = null;
  try { v.verifyFacts({ ...base, facts: {}, ownImage: own }); } catch (e) { threw = e; }
  const refuse = typeof own !== 'boolean' && own !== null;
  const ok = refuse ? threw instanceof TypeError && /ownImage/.test(threw.message) : threw === null;
  bad += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ownImage ${JSON.stringify(own)} ${refuse ? 'refused' : 'taken'}${threw && !refuse ? ': ' + threw.message : ''}`);
}
// Bitcoin's supply after block 170, opened in the block-200 proof's block forest (30.12.2026): 8,500 BTC; one satoshi
// more is refused, the verdict is FAIL and no supply is reported.
{
  const sup = JSON.parse(D('supply_170.json').toString());
  const r1 = v.verifyFacts({ ...base, facts: { supplies: [sup] } });
  check('supply after block 170', r1.verdict !== 'fail' && r1.supplies?.length === 1 && r1.supplies[0].height === 170
    && r1.supplies[0].utxo_value === 850000000000 && r1.supplies[0].hash === '00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee',
    JSON.stringify(r1.supplies));
  const r2 = v.verifyFacts({ ...base, facts: { supplies: [{ ...sup, utxo_value: sup.utxo_value + 1 }] } });
  check('supply one satoshi more: refused', r2.verdict === 'fail' && r2.supplies?.length === 0, `${r2.verdict} ${JSON.stringify(r2.supplies)}`);
}
console.log(bad ? `${bad} FAILED` : 'FACTS_FRAME_OK');
process.exit(bad ? 1 : 0);
