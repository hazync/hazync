//! `zapp-statement`: the balance statement zyncAPP's CLI (docs/libzync/STATEMENT_ZAPP.md), a zAPP module of its own
//! (docs/libzync/ZYNCAPPS.md §9) on the core verifier's library. The checker, and as subcommands the producer (until
//! 15.11.2026 the separate `zync-statement`):
//!
//!   zapp-statement [--network mainnet|signet] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--expect <height>:<hash>@<tip height>] [--mempool | --mempool-url <base>]
//!                  [--bitcoin-cli "<command>"] [--purpose <text> --nonce <text>] [--max-age <blocks>] [--now <unix seconds>]
//!                  <proof.hze> <statement.json>
//!
//! `--image` / `--vk`: the engine core image id and its verifying key file (engine/VERIFIER.md). Without them the core
//! image is the network's published one, its key built in (since the Stage 4 freeze, 01.12.2026). An image id that is
//! not a published one needs its key, taken as your own build's (pinned as given), and caps the verdict at DEMO unless
//! `--own-image` says you built it yourself (decided 29.11.2026; FAIL and NOT ON YOUR CHAIN stay).
//!
//! The core proof is verified by `swiftsync_verify::verify`, the same checks as `swiftsync-verify` (real proof, image,
//! profile, anchor, block forest, time-too-new). Then the statement: its network, core image, height and block are the
//! proof's; each balance fact holds against the proof's trie root; the total is their sum; each script's BIP-322
//! signature verifies over the statement's message; purpose and nonce are the ones you give. The chain-identity flags
//! are every zAPP CLI's (zapp-common).
//!
//! `--max-age <blocks>`: block H must be at most that many blocks behind the network's tip, as `--bitcoin-cli`
//! (`getblockcount`) or `--mempool` (`/blocks/tip/height`) gives it (every source given must agree): a bound on the n of
//! a BEHIND n verdict (a statement BEHIND more than that is FAIL). Without it the verdict line says H's age was not
//! checked: the coins may have moved in any block after H.
//!
//! The verdict (engine/VERIFIER.md "Verdicts"): exit 0 `ZAPP_STATEMENT_CURRENT` (block H is your source's current tip),
//! 3 `ZAPP_STATEMENT_BEHIND` (H is in your source's chain, n blocks below its tip: the balances are as of H, n blocks
//! ago), 4 `ZAPP_STATEMENT_TIP_UNCHECKED` (no source placed H at your tip: none, or a bare `--expect H:hash`, which
//! names a block of your chain but not your tip height), 5 `ZAPP_STATEMENT_NOT_ON_YOUR_CHAIN`, 2
//! `ZAPP_STATEMENT_DEMO` (everything holds, but the chain's work is below Core's minimum or no --purpose / --nonce was
//! given), 1 `ZAPP_STATEMENT_FAIL`. The statement's line is `[ok]` only under CURRENT; under any other verdict it is
//! `[NOT CURRENT: holds at block H]` (engine/VERIFIER.md "Facts under a verdict").
//!
//! The producer: makes a balance statement for the checker.
//!
//!   zapp-statement draft --receipt <core proof.hze> [--image <hex> --vk <key file> --vk-sha256 <hex>] --trie <state_<H>.trie>
//!                        --purpose <text> --nonce <text> [--network mainnet|signet] <scriptPubKey hex>...      a statement with no signatures (stdout)
//!   zapp-statement message <statement.json>                                    the exact text each script must sign
//!   zapp-statement sign <statement.json> --keys <file>                         signs the entries it holds keys for
//!   zapp-statement add-sig <statement.json> <scriptPubKey hex> simple|full|legacy <base64>
//!                                                                              a signature made by another wallet
//!   zapp-statement test-key <file> [--uncompressed]                                           a NEW random key, for tests: its WIF to
//!                                                                              <file> (mode 0600), its scripts to stdout
//!
//! `--keys`: one WIF private key per line (# comments). Each key signs for its P2WPKH, P2SH-P2WPKH and P2TR (key path,
//! no script tree) scripts in BIP-322 simple and its P2PKH and P2PK scripts in BIP-322 full (P2PK in the key's own form,
//! compressed or uncompressed, as the WIF says). Keys are never printed. A wallet
//! that signs BIP-322 messages itself (or Bitcoin Core `signmessage` for P2PKH: format legacy) signs the `message`
//! text, and `add-sig` files its signature. `sign` and `add-sig` rewrite the statement file in place.


