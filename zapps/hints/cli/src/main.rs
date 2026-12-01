//! `zapp-hints`: the SwiftSync hints zyncAPP's CLI (docs/libzync/HINTS_ZAPP.md), a zAPP module of its own
//! (docs/libzync/ZYNCAPPS.md §9) on the core verifier's library. Until 15.11.2026 it was `swiftsync-verify hints`;
//! the flags are unchanged. The verdicts are the shared set since 28.11.2026 (engine/VERIFIER.md "Verdicts").

use std::process::exit;
use swiftsync_verify::Verdict;
use zapp_common::{Identity, IDENTITY_USAGE};

fn usage() -> ! {
    println!("SWIFTSYNC_VERIFY_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: zapp-hints [--image <hex> --vk <key file> --vk-sha256 <hex>] [--core-image <hex>] [--own-image] [--network mainnet|signet] [--format bip|crate] {IDENTITY_USAGE} [--expect-tip <T>:<hash>[@<tip height>]] [--undo <file>] [--now <unix seconds>] <proof.hze> <hints file>");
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
    run(std::env::args().skip(1).collect());
}

/// `zapp-hints [--image <hex> --vk <key file> --vk-sha256 <hex>] [--core-image <hex>] [--own-image] [--expect <H>:<hash>] [--expect-tip <T>:<hash>[@<tip height>]]
/// [--undo <file>] [--now <unix seconds>] <proof.hze> <hints file>`: the SwiftSync hints zyncAPP (docs/libzync/HINTS_ZAPP.md).
/// `--expect` is block H from YOUR node's header chain; `--expect-tip` your tip source for the core tip T
/// (swiftsync_verify::TipClaim's grammar: `T:hash@<tip height>` your block T and your tip's height, `@<tip height>` a
/// chain ending below T, a bare `T:hash` your block T with no tip height: at most TIP UNCHECKED); with T = H and no
/// `--expect-tip`, `--expect` is the tip claim too (`--expect H:hash@<tip height>` for CURRENT or BEHIND; a bare
/// `--expect H:hash` places block H, and the tip is TIP UNCHECKED: 29.11.2026).
/// `--mempool` / `--bitcoin-cli` (zapp-common, every zAPP CLI's chain-identity flags) are asked for block H and for the
/// core tip (its block there and the source's tip height). The verdict and exit code (engine/VERIFIER.md "Verdicts"):
/// 0 CURRENT (the core tip is your current tip and block H your block H), 3 BEHIND n (the core proof is n blocks behind
/// your tip: the file for block H stands while block H stays in your chain), 4 TIP UNCHECKED (block H or the core tip
/// not placed in your chain, or no tip height stated), 5 NOT ON YOUR CHAIN (block H or the core tip not in your chain), 2 DEMO (below minimum
/// work or the checkpoint, or the format not compared), 1 FAIL. The proof is an ENGINE (OpenVM) proof file; `--vk` is the key file
/// of the hints image that proved it, from your own build of that image: its SHA-256 is the pin (engine/VERIFIER.md).
/// Without `--image` the proof is checked against the PUBLISHED hints image, its key built in, and without
/// `--core-image` against the network's published core image (reproduce/engine-release.tsv, since the Stage 4 freeze,
/// 01.12.2026); `--image` names another image you rebuilt, with its `--vk` and `--vk-sha256`. `--network` (default
/// mainnet) is YOUR node's network, compared with the proof's; `--format` (bip or crate) the hints format your node reads,
/// compared with the file's: without it the verdict is at most DEMO (review R3-4 L1, L2). `--own-image`: you built the
/// images you name yourself; without it an image you name that is not a published one caps the verdict at DEMO (decided
/// 29.11.2026; FAIL and NOT ON YOUR CHAIN stay). A published image is never capped.
fn run(a: Vec<String>) -> ! {
    let (mut image, mut core, mut id, mut expect_tip, mut undo, mut now, mut files) =
        (String::new(), None, Identity::default(), None, None, None, Vec::new());
    let mut vk_path: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let mut network = "mainnet".to_string();
    let mut format: Option<u32> = None;
    // you built the images you name (--image, --core-image) yourself: else one that is not published caps at DEMO
    let mut own_image = false;
    let mut it = a.into_iter();
    // each flag once, as zapp-common's identity flags and zapp-statement's: a repeat would silently keep whichever came
    // last, so a wrapper that appends its caller's arguments could have its image, pin or tip source overridden (Fable f2 #14)
    let mut seen: Vec<String> = Vec::new();
    while let Some(x) = it.next() {
        if matches!(x.as_str(), "--image" | "--vk" | "--vk-sha256" | "--core-image" | "--network" | "--format" | "--expect-tip" | "--undo" | "--now") {
            if seen.contains(&x) { fail(&format!("{x}: give it once")) }
            seen.push(x.clone());
        }
        match x.as_str() {
            "--image" => image = it.next().unwrap_or_else(|| usage()),
            "--vk" => vk_path = Some(it.next().unwrap_or_else(|| usage())),
            "--vk-sha256" => vk_pin = Some(it.next().unwrap_or_else(|| usage())),
            "--core-image" => core = Some(it.next().unwrap_or_else(|| usage())),
            "--network" => network = it.next().unwrap_or_else(|| usage()),
            "--format" => format = Some(zapp_hints::parse_format(&it.next().unwrap_or_else(|| usage()))
                .unwrap_or_else(|| fail("--format: bip or crate"))),
            "--expect-tip" => expect_tip = Some(it.next().unwrap_or_else(|| usage())),
            "--undo" => undo = Some(it.next().unwrap_or_else(|| usage())),
            "--own-image" => own_image = true,
            "--now" => now = Some(it.next().unwrap_or_else(|| usage()).parse::<u64>().unwrap_or_else(|_| fail("--now: not a number"))),
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("unknown flag {}", esc(f))),
            f => files.push(f.to_string()),
        }
    }
    if files.len() != 2 { usage(); }
    if network != "mainnet" && network != "signet" { fail("--network: mainnet or signet") }
    let ask = zapp_hints::HintsAsk { network: &network, format, own_image };
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let now = match now { Some(t) if t <= clock => t, Some(_) => fail("--now must not be later than this clock"), None => clock };
    let rd = |f: &str| std::fs::read(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))));
    let (r, f) = (rd(&files[0]), rd(&files[1]));
    let u = undo.as_deref().map(rd);
    // the hints image: the published one (its key built in) unless --image names another; the core image: the
    // network's published one unless --core-image names another (since the Stage 4 freeze, 01.12.2026)
    if image.is_empty() {
        if vk_path.is_some() || vk_pin.is_some() { fail("--vk needs --image: the id of the image you rebuilt, whose key it is") }
        image = zapp_hints::published().id_hex.to_string();
    }
    let core = core.unwrap_or_default();
    // the key file, pinned by the CALLER (--vk-sha256; review R1-6 #1): never pinned to itself. For the published image
    // with no --vk: its built-in key
    let vk;
    let key = match vk_path.as_deref() {
        Some(p) => {
            vk = swiftsync_verify::read_pinned_key(p, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&esc(&e)));
            swiftsync_verify::EngineKey { bytes: &vk, pin: swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default() }
        }
        None if zapp_hints::is_published_hints(&image) => zapp_hints::published_key().unwrap_or_else(|| fail("the built-in hints key is not the published one")),
        None => fail("--image needs --vk and --vk-sha256: the verifying key from that image's build (it is not the published hints image)"),
    };
    // chain identity (zapp-common): --mempool / --bitcoin-cli are asked for block H (placement) and for the core tip T
    // (freshness: their block T and tip height), which the receipt names; --expect must agree with their block H,
    // --expect-tip with their block T, and the node's chainwork at T is compared with the proven one
    let (mut expect, mut extra) = (id.expect.clone(), Vec::new());
    if id.needs_lookup() {
        let pre = zapp_hints::verify_hints(&r, &f, u.as_deref(), &image, &key, &core, &ask, now, None, None);
        if let Some(z) = pre.statement.as_ref().filter(|_| pre.verdict != Verdict::Fail) {
            // the CALLER's network (review R3-4 L1): a proof for another one has already failed above
            let net = network.as_str();
            let (x, c) = zapp_common::expect_at(&id, net, z.height, None);
            expect = x;
            extra.extend(c);
            let (x, c) = zapp_common::tip_claim(&Identity { expect: expect_tip.clone(), ..id.clone() }, net, z.core_height, &z.tip_hash, Some(&z.cum_work));
            expect_tip = x;
            extra.extend(c);
        }
    }
    let mut rep = zapp_hints::verify_hints(&r, &f, u.as_deref(), &image, &key, &core, &ask, now, expect.as_deref(), expect_tip.as_deref());
    if extra.iter().any(|c| !c.0) { rep.verdict = Verdict::Fail; }
    rep.checks.splice(0..0, extra);
    for (ok, what) in &rep.checks { println!("  [{}] {what}", if *ok { " ok " } else { "FAIL" }); }
    match (&rep.verdict, &rep.statement) {
        (Verdict::Fail, _) | (_, None) => { println!("SWIFTSYNC_VERIFY_FAIL: {} check(s) failed", rep.checks.iter().filter(|c| !c.0).count()); exit(1) }
        (v, Some(z)) => {
            let h: String = z.block_hash.iter().rev().map(|b| format!("{b:02x}")).collect();
            let what = format!("{} is the {network} hints file (format {}, {}) for block {} {h}: {} outputs indexed, {} unspent ({} sat){}",
                               esc(&files[1]), zapp_hints::format_name(z.format), z.format, z.height, z.n_counted, z.n_unspent, z.unspent_value,
                               if u.is_some() { "" } else { "; undo hashes not checked (no --undo)" });
            // an image the caller named that is not published caps at DEMO without --own-image (review R3-4 M1,
            // 29.11.2026): CURRENT / BEHIND / TIP UNCHECKED under one come only with it, and the line says so
            let tok = v.token();
            let images = if rep.checks.iter().any(|(ok, l)| *ok && l.contains("is an image you built yourself (--own-image)")) { " (under images you built yourself: --own-image)" } else { "" };
            match v {
                Verdict::Current => println!("SWIFTSYNC_VERIFY_{tok}: {what}{images}; the core tip is your current tip"),
                Verdict::Behind(n) => println!("SWIFTSYNC_VERIFY_{tok}: {what}{images}; the core proof is {n} block(s) behind your tip: the file for block {} stands while block {} stays in your chain", z.height, z.height),
                Verdict::TipUnchecked => println!("SWIFTSYNC_VERIFY_{tok}: {what}{images} -- but block H or the core tip was not placed at your tip (--expect H:hash@<your tip height>, --expect-tip T:hash@<your tip height>, --mempool or --bitcoin-cli; a bare h:hash names a block, not your tip height)"),
                Verdict::NotOnYourChain => println!("SWIFTSYNC_VERIFY_{tok}: {what} -- but block H or the core tip is NOT in your chain (a fork, privately mined blocks, or a source still syncing): do not use this file"),
                Verdict::FromGenesis(g) => println!("SWIFTSYNC_VERIFY_{tok}: {what}{images} -- the core chain is PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain"),
                _ => {
                    let why = if rep.image_capped { swiftsync_verify::CAPPED_REASON }
                              else if format.is_none() { "the format was not compared with your node's (--format bip|crate)" }
                              else { "the core chain is below Core's minimum work or the checkpoint" };
                    println!("SWIFTSYNC_VERIFY_{tok}: {what} -- but {why}")
                }
            }
            exit(v.exit_code())
        }
    }
}
