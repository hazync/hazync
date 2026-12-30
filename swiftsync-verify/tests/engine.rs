//! `verify_engine` on a real engine proof (engine/VERIFIER.md step 4): the engine chain 1..200 from genesis, its proof
//! of block 200 (keys-ch: node format 2 + C heap; `hzengine wasm-inputs` wrote proof.hze, vk.bin and the key's pin),
//! checked by the statement checks; then the negatives, and the malformed files the receipt tests covered.
use swiftsync_verify::*;

const DIR: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/engine200");

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{DIR}/{n}")).unwrap_or_else(|e| panic!("{DIR}/{n}: {e}"))
}

/// The engine image as a record: the mainnet record (no image until the Stage 4 freeze) with this engine image's id.
fn image() -> &'static Image {
    let m = Image::by_network("mainnet").unwrap();
    let id = String::from_utf8(rd("image_id")).unwrap().trim().to_string();
    Box::leak(Box::new(Image {
        network: m.network,
        method_id_hex: Box::leak(id.into_boxed_str()),
        profile: m.profile,
        genesis_hash_hex: m.genesis_hash_hex,
        genesis_time: m.genesis_time,
        genesis_bits: m.genesis_bits,
        genesis_work: m.genesis_work,
        min_work_hex: m.min_work_hex,
        genesis_anchor_hex: m.genesis_anchor_hex,
        checkpoint_height: m.checkpoint_height,
        lineage: &[],
        engine_key: None,
        own_build: false,
    }))
}

fn pin() -> [u8; 32] {
    hex32(String::from_utf8(rd("vk.sha256")).unwrap().trim()).unwrap()
}

fn run(file: &[u8], img: &'static Image, vk: &[u8], pin: [u8; 32]) -> Report {
    verify_engine(&Inputs { receipt: file, image: img, anchor: None, now: 1_800_000_000 }, &EngineKey { bytes: vk, pin })
}

fn failed(r: &Report) -> Vec<String> {
    r.checks.iter().filter(|(ok, _)| !ok).map(|(_, s)| s.clone()).collect()
}

#[test]
fn engine_chain_block_200() {
    let (file, vk, img) = (rd("proof.hze"), rd("vk.bin"), image());
    let r = run(&file, img, &vk, pin());
    for (ok, s) in &r.checks {
        eprintln!("  [{}] {s}", if *ok { "ok" } else { "FAIL" });
    }
    // every check passes; 200 blocks from genesis on the published image, far below the minimum chain work and the
    // checkpoint: PROVEN FROM GENESIS TO 200 (01.12.2026; DEMO before)
    assert!(failed(&r).is_empty(), "failed: {:?}", failed(&r));
    assert_eq!(r.verdict, Verdict::FromGenesis(200));
    assert!(r.low_work);
    let cs = r.state.as_ref().unwrap();
    assert_eq!((cs.height, cs.profile), (200, 0xf1));
    assert!(r.checks[0].1.starts_with("engine proof verifies against image"));
    // review R3-4 M1: the report says where the image came from; the fixture's is the published core image (01.12.2026)
    assert!(img.is_published() && !img.caps_verdict());
    assert!(r.checks.iter().any(|(ok, l)| *ok && l.contains("is the published one, built into this checker")), "{:?}", r.checks);
    assert!(!r.caller_image && !r.image_capped);
}