use std::process::exit;
use swiftsync_verify::{unhex, verify, Inputs, TipStatus, Verdict};
use zapp_common::Identity;
use zapp_statement::{self as statement, check_statement, Challenge, Statement};

/// Every line this CLI prints goes through [`statement::printable`]: its text may hold a statement's fields, a library's
/// error that echoes them, or a file name, and a line break in any of them would print a line of the attacker's choosing
/// (a forged `ZAPP_STATEMENT_CURRENT:`, review 11-18).
fn fail(m: &str) -> ! {
    println!("ZAPP_STATEMENT_FAIL: {}", statement::printable(m));
    exit(1)
}

fn die(m: &str) -> ! {
    eprintln!("zapp-statement: {}", statement::printable(m));
    std::process::exit(1);
}

fn read_statement(p: &str) -> Statement {
    let b = std::fs::read(p).unwrap_or_else(|e| die(&format!("{p}: {e}")));
    serde_json::from_slice(&b).unwrap_or_else(|e| die(&format!("{p}: not a statement ({e})")))
}

/// Writes the statement atomically: a temporary file beside it, then a rename, so an interrupted `sign` never leaves a
/// half-written statement in place of the draft.
fn write_statement(p: &str, st: &Statement) {
    let tmp = format!("{p}.tmp-{}", std::process::id());
    std::fs::write(&tmp, serde_json::to_string_pretty(st).unwrap() + "\n")
        .and_then(|_| std::fs::rename(&tmp, p))
        .unwrap_or_else(|e| { let _ = std::fs::remove_file(&tmp); die(&format!("{p}: {e}")) });
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    match a.first().map(|s| s.as_str()) {
        Some("draft" | "message" | "sign" | "add-sig" | "test-key") => produce(a),
        _ => {
            std::panic::set_hook(Box::new(|i| {
                println!("ZAPP_STATEMENT_FAIL: {}", format!("{i}").escape_debug());
                exit(1);
            }));
            check(a)
        }
    }
}

/// The producer's flags and positional arguments, `a[0]` being the subcommand: walked in order, a flag in `names` takes
/// the next argument as its value whatever it looks like (`--purpose --nonce` is the purpose "--nonce"), and is given at
/// most once (a repeat is refused, not resolved to one of its values); every other argument is positional.
fn producer_flags(a: &[String], names: &[&str]) -> (std::collections::HashMap<String, String>, Vec<String>) {
    let (mut f, mut pos) = (std::collections::HashMap::new(), Vec::new());
    let mut it = a.iter().skip(1);
    while let Some(x) = it.next() {
        if names.contains(&x.as_str()) {
            let v = it.next().unwrap_or_else(|| die(&format!("{x} needs a value")));
            if f.insert(x.clone(), v.clone()).is_some() { die(&format!("{x}: give it once")) }
        } else {
            pos.push(x.clone());
        }
    }
    (f, pos)
}

