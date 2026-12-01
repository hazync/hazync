//! `zapp-assume`: the assumevalid and assumeutxo zyncAPPs' CLI (docs/libzync/ASSUME_ZAPPS.md), a zAPP module of its own
//! (docs/libzync/ZYNCAPPS.md §9) on the core verifier's library. Until 15.11.2026 these were the core CLI's
//! `swiftsync-verify assumevalid` / `assumeutxo` (and its `--assumevalid` / `--snapshot` flags); the checks are unchanged,
//! the verdicts are the core's since 28.11.2026.
//!
//!   zapp-assume assumevalid [--block <hash>] [--headers <file>] [flags] <receipt>
//!   zapp-assume assumeutxo --headers <file> [--tracked <file>] [flags] <receipt> <snapshot>
//!
//! flags: [--network mainnet|signet] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--now <unix seconds>] and the chain-identity flags every zAPP CLI
//! takes (zapp-common): [--expect <height>:<hash>@<tip height>] [--mempool | --mempool-url <base>] [--bitcoin-cli "<command>"].
//! The core receipt is verified by the core verifier (`swiftsync_verify::verify`, a receipt or an .sspf bundle) from
//! genesis: no anchor, a node's shortcut must rest on a chain from genesis. The verdict (engine/VERIFIER.md "Verdicts"),
//! on a chain past Core's minimum chainwork and the checkpoint, says what your tip source said: CURRENT (exit 0, the tip
//! is its current tip), BEHIND (3, in its chain n blocks below its tip: the checks are about the chain to the proof's
//! tip), TIP UNCHECKED (4, no source), NOT ON YOUR CHAIN (5); DEMO (2) below the minimum work; FAIL (1) on any failed check.
//! Without `--image` the core image is the network's published one, its key built in (since the Stage 4 freeze,
//! 01.12.2026). `--image` naming another image needs its key (`--vk`, `--vk-sha256`: your own build's) and caps the
//! verdict at DEMO unless `--own-image` says you built it yourself (decided 29.11.2026; FAIL and NOT ON YOUR CHAIN stay).

use std::process::exit;
use swiftsync_verify::{ChainState, Verdict};
use zapp_common::{expect_for_core, Identity, IDENTITY_USAGE};
use zapp_corecheck::{image_for_own, verify_core};

fn usage() -> ! {
    println!("SWIFTSYNC_VERIFY_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: zapp-assume assumevalid [--block <hash>] [--headers <file>] [--network <name>] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--now <s>] {IDENTITY_USAGE} <proof.hze>");
    eprintln!("       zapp-assume assumeutxo --headers <file> [--tracked <file>] [--network <name>] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--now <s>] {IDENTITY_USAGE} <proof.hze> <snapshot>");
    eprintln!("       (no --image: the network's published core image, its key built in)");
    exit(1);
}

fn fail(msg: &str) -> ! {
    println!("SWIFTSYNC_VERIFY_FAIL: {msg}");
    exit(1);
}

/// A path as printed: escaped, so a file name cannot carry a newline or look like a verdict line of its own.
fn esc(p: &str) -> String {
    format!("{p:?}")
}