#[test]
fn engine_negatives() {
    let (file, vk, img) = (rd("proof.hze"), rd("vk.bin"), image());
    let fails = |r: &Report, want: &str| {
        assert_eq!(r.verdict, Verdict::Fail);
        let f = failed(r);
        assert!(f.iter().any(|s| s.contains(want)), "want a failed check containing {want:?}, got {f:?}");
        eprintln!("  refused: {}", f[0]);
    };
    // the journal (the file's tail) with one bit changed: the public values no longer match
    let mut j = file.clone();
    let n = j.len() - 40;
    j[n] ^= 1;
    fails(&run(&j, img, &vk, pin()), "public values are not SHA-256 of this journal");
    // a proof byte changed
    let mut p = file.clone();
    p[8 + 1000] ^= 1;
    let r = run(&p, img, &vk, pin());
    assert_eq!(r.verdict, Verdict::Fail);
    assert!(r.state.is_none(), "no statement from a proof that did not verify");
    // a key that is not the pinned one, and the right key under another pin
    let mut k = vk.clone();
    let n = k.len() - 1;
    k[n] ^= 1;
    fails(&run(&file, img, &k, pin()), "not the image's pinned key");
    let mut pin2 = pin();
    pin2[0] ^= 1;
    fails(&run(&file, img, &vk, pin2), "not the image's pinned key");
    // another image id
    fails(&run(&file, Image::by_network("mainnet").unwrap().with_method_id(&"ab".repeat(32)).unwrap(), &vk, pin()),
          "not the published image's");
    // not an engine proof file: a RISC Zero receipt's first bytes, and a truncated file
    fails(&run(&[1, 0, 0, 0, 7, 7, 7, 7, 7], img, &vk, pin()), "the file is an engine proof");
    fails(&run(&file[..6], img, &vk, pin()), "the file is an engine proof");
    // plain verify on the network record: the published image, its key built in (no id or key given), the real
    // proof's checks pass (DEMO: below the minimum work); a RISC Zero receipt's bytes are refused, with the reason
    assert!(is_engine_proof(&file));
    let r = verify(&Inputs { receipt: &file, image: Image::by_network("mainnet").unwrap(), anchor: None, now: 1_800_000_000 });
    assert!(failed(&r).is_empty() && r.verdict == Verdict::FromGenesis(200) && r.low_work, "{:?}", r.checks);
    let r = verify(&Inputs { receipt: &[1, 0, 0, 0, 7, 7, 7, 7], image: img.with_engine_key_unchecked(vk.clone()), anchor: None, now: 1_800_000_000 });
    fails(&r, "v0.27.1");
}

/// Coin facts (zync-path from the engine chain's history.bin) checked against the verified engine state, as
/// `swiftsync-verify --coin` does after `verify`: block 1's coinbase unspent at 200 (with its preimage, which an UNSPENT
/// answer requires), block 9's coinbase spent in block 170 (Satoshi to Hal).
#[test]
fn engine_coin_facts() {
    let (file, vk, img) = (rd("proof.hze"), rd("vk.bin"), image());
    let r = run(&file, img, &vk, pin());
    let cs = r.state.as_ref().unwrap();
    let fact = |n: &str| -> CoinFact { serde_json::from_slice(&rd(n)).unwrap() };
    for n in ["coin_unspent_0.json", "coin_spent_8.json"] {
        let ok = check_coin_fact(cs, r.undo_from, &fact(n));
        eprintln!("  {n}: {ok:?}");
        assert!(ok.is_ok(), "{n}: {ok:?}");
    }
    assert!(check_coin_fact(cs, r.undo_from, &fact("coin_spent_8.json")).unwrap().contains("170"), "spent in block 170");
    // negatives: a path node changed; the preimage's value changed; the unspent answer without its preimage; the spent
    // coin claimed unspent
    let mut f = fact("coin_unspent_0.json");
    let p0 = f.path[0].clone();
    f.path[0] = format!("{}{}", if p0.starts_with('0') { "1" } else { "0" }, &p0[1..]);
    assert!(check_coin_fact(cs, r.undo_from, &f).is_err(), "a changed path node");
    let mut f = fact("coin_unspent_0.json");
    f.preimage.as_mut().unwrap().value += 1;
    assert!(check_coin_fact(cs, r.undo_from, &f).is_err(), "a preimage that is not the coin's");
    let mut f = fact("coin_unspent_0.json");
    f.preimage = None;
    assert!(check_coin_fact(cs, r.undo_from, &f).is_err(), "an unspent answer without its preimage");
    let mut f = fact("coin_spent_8.json");
    f.spent_by = None;
    assert!(check_coin_fact(cs, r.undo_from, &f).is_err(), "a spent coin claimed unspent");
}

/// The key in the image RECORD (what a published engine image will carry): plain `verify` checks an engine file, so
/// every caller of `verify` (corecheck, the zAPPs) gets engine proofs with no new parameter.
#[test]
fn engine_key_in_the_record() {
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let img = image().with_engine_key_unchecked(vk.clone());
    assert_eq!(img.engine_key.unwrap().pin_hex, hex(&pin()), "the record's pin is the key file's SHA-256");
    let r = verify(&Inputs { receipt: &file, image: img, anchor: None, now: 1_800_000_000 });
    assert!(failed(&r).is_empty(), "failed: {:?}", failed(&r));
    assert_eq!(r.verdict, Verdict::FromGenesis(200));
    // a record without a key: refused with the reason
    let r = verify(&Inputs { receipt: &file, image: image(), anchor: None, now: 1_800_000_000 });
    assert_eq!(r.verdict, Verdict::Fail);
    assert!(failed(&r)[0].contains("has no engine verifying key"), "{:?}", failed(&r));
    // a record whose key is another file: the pin is that file's, so the engine check refuses the key at the image
    // id (the pin is "right" for the wrong key: what a record built from a wrong key would do)
    let mut k2 = vk.clone();
    let n = k2.len() - 1;
    k2[n] ^= 1;
    let r = verify(&Inputs { receipt: &file, image: image().with_engine_key_unchecked(k2), anchor: None, now: 1_800_000_000 });
    assert_eq!(r.verdict, Verdict::Fail);
    eprintln!("  record with another key: {}", failed(&r)[0]);
}