/// The producer (draft, message, sign, add-sig, test-key).
fn produce(a: Vec<String>) {
    match a.first().map(|s| s.as_str()) {
        Some("draft") => {
            let (f, pos) = producer_flags(&a, &["--receipt", "--image", "--vk", "--vk-sha256", "--trie", "--purpose", "--nonce", "--network"]);
            let need = |n: &str| f.get(n).cloned().unwrap_or_else(|| die(&format!("draft: {n} is required")));
            let (rp, tp, purpose, nonce) = (need("--receipt"), need("--trie"), need("--purpose"), need("--nonce"));
            let network = f.get("--network").cloned().unwrap_or_else(|| "mainnet".into());
            let scripts: Vec<Vec<u8>> = pos.iter()
                .map(|s| unhex(s).unwrap_or_else(|| die(&format!("{s:?}: not a scriptPubKey in hex"))))
                .collect();
            if scripts.is_empty() { die("draft: give at least one scriptPubKey"); }
            // as every zAPP resolves it (zapp_corecheck::image_for; "regtest" only under the tests-only regtest-test feature)
            // no --image: the network's published core image, its key built in (since the Stage 4 freeze, 01.12.2026)
            let image = zapp_corecheck::image_for(&network, f.get("--image").map(|s| s.as_str()).unwrap_or(""), false, false)
                .unwrap_or_else(|e| die(&e));
            let image = match f.get("--vk") {
                Some(vkp) => {
                    // the key pinned by the CALLER (review R1-6 #1): never pinned to itself
                    let pin = f.get("--vk-sha256").cloned();
                    let vk = swiftsync_verify::read_pinned_key(vkp, pin.as_deref(), "--vk").unwrap_or_else(|e| die(&e));
                    let pinb = swiftsync_verify::hex32(pin.as_deref().unwrap_or_default().trim()).unwrap_or_default();
                    zapp_corecheck::with_key(image, &vk, &pinb).unwrap_or_else(|e| die(&e))
                }
                None if image.engine_key.is_some() => image,
                None => die("draft: --image names an image that is not a published one: give --vk and --vk-sha256 (your own build's)"),
            };
            let receipt = std::fs::read(&rp).unwrap_or_else(|e| die(&format!("{rp}: {e}")));
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
            let rep = verify(&Inputs { receipt: &receipt, image, anchor: None, now });
            let cs = match (&rep.verdict, rep.state) {
                (Verdict::Fail, _) | (_, None) => die(&format!("{rp}: the receipt does not verify: {}",
                    rep.checks.iter().filter(|c| !c.0).map(|c| c.1.as_str()).collect::<Vec<_>>().join("; "))),
                (_, Some(cs)) => cs,
            };
            let tb = std::fs::read(&tp).unwrap_or_else(|e| die(&format!("{tp}: {e}")));
            let trie = libzync::trie_store::TrieStore::from_bytes(&tb).unwrap_or_else(|e| die(&format!("{tp}: not a trie snapshot ({e:?})")));
            let st = statement::draft(&cs, &trie, &scripts, &purpose, &nonce).unwrap_or_else(|e| die(&e));
            println!("{}", serde_json::to_string_pretty(&st).unwrap());
        }
        Some("message") => {
            let st = read_statement(a.get(1).unwrap_or_else(|| die("message <statement.json>")));
            print!("{}", statement::message(&st).unwrap_or_else(|e| die(&e)));
        }
        Some("sign") => {
            let (f, pos) = producer_flags(&a, &["--keys"]);
            let [p] = pos.as_slice() else { die("sign <statement.json> --keys <file>") };
            let kp = f.get("--keys").cloned().unwrap_or_else(|| die("sign: --keys <file> is required"));
            let mut text = std::fs::read_to_string(&kp).unwrap_or_else(|e| die(&format!("{kp}: {e}")));
            let mut keys: Vec<bitcoin::PrivateKey> = text.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with('#'))
                .enumerate()
                // the key itself is never echoed, only its line number
                .map(|(i, l)| bitcoin::PrivateKey::from_wif(l).unwrap_or_else(|_| die(&format!("{kp}: key {} is not a WIF private key", i + 1))))
                .collect();
            let mut st = read_statement(p);
            let n = statement::sign(&mut st, &keys).unwrap_or_else(|e| die(&e));
            // the keys are not needed past here: overwrite them where that is cheap (the secp key and the file's text;
            // copies the libraries made on the way are not reached)
            for k in keys.iter_mut() { k.inner.non_secure_erase(); }
            // SAFETY: zero bytes are valid UTF-8
            unsafe { text.as_bytes_mut().fill(0) };
            drop(text);
            write_statement(p, &st);
            let left = st.entries.iter().filter(|e| e.signature.is_empty()).count();
            eprintln!("zapp-statement: signed {n} entr{}; {left} still unsigned", if n == 1 { "y" } else { "ies" });
        }
        Some("add-sig") => {
            let (Some(p), Some(spk), Some(fmt), Some(sig)) = (a.get(1), a.get(2), a.get(3), a.get(4)) else {
                die("add-sig <statement.json> <scriptPubKey hex> simple|full|legacy <base64>")
            };
            let mut st = read_statement(p);
            let msg = statement::message(&st).unwrap_or_else(|e| die(&e));
            let want = unhex(spk).unwrap_or_else(|| die("scriptPubKey: not hex"));
            let net = st.network.clone();
            let e = st.entries.iter_mut().find(|e| unhex(&e.fact.script_pubkey).as_deref() == Some(&want[..]))
                .unwrap_or_else(|| die("no entry for that script"));
            // refuse a signature that would not verify, rather than file it
            statement::check_signature(&net, &want, fmt, sig, &msg).unwrap_or_else(|x| die(&x));
            e.format = fmt.clone();
            e.signature = sig.clone();
            write_statement(p, &st);
        }
        Some("test-key") => {
            use std::io::{Read, Write};
            use std::os::unix::fs::OpenOptionsExt;
            let p = a.get(1).unwrap_or_else(|| die("test-key <file>"));
            let k = loop {
                let mut b = [0u8; 32];
                std::fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut b)).unwrap_or_else(|e| die(&e.to_string()));
                if let Ok(k) = bitcoin::secp256k1::SecretKey::from_slice(&b) {
                    let mut k = bitcoin::PrivateKey::new(k, bitcoin::Network::Bitcoin);
                    k.compressed = !a.iter().any(|x| x == "--uncompressed");
                    break k
                }
            };
            let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(p)
                .unwrap_or_else(|e| die(&format!("{p}: {e} (test-key never overwrites a file)")));
            let mut wif = k.to_wif();
            writeln!(f, "{wif}").unwrap_or_else(|e| die(&e.to_string()));
            // SAFETY: zero bytes are valid UTF-8
            unsafe { wif.as_bytes_mut().fill(0) };
            for ((s, _), name) in statement::scripts_for_key(&k).iter().zip(if k.compressed { &["p2pkh", "p2sh-p2wpkh", "p2wpkh", "p2tr", "p2pk"][..] } else { &["p2pkh", "p2pk"][..] }) {
                println!("{name} {}", swiftsync_verify::hex(s));
            }
        }
        _ => die("usage: zapp-statement draft|message|sign|add-sig (see the source header)"),
    }
}