fn main() {
    // Any panic is a FAIL with exit 1: the documented outcomes are 0 to 5 (Verdict::exit_code) only.
    std::panic::set_hook(Box::new(|i| {
        use std::io::Write as _;
        let _ = writeln!(std::io::stdout(), "SWIFTSYNC_VERIFY_FAIL: {}", format!("{i}").escape_debug());
        exit(1);
    }));
    let a: Vec<String> = std::env::args().skip(1).collect();
    let sub = a.first().cloned().unwrap_or_default();
    if sub != "assumevalid" && sub != "assumeutxo" { usage(); }
    let (mut network, mut image_hex, mut now, mut id) = ("mainnet".to_string(), String::new(), None, Identity::default());
    let (mut block, mut headers, mut tracked, mut pos) = (None, None, None, Vec::new());
    let mut vk: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let mut own_image = false;
    let mut it = a.into_iter().skip(1);
    while let Some(x) = it.next() {
        match x.as_str() {
            "--network" => network = it.next().unwrap_or_else(|| usage()),
            "--image" => image_hex = it.next().unwrap_or_else(|| usage()),
            "--vk" => vk = Some(it.next().unwrap_or_else(|| usage())),
            "--vk-sha256" => vk_pin = Some(it.next().unwrap_or_else(|| usage())),
            "--own-image" => own_image = true,
            "--now" => now = Some(it.next().unwrap_or_else(|| usage()).parse::<u64>().unwrap_or_else(|_| fail("--now: not a number"))),
            "--block" => block = Some(it.next().unwrap_or_else(|| usage())),
            "--headers" => headers = Some(it.next().unwrap_or_else(|| usage())),
            "--tracked" => tracked = Some(it.next().unwrap_or_else(|| usage())),
            "-h" | "--help" => usage(),
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("{sub}: unknown flag {}", esc(f))),
            f => pos.push(f.to_string()),
        }
    }
    let (receipt, av, snap) = if sub == "assumevalid" {
        let [r] = pos.as_slice() else { fail("usage: zapp-assume assumevalid [--block <hash>] [--headers <file>] [flags] <receipt>") };
        (r.clone(), Some(block.unwrap_or_else(|| "tip".into())), None)
    } else {
        if block.is_some() { fail("assumeutxo: --block is for assumevalid") }
        let [r, s] = pos.as_slice() else { fail("usage: zapp-assume assumeutxo --headers <file> [--tracked <file>] [flags] <receipt> <snapshot>") };
        (r.clone(), None, Some(s.clone()))
    };
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let now = match now { Some(t) if t <= clock => t, Some(_) => fail("--now must not be later than this clock"), None => clock };
    // the core image: the network's published one (its key built in, since the Stage 4 freeze, 01.12.2026) unless
    // --image names another; a key given is pinned by the CALLER (review R1-6 #1): never pinned to itself
    let image = image_for_own(&network, &image_hex, false, false, own_image).unwrap_or_else(|e| fail(&e));
    let image = match &vk {
        Some(vk) => {
            let vkb = swiftsync_verify::read_pinned_key(vk, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&esc(&e)));
            let pin = swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default();
            let i = zapp_corecheck::with_key(image, &vkb, &pin).unwrap_or_else(|e| fail(&e));
            println!("  image id {}; its key {} matches the pin you gave", i.method_id_hex, esc(vk));
            i
        }
        None if image.engine_key.is_some() => {
            println!("  image id {}: the published core image, its key built in", image.method_id_hex);
            image
        }
        None => fail("--image names an image that is not a published one: give --vk <its key file> and --vk-sha256 <its pin> (your own build's)"),
    };
    let rb = std::fs::read(&receipt).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(&receipt))));
    // chain identity and freshness (zapp-common): the lookup sources are asked about the height the receipt has SHOWN
    // (a receipt that does not verify asks no source, review 11-16); their claim, or a given --expect, is judged with the
    // core proof (zapp_corecheck::verify_core)
    let (claim, sources) = if id.needs_lookup() {
        let pre = verify_core(&rb, image, None, now, None).report;
        match pre.state.filter(|_| pre.verdict != Verdict::Fail) {
            Some(cs) => expect_for_core(&id, image.network, &cs),
            None => (None, Vec::new()),
        }
    } else {
        (id.expect.clone(), Vec::new())
    };
    let core = verify_core(&rb, image, None, now, claim.as_deref());
    let tip = core.tip;
    let mut rep = core.report;
    let mut failed = zapp_corecheck::zapp_failed(&rep, tip) || sources.iter().any(|c| !c.0);
    rep.checks.splice(0..0, sources);
    let mut lines = Vec::new();
    if let Some(cs) = rep.state.clone() {
        if rep.verdict == Verdict::Fail {
            rep.checks.push((false, "assumevalid / assumeutxo: NOT checked: the core check failed (the receipt, or its tip against your source)".into()));
            failed = true;
        } else {
            println!("  the receipt verified against image {} ({})", core.image.method_id_hex, core.image.network);
            let n = rep.checks.len();
            assume_checks(&cs, &mut rep.checks, &mut lines, av.as_deref(), snap.as_deref(), headers.as_deref(), tracked.as_deref());
            failed |= rep.checks[n..].iter().any(|c| !c.0);
        }
    } else {
        failed = true;
    }
    for (ok, what) in &rep.checks { println!("  [{}] {what}", if *ok { " ok " } else { "FAIL" }); }
    for l in &lines { println!("  {l}"); }
    let h = rep.state.as_ref().map(|c| c.height).unwrap_or(0);
    let what = assume_what(&lines);
    // the verdict (engine/VERIFIER.md "Verdicts"): the assume checks are about the proof's chain to its tip, block h
    // (a DEMO of the statement's own, not the caller-image cap, which is applied last: NOT ON YOUR CHAIN stays)
    let v0 = Verdict::judge(failed, rep.statement_demo(), &tip);
    let vc = v0.cap_caller_image(rep.caller_image);
    // PROVEN FROM GENESIS TO h (01.12.2026): the core report's own, kept when the tip leaves a DEMO
    let v = vc.or_genesis(rep.genesis_height());
    match v {
        Verdict::Fail => println!("SWIFTSYNC_VERIFY_FAIL: {} check(s) failed", rep.checks.iter().filter(|(ok, _)| !ok).count().max(1)),
        Verdict::Current => println!("SWIFTSYNC_VERIFY_CURRENT: the chain above and its coin log are proven at height {h}{what}; block {h} is your source's current tip"),
        Verdict::Behind(n) => println!("SWIFTSYNC_VERIFY_BEHIND: {n} block(s): the chain above and its coin log are proven at height {h}{what}; your source's chain is {n} block(s) further on: the checks are about the chain to block {h}, nothing after it"),
        Verdict::TipUnchecked => println!("SWIFTSYNC_VERIFY_TIP_UNCHECKED: the chain above and its coin log are proven at height {h}{what}; whether block {h} is on your chain is NOT checked: compare the tip with a source you trust (--bitcoin-cli, --mempool, or --expect <height>:<hash>@<your tip height>)"),
        Verdict::NotOnYourChain => println!("SWIFTSYNC_VERIFY_NOT_ON_YOUR_CHAIN: valid blocks to height {h}{what}, but block {h} is NOT in your source's chain: do not take its -assumevalid block or snapshot"),
        Verdict::FromGenesis(g) => println!("SWIFTSYNC_VERIFY_FROM_GENESIS: the chain and its coin log{what}: a valid chain from genesis to block {g}; the proof has not yet reached Core's minimum chainwork and the checkpoint (block {}) for {}, so it is not yet compared with your chain", image.checkpoint_height, image.network),
        Verdict::Demo if vc != v0 => println!("SWIFTSYNC_VERIFY_DEMO: the chain and its coin log are proven at height {h}{what}, {}", swiftsync_verify::capped_reason()),
        Verdict::Demo if rep.low_work => println!("SWIFTSYNC_VERIFY_DEMO: the chain and its coin log{what}: a valid chain from genesis, but below Core's minimum chainwork or the pinned checkpoint for {}: not shown to be the network's chain", image.network),
        Verdict::Demo => println!("SWIFTSYNC_VERIFY_DEMO: the chain and its coin log{what}: not shown to be the network's chain"),
    }
    exit(v.exit_code())
}