/// proof_journal's framing is verify-core's: the same journal as unpack, and the verified state's own journal.
#[test]
fn proof_journal_reads_the_engine_file() {
    let file = rd("proof.hze");
    let j = proof_journal(&file).unwrap();
    assert_eq!(&j.bytes[..], hazync_engine_verify_unpack_journal(&file));
    let cs: ChainState = decode_journal(&j).unwrap();
    assert_eq!(cs.height, 200);
    assert!(proof_journal(&file[..6]).is_err());
}

fn hazync_engine_verify_unpack_journal(file: &[u8]) -> &[u8] {
    // the layout as verify-core writes it (HZE1, u32 LE proof length, proof, journal)
    let n = u32::from_le_bytes(file[4..8].try_into().unwrap()) as usize;
    &file[8 + n..]
}

/// Counting-trie facts at the engine chain's tip (zync-path trie on the engine chain's trie at 200, node format 2), each
/// with its claimed answer, and the coin journey of Hal's coin (zync-path journey): checked against the verified
/// engine state, as `swiftsync-verify --trie / --journey` do after `verify`.
#[test]
fn engine_trie_facts_and_journey() {
    let (file, vk, img) = (rd("proof.hze"), rd("vk.bin"), image());
    let r = run(&file, img, &vk, pin());
    let cs = r.state.as_ref().unwrap();
    let trie = |n: &str| -> TrieFact { serde_json::from_slice(&rd(n)).unwrap() };
    for n in ["trie_coin_hal.json", "trie_balance_hal.json", "trie_history_hal.json", "trie_coin_absent.json"] {
        let v = check_trie_fact(cs, r.undo_from, &trie(n));
        eprintln!("  {n}: {v:?}");
        assert!(v.is_ok(), "{n}: {v:?}");
    }
    // a claimed answer the trie does not give: refused
    for (n, bad) in [("trie_coin_hal.json", "unspent:1000000001"), ("trie_balance_hal.json", "2:1000000000"),
                     ("trie_history_hal.json", "never"), ("trie_coin_absent.json", "unspent:1")] {
        let mut f = trie(n);
        f.expect = Some(bad.into());
        assert!(check_trie_fact(cs, r.undo_from, &f).is_err(), "{n} claiming {bad}");
    }
    // the journey: created in block 170, unspent at 200
    let j: CoinJourney = serde_json::from_slice(&rd("journey_hal_170.json")).unwrap();
    let ok = check_coin_journey(cs, r.undo_from, &j);
    eprintln!("  journey: {ok:?}");
    assert!(ok.is_ok());
}