/// The checker.
fn check(a: Vec<String>) {
    let mut it = a.into_iter();
    let (mut network, mut image_hex, mut id) = ("mainnet".to_string(), None, Identity::default());
    let mut vk_path: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let (mut purpose, mut nonce, mut now_arg, mut files) = (None, None, None, Vec::new());
    let mut max_age: Option<u32> = None;
    // you built the core image --image names yourself: else an image that is not a published one caps the verdict at DEMO
    let mut own_image = false;
    let need = |it: &mut dyn Iterator<Item = String>, f: &str| it.next().unwrap_or_else(|| fail(&format!("{f} needs a value")));
    // each flag once, as zapp-common's identity flags: a repeat would silently keep whichever came last (a wrapper that
    // appends its caller's arguments would have its --purpose / --nonce overridden; review 11-18)
    let mut seen: Vec<String> = Vec::new();
    let mut once = |f: &str| if seen.iter().any(|s| s == f) { fail(&format!("{f}: give it once")) } else { seen.push(f.to_string()) };
    while let Some(a) = it.next() {
        if matches!(a.as_str(), "--network" | "--image" | "--vk" | "--vk-sha256" | "--purpose" | "--nonce" | "--now" | "--max-age") { once(&a); }
        match a.as_str() {
            "--network" => network = need(&mut it, &a),
            "--image" => image_hex = Some(need(&mut it, &a)),
            "--vk" => vk_path = Some(need(&mut it, &a)),
            "--vk-sha256" => vk_pin = Some(need(&mut it, &a)),
            "--purpose" => purpose = Some(need(&mut it, &a)),
            "--nonce" => nonce = Some(need(&mut it, &a)),
            "--now" => now_arg = Some(need(&mut it, &a)),
            "--max-age" => max_age = Some(need(&mut it, &a).parse().unwrap_or_else(|_| fail("--max-age: a number of blocks"))),
            "--own-image" => own_image = true,
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("unknown flag {f:?} (see the source header)")),
            _ => files.push(a),
        }
    }
    let [receipt, stf] = files.as_slice() else { fail("give <receipt> <statement.json>") };
    // the image as every zAPP resolves it (zapp_corecheck::image_for): the network's published one, its key built in
    // (since the Stage 4 freeze, 01.12.2026), unless --image names another; a key given is pinned by the CALLER (review
    // R1-6 #1): never pinned to itself
    let image = zapp_corecheck::image_for_own(&network, image_hex.as_deref().unwrap_or(""), false, false, own_image)
        .unwrap_or_else(|e| fail(&format!("--image: {e}")));
    let image = match vk_path.as_deref() {
        Some(vkp) => {
            let vk = swiftsync_verify::read_pinned_key(vkp, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&e));
            let pinb = swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default();
            zapp_corecheck::with_key(image, &vk, &pinb).unwrap_or_else(|e| fail(&format!("--image: {e}")))
        }
        None if image.engine_key.is_some() => image,
        None => fail("--image names an image that is not a published one: give --vk <its key file> and --vk-sha256 <its pin> (your own build's)"),
    };
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).expect("clock").as_secs();
    let now = match now_arg.map(|v| v.parse::<u64>()) {
        None => clock,
        Some(Ok(t)) if t <= clock => t,
        _ => fail("--now: unix seconds, not later than this clock"),
    };
    let rb = std::fs::read(receipt).unwrap_or_else(|e| fail(&format!("{receipt:?}: {e}")));
    let st: Statement = std::fs::read(stf).map_err(|e| e.to_string())
        .and_then(|b| serde_json::from_slice(&b).map_err(|e| e.to_string()))
        .unwrap_or_else(|e| fail(&format!("{stf:?}: not a balance statement ({e})")));
    // chain identity and freshness (zapp-common: the same flags as every zAPP CLI and the core verifier's): the lookup
    // sources are asked about the height the receipt has SHOWN (a receipt that does not verify asks no source), and
    // their claim (or a given --expect) is judged with the core proof (zapp_corecheck::verify_core)
    let (claim, sources) = if id.needs_lookup() {
        let pre = zapp_corecheck::verify_core(&rb, image, None, now, None).report;
        match pre.state.filter(|_| pre.verdict != Verdict::Fail) {
            Some(cs) => zapp_common::expect_for_core(&id, image.network, &cs),
            None => (None, Vec::new()),
        }
    } else {
        (id.expect.clone(), Vec::new())
    };
    let core = zapp_corecheck::verify_core(&rb, image, None, now, claim.as_deref());
    let (mut rep, tip) = (core.report, core.tip);
    // the core's OWN DEMO (low work), not the caller-image cap, which statement_verdict applies last
    let core_demo = rep.statement_demo();
    let core_genesis = rep.genesis_height();
    let mut failed = zapp_corecheck::zapp_failed(&rep, tip) || sources.iter().any(|c| !c.0);
    rep.checks.splice(0..0, sources);
    let mut challenged = false;
    let mut age_line: Option<String> = None;
    // the statement's own line among the checks: its marker follows the verdict (29.11.2026)
    let mut stmt_line: Option<usize> = None;
    if let Some(cs) = rep.state.clone().filter(|_| rep.verdict != Verdict::Fail) {
        if let Some(m) = max_age {
            // the age from the SAME claim the verdict judged (CURRENT: the tip is block H; BEHIND n: H + n), never from a
            // second lookup that could straddle a new block (review round 5); a lookup only when no claim placed the tip
            let placed = match tip { TipStatus::Current => Some(cs.height), TipStatus::Behind(n) => cs.height.checked_add(n), _ => None };
            let got = match placed {
                Some(t) => Ok((t, vec![format!("the network's tip is block {t} (the tip claim the verdict judged)")])),
                None => zapp_common::tip_height(&id, image.network),
            };
            match got.and_then(|(t, lines)| {
                rep.checks.extend(lines.into_iter().map(|l| (true, l)));
                statement::check_age(cs.height, t, m)
            }) {
                Ok(l) => { rep.checks.push((true, l.clone())); age_line = Some(l); }
                Err(e) => { rep.checks.push((false, format!("--max-age: {e}"))); failed = true }
            }
        }
        let ch = Challenge { purpose: purpose.as_deref(), nonce: nonce.as_deref() };
        match check_statement(&cs, rep.undo_from, &st, &ch) {
            Ok(c) => { challenged = c.challenged; stmt_line = Some(rep.checks.len()); rep.checks.push((true, c.line)); }
            Err(e) => { rep.checks.push((false, format!("statement: {e}"))); failed = true }
        }
    } else {
        rep.checks.push((false, "statement NOT checked: the core check failed (the receipt, or its tip against your source)".into()));
        failed = true;
    }
    // the verdict (engine/VERIFIER.md "Verdicts"): a statement not compared with your challenge is DEMO, as low work is
    let (v, why) = statement::statement_verdict(failed, core_demo, core_genesis, challenged, rep.caller_image, &tip);
    let h = st.height;
    for (i, (ok, what)) in rep.checks.iter().enumerate() {
        let mark = if stmt_line == Some(i) { swiftsync_verify::FactStanding::of(*ok, v, h).mark() }
            else if *ok { "ok".to_string() } else { "FAIL".to_string() };
        println!("  [{mark}] {}", statement::printable(what));
    }
    let age = match &age_line {
        Some(l) => format!("; {}", statement::printable(l)),
        None => "; its age is NOT checked (give --max-age)".to_string(),
    };
    match v {
        Verdict::Fail => println!("ZAPP_STATEMENT_FAIL: {} check(s) failed", rep.checks.iter().filter(|c| !c.0).count()),
        Verdict::Current => println!("ZAPP_STATEMENT_CURRENT: the statement holds at block {h}, your source's current tip{age}"),
        Verdict::Behind(n) => println!("ZAPP_STATEMENT_BEHIND: {n} block(s): the statement holds at block {h}, {n} block(s) below your source's tip: the balances are as of block {h}, and the coins may have moved in the {n} block(s) since{age}"),
        Verdict::TipUnchecked => println!("ZAPP_STATEMENT_TIP_UNCHECKED: the statement holds at block {h}, but {}: whether block {h} is your current tip is not known ({}){age}", swiftsync_verify::TIP_UNPLACED, swiftsync_verify::TIP_HOW),
        Verdict::NotOnYourChain => println!("ZAPP_STATEMENT_NOT_ON_YOUR_CHAIN: the statement holds on valid blocks to {h}, but block {h} is NOT in your source's chain: the balances are not your chain's"),
        Verdict::FromGenesis(g) => println!("ZAPP_STATEMENT_FROM_GENESIS: the statement holds at block {h} of a chain PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain{}{age}",
            if why.is_empty() { String::new() } else { format!("; {}", statement::printable(&why.join("; "))) }),
        Verdict::Demo => println!("ZAPP_STATEMENT_DEMO: the statement holds, but {}{age}", statement::printable(&why.join("; "))),
    }
    exit(v.exit_code());
}