/// " ; <summary>" of the assume checks that passed, for the verdict line.
fn assume_what(lines: &[String]) -> String {
    let mut s = String::new();
    if lines.iter().any(|l| l.starts_with("assumevalid:")) { s += "; -assumevalid block proven"; }
    if lines.iter().any(|l| l.starts_with("assumeutxo:")) { s += "; the snapshot is the proven UTXO set"; }
    s
}

/// The assumevalid / assumeutxo checks against a VERIFIED state (`assume::run_assume`, as the C ABI and WASM).
fn assume_checks(cs: &ChainState, checks: &mut Vec<(bool, String)>, lines: &mut Vec<String>, av: Option<&str>, snap: Option<&str>,
                 headers: Option<&str>, tracked: Option<&str>) {
    use zapp_assume as assume;
    let read = |p: &str| std::fs::read(p).map_err(|e| format!("{}: {e}", esc(p)));
    let headers = match headers.map(read) {
        None => None,
        Some(Ok(b)) => Some(b),
        Some(Err(e)) => { checks.push((false, format!("--headers {e}"))); return }
    };
    let tracked = match tracked.map(|p| std::fs::read_to_string(p).map_err(|e| format!("{}: {e}", esc(p)))) {
        None => None,
        Some(Ok(t)) => Some(t),
        Some(Err(e)) => { checks.push((false, format!("--tracked {e}"))); return }
    };
    let assumevalid = match av {
        None => None,
        Some("tip") => Some(None),
        Some(x) => match assume::parse_display_hash(x) {
            Some(h) => Some(Some(h)),
            None => { checks.push((false, format!("assumevalid: --block {x:?}: not 64 hex digits"))); return }
        },
    };
    let snapshot = match snap.map(|p| std::fs::File::open(p).map_err(|e| format!("{}: {e}", esc(p)))) {
        None => None,
        Some(Ok(f)) => Some(std::io::BufReader::with_capacity(1 << 20, f)),
        Some(Err(e)) => { checks.push((false, format!("assumeutxo: {e}"))); return }
    };
    let t0 = std::time::Instant::now();
    let o = assume::run_assume(cs, assume::AssumeRequest { assumevalid, headers: headers.as_deref(), snapshot, tracked: tracked.as_deref() });
    let secs = t0.elapsed().as_secs_f64();
    for (ok, what) in o.checks {
        checks.push((ok, if what.starts_with("assumeutxo: snapshot of") { format!("{what} [{}; {secs:.2} s]", esc(snap.unwrap_or(""))) } else { what }));
    }
    if let Some(r) = o.valid {
        lines.push(format!("assumevalid: -assumevalid={} (height {}; scripts proven valid for blocks 0..{})", assume::display(&r.block), r.height, r.proven_to));
    }
    if let Some(r) = o.utxo {
        lines.push(format!("assumeutxo: {} is the proven UTXO set at height {}; Core's hash_serialized_3 of it: {}", esc(snap.unwrap_or("")), cs.height, r.hash_serialized_3));
        let (x, y) = assume::live_hash_hex(&r.live_hash);
        lines.push(if r.live_set == 0 { "live_hash identity".into() } else { format!("live_hash x {x} y {y}") });
    }
}