/// Fable f2 #1: a fact about a block below the proof's tip is never `ok`, under CURRENT too. The change output of block
/// 170's transaction (f4184fc5...9e16:1, log position 171) was spent in block 181; its journey with the coin state
/// after block 180 (`zync-path coin history.bin 200 180 171`) truly says UNSPENT at 180. Under CURRENT (the zero-work
/// image, own build, `200:<hash>@200`) it used to be `{"ok": true, "holds_at": 200, "behind": 0}`.
#[test]
fn a_fact_below_the_tip_is_not_current() {
    const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
    let m = image();
    let zero: &'static Image = Box::leak(Box::new(Image {
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000", checkpoint_height: 0, ..*m
    })).as_own_build();
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let j: CoinJourney = serde_json::from_slice(&rd("journey_change_170_at180.json")).unwrap();
    let tip: CoinJourney = serde_json::from_slice(&rd("journey_hal_170.json")).unwrap();
    for (claim, want, behind) in [(format!("200:{H200}@200"), Verdict::Current, Some(20)),
                                  (format!("200:{H200}@212"), Verdict::Behind(12), Some(32)),
                                  (format!("200:{H200}"), Verdict::TipUnchecked, None)] {
        let mut r = run(&file, zero, &vk, pin());
        judge_report_tip(&mut r, Some(&claim));
        assert_eq!(r.verdict, want, "{claim}");
        let cs = r.state.as_ref().unwrap();
        let line = check_coin_journey(cs, r.undo_from, &j);
        assert!(line.as_ref().is_ok_and(|l| l.contains("UNSPENT at height 180")), "{line:?}");
        let facts = FactStanding::json_all(&[(j.fact.at, line), (tip.fact.at, check_coin_journey(cs, r.undo_from, &tip))], r.verdict, cs.height);
        eprintln!("  {claim}: {}", facts[0]);
        assert_eq!((facts[0]["ok"].clone(), facts[0]["holds_at"].clone(), facts[0]["behind"].clone()),
                   (false.into(), 180.into(), serde_json::json!(behind)), "{claim}");
        assert!(facts[0]["what"].as_str().unwrap().starts_with("NOT CURRENT: holds as of block 180"), "{claim}: {}", facts[0]);
        // the control: the journey about the tip is ok under CURRENT only
        assert_eq!(facts[1]["ok"], want == Verdict::Current, "{claim}");
        assert_eq!(facts[1]["holds_at"], 200, "{claim}");
        let mark = FactStanding::of_at(true, r.verdict, cs.height, 180).mark();
        assert!(mark.starts_with("NOT CURRENT: holds at block 180"), "{mark}");
    }
}

/// Malformed files, each a FAIL from `verify` and never a panic (a panic is an abort in the CLI, the C ABI and WASM:
/// panic = "abort"). The engine counterparts of the RISC Zero receipt cases (fuzz round 11-17): bytes appended, a
/// journal that is not whole words, a truncated file, and lengths that run past the file.
#[test]
fn malformed_files_are_a_fail() {
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let img = image().with_engine_key_unchecked(vk);
    let v = |b: &[u8]| verify(&Inputs { receipt: b, image: img, anchor: None, now: 1_800_000_000 });
    assert!(failed(&v(&file)).is_empty(), "the control verifies");
    let mut cases: Vec<(&str, Vec<u8>)> = Vec::new();
    let mut t = file.clone();
    t.push(0);
    cases.push(("a byte appended (the journal is then not whole words)", t));
    let mut t = file.clone();
    t.extend_from_slice(&[0, 0, 0, 0]);
    cases.push(("a word appended", t));
    cases.push(("the last byte cut", file[..file.len() - 1].to_vec()));
    cases.push(("cut inside the proof", file[..file.len() / 2].to_vec()));
    cases.push(("the magic alone", b"HZE1".to_vec()));
    let mut t = file.clone();
    t[4..8].copy_from_slice(&u32::MAX.to_le_bytes());
    cases.push(("a proof length past the file", t));
    let mut t = file.clone();
    t[4..8].copy_from_slice(&0u32.to_le_bytes());
    cases.push(("a zero proof length", t));
    let n = u32::from_le_bytes(file[4..8].try_into().unwrap()) as usize;
    cases.push(("no journal", file[..8 + n].to_vec()));
    for (what, b) in &cases {
        let r = v(b);
        assert_eq!(r.verdict, Verdict::Fail, "{what}");
        assert!(r.state.is_none(), "{what}: no statement from a file that did not verify");
        eprintln!("  {what}: {}", failed(&r)[0]);
    }
    // the framing reader agrees: a journal not whole words decodes to an error, not a panic
    let mut t = file.clone();
    t.push(0);
    let j = proof_journal(&t).unwrap();
    assert!(decode_journal::<ChainState>(&j).unwrap_err().contains("not whole words"));
}

/// vectors/manifest.json's reference values for a second implementation: the coin forest at mainnet height 200 is the
/// engine proof's verified state.
#[test]
fn manifest_reference_values_are_the_engine_states() {
    let m: serde_json::Value = serde_json::from_slice(&std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/vectors/manifest.json")).unwrap()).unwrap();
    let u = &m["reference_values"]["coin_log_mainnet_200"];
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let r = run(&file, image(), &vk, pin());
    let cs = r.state.as_ref().unwrap();
    assert_eq!(cs.utxo_leaves, u["leaves"].as_u64().unwrap());
    assert_eq!(cs.utxo_value, u["utxo_value"].as_u64().unwrap());
    let roots: Vec<(usize, String)> = cs.utxo_roots.iter().enumerate().filter_map(|(i, r)| r.map(|r| (i, hex(&r)))).collect();
    let want: Vec<(usize, String)> = u["roots"].as_object().unwrap().iter().map(|(k, v)| (k.parse().unwrap(), v.as_str().unwrap().to_string())).collect();
    assert_eq!(roots, want);
    assert_eq!(hex(&empty_smt_root()), m["reference_values"]["empty_smt_root"].as_str().unwrap());
}

/// Review R2-5 #1: the reader's constructor takes the caller's pin and refuses any other key bytes; before, the only
/// public constructor (now `with_engine_key_unchecked`) pinned a key to its own SHA-256, so a key that arrived with the
/// proof passed.
#[test]
fn the_pinned_constructor_refuses_another_key() {
    use sha2::Digest as _;
    let vk = rd("vk.bin");
    let pin: [u8; 32] = sha2::Sha256::digest(&vk).into();
    let file = rd("proof.hze");
    let img = image().with_pinned_engine_key(vk.clone(), &pin).expect("the fixture key under its own pin");
    assert_ne!(verify(&Inputs { receipt: &file, image: img, anchor: None, now: 1_800_000_000 }).verdict, Verdict::Fail);
    let mut other = vk.clone();
    other[100] ^= 1;
    let e = image().with_pinned_engine_key(other, &pin).err().expect("another key under the pin is refused");
    assert!(e.contains("not the image's pinned key"), "{e}");
    assert!(image().with_pinned_engine_key(vk, &[7u8; 32]).is_err(), "the key under another pin");
}

/// The tip verdicts on the real proof (28.11.2026): under an image with no minimum work and no checkpoint the chain
/// 1..200 is valid, so `verify` gives TIP UNCHECKED and a source's claim moves it to each verdict; on the real mainnet
/// record (below the minimum work) every claim leaves PROVEN FROM GENESIS TO 200 (DEMO before 01.12.2026), and one not on
/// the chain is FAIL.
#[test]
fn tip_verdicts_on_the_real_proof() {
    const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
    let other = format!("{}1", &H200[..63]);
    let m = image();
    let zero: &'static Image = Box::leak(Box::new(Image {
        network: m.network, method_id_hex: m.method_id_hex, profile: m.profile, genesis_hash_hex: m.genesis_hash_hex,
        genesis_time: m.genesis_time, genesis_bits: m.genesis_bits, genesis_work: m.genesis_work,
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000", genesis_anchor_hex: m.genesis_anchor_hex,
        checkpoint_height: 0, lineage: &[], engine_key: None, own_build: false,
    }));
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let judged = |img: &'static Image, claim: Option<&str>| {
        let mut r = run(&file, img, &vk, pin());
        judge_report_tip(&mut r, claim);
        r
    };
    // the zero-work image carries the published core id (01.12.2026): never capped, with or without --own-image; the
    // cap on a caller-named id is the library's test (caller_named_images_cap), as no real proof is of another id
    let own = zero.as_own_build();
    assert!(!zero.caps_verdict() && !own.caps_verdict());
    assert_eq!(run(&file, own, &vk, pin()).verdict, Verdict::TipUnchecked);
    let r = run(&file, zero, &vk, pin());
    assert_eq!((r.verdict, r.caller_image, r.image_capped), (Verdict::TipUnchecked, false, false));
    assert!(r.checks.iter().any(|(ok, l)| *ok && l.contains("is the published one, built into this checker")), "{:?}", r.checks);
    // (claim, under --own-image, the same published id without it (the same verdict: never capped), on the real mainnet record)
    use Verdict::*;
    let cases: Vec<(Option<String>, Verdict, Verdict, Verdict)> = vec![
        (None, TipUnchecked, TipUnchecked, FromGenesis(200)),
        // a bare h:hash names a block of your chain, not your tip height (29.11.2026): never CURRENT
        (Some(format!("200:{H200}")), TipUnchecked, TipUnchecked, FromGenesis(200)),
        (Some(format!("200:{H200}@200")), Current, Current, FromGenesis(200)),
        (Some(format!("200:{H200}@212")), Behind(12), Behind(12), FromGenesis(200)),
        (Some(format!("201:{other}")), TipUnchecked, TipUnchecked, FromGenesis(200)),
        // under a low-work chain (PROVEN FROM GENESIS, a DEMO before) NOT ON YOUR CHAIN is FAIL, as before
        (Some(format!("200:{other}")), NotOnYourChain, NotOnYourChain, Fail),
        (Some(format!("200:{other}@212")), NotOnYourChain, NotOnYourChain, Fail),
        (Some("@199".into()), NotOnYourChain, NotOnYourChain, Fail),
        (Some(format!("199:{H200}")), TipUnchecked, TipUnchecked, FromGenesis(200)),
        (Some("200:nothex".into()), Fail, Fail, Fail),
    ];
    for (c, want_own, want_named, want_main) in cases {
        let r = judged(own, c.as_deref());
        assert_eq!(r.verdict, want_own, "{c:?}: {:?}", r.checks.last());
        let r = judged(zero, c.as_deref());
        assert_eq!(r.verdict, want_named, "{c:?} under the published id without --own-image: {:?}", r.checks.last());
        assert!(!r.image_capped, "{c:?}: a published image is never capped");
        assert_eq!(judged(m, c.as_deref()).verdict, want_main, "{c:?} on the mainnet record");
        assert_eq!(judged(m.as_own_build(), c.as_deref()).verdict, want_main, "{c:?}: --own-image does not lift a low-work chain");
    }
    // control: a broken proof is FAIL whatever the claim (no state: nothing to place)
    let mut bad = file.clone();
    let n = bad.len();
    bad[n / 2] ^= 1;
    let mut r = run(&bad, own, &vk, pin());
    judge_report_tip(&mut r, Some(&format!("200:{H200}")));
    assert_eq!(r.verdict, Verdict::Fail);
}

/// Bitcoin's supply after a block below the tip, opened in the engine proof's block forest: blocks 1..170 each made
/// 50 BTC and none paid a fee, and block 170's payment to Hal moved value without changing it, so 8,500 BTC; at the tip
/// 200, 10,000 BTC. Any change to the totals, the header or the path is refused, and so is a block past the tip.
#[test]
fn engine_supply_facts() {
    let (file, vk, img) = (rd("proof.hze"), rd("vk.bin"), image());
    let r = run(&file, img, &vk, pin());
    let cs = r.state.as_ref().unwrap();
    let recs = libzync::history::decode_all(&rd("history.bin")).unwrap();
    let f = supply_fact(&recs, 170, 200).unwrap();
    assert_eq!(f.hash, "00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee", "block 170");
    let (_, sat) = check_supply_fact(cs, r.undo_from, &f).unwrap();
    // the WASM test (test-facts-frame.mjs) reads this fact; written once: HAZYNC_WRITE_SUPPLY=1 cargo test
    if std::env::var("HAZYNC_WRITE_SUPPLY").is_ok() { std::fs::write(format!("{DIR}/supply_170.json"), serde_json::to_string_pretty(&f).unwrap()).unwrap(); }
    assert_eq!(serde_json::from_slice::<SupplyFact>(&rd("supply_170.json")).unwrap().utxo_value, 850_000_000_000, "the recorded fact");
    assert_eq!(sat, 850_000_000_000);
    assert_eq!(cs.utxo_value, 1_000_000_000_000, "the tip's own total");
    let mut g = f.clone(); g.utxo_value += 1;
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "one satoshi more");
    let mut g = f.clone(); g.utxo_leaves += 1;
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "a coin more");
    let mut g = f.clone(); g.utxo_roots.pop();
    assert!(check_supply_fact(cs, r.undo_from, &g).unwrap_err().contains("utxo_roots"), "a root missing");
    let mut g = f.clone(); g.utxo_roots.swap(0, 1);
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "roots out of order");
    let mut g = f.clone(); g.block_path[0] = "00".repeat(32);
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "a changed path node");
    let mut g = f.clone(); g.height = 169;
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "block 170's totals claimed for 169");
    let mut g = f.clone(); g.hash.replace_range(62..64, "ef");
    assert!(check_supply_fact(cs, r.undo_from, &g).is_err(), "another block's hash");
    let mut g = f.clone(); g.height = 201;
    assert!(check_supply_fact(cs, r.undo_from, &g).unwrap_err().contains("above the proof's tip"), "past the tip");
    let back: SupplyFact = serde_json::from_str(&serde_json::to_string(&f).unwrap()).unwrap();
    assert_eq!(check_supply_fact(cs, r.undo_from, &back).unwrap().1, sat, "round trip");
    let mut v = serde_json::to_value(&f).unwrap(); v["extra"] = serde_json::json!(1);
    assert!(serde_json::from_value::<SupplyFact>(v).is_err(), "unknown fields refused");
}
