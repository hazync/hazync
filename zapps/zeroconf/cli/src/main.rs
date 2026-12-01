//! `zapp-zeroconf`: the zero-confirmation zyncAPP's CLI (zapps/zeroconf), a zAPP module of its own on the core
//! verifier's library.
//!
//! ```text
//!   zapp-zeroconf <proof.hze> [--image <hex> --vk <key file> --vk-sha256 <hex>] [--core-image <hex>] [--own-image] --txid <txid>
//!                 [--wtxid <wtxid>] [--network mainnet|signet] [--anchor state.json] [--now <unix seconds>]
//!                 [--expect <height>:<hash>@<tip height>] [--mempool | --mempool-url <base>] [--bitcoin-cli "<cmd>"] [--json]
//! ```
//! Checks that the proof says YOUR transaction (`--txid`, as explorers print it; `--wtxid` also fixes the witness of
//! the bytes you hold) is CONSENSUS-valid for the block after the proven tip, with every coin it spends unspent there
//! and within one block's weight and sigop-cost limits. Not relay policy: a consensus-valid T can still fail to
//! propagate (non-standard, below the minimum fee). Give your tip source (`--expect` / `--bitcoin-cli` / `--mempool`):
//! CURRENT is about the tip it gives, and a proof against an older block (BEHIND) misses every spend since. The proof is an engine (OpenVM) proof file of the zeroconf image:
//! by default the published one, its key built in (reproduce/engine-release.tsv, since the Stage 4 freeze, 01.12.2026);
//! `--image` names another (an image you rebuilt), verified under the key file `--vk` from your own build of it (its
//! SHA-256, `--vk-sha256`, is the pin). The core chain it rests on must be the network's published core image, or
//! `--core-image`'s (an engine build you name). An image you name that is not a published one caps the verdict at
//! DEMO unless you built it yourself (`--own-image`, one statement for both images). `--anchor`: a trusted state the core chain was proved
//! from instead of genesis (then at most DEMO). `--expect`, `--mempool`, `--bitcoin-cli` name the tip from your own
//! header chain (zapps/common); without one the verdict is TIP UNCHECKED.
//! Verdicts and exit codes (engine/VERIFIER.md "Verdicts"): 0 `ZAPP_ZEROCONF_CURRENT` (the proven tip is your source's
//! current tip: T is valid for your next block), 3 `ZAPP_ZEROCONF_BEHIND` (the proven tip is in your chain, n blocks
//! below its tip: T was valid for the block after it, and a spend in the n blocks since is not covered, so T may
//! already conflict with a confirmed transaction: not an answer for your next block), 4 `ZAPP_ZEROCONF_TIP_UNCHECKED`
//! (no source placed the tip: none, or a bare --expect h:hash naming a block but not your tip height), 5 `ZAPP_ZEROCONF_NOT_ON_YOUR_CHAIN` (the proven tip is not in your chain), 2
//! `ZAPP_ZEROCONF_DEMO` (a given anchor, below the minimum work or the checkpoint), 1 `ZAPP_ZEROCONF_FAIL`.
//! ⚠ Valid now, not final: a conflicting transaction can still confirm first.
//! `--json`: stdout holds only one JSON object, the WASM module's fields and tokens (`verdict` "current", "behind",
//! "tip-unchecked", "demo"; `behind`, `image_capped`, `tip_checked`, `txid`, `wtxid`, `next_block`, `tip`, `fee`,
//! `weight`, `sigops`), the lines on stderr; nothing on stdout under FAIL or NOT ON YOUR CHAIN (Fable f2 #13).
use std::process::exit;
use swiftsync_verify::{ChainState, EngineKey, Verdict};
use zapp_common::{Identity, IDENTITY_USAGE};

fn usage() -> ! {
    println!("ZAPP_ZEROCONF_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: zapp-zeroconf <proof.hze> [--image <hex> --vk <key file> --vk-sha256 <hex>] [--core-image <hex>] [--own-image] --txid <txid> [--wtxid <wtxid>] [--network mainnet|signet] [--anchor state.json] [--now <unix seconds>] {IDENTITY_USAGE} [--json]");
    exit(1);
}

fn fail(msg: &str) -> ! {
    println!("ZAPP_ZEROCONF_FAIL: {msg}");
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
        let _ = writeln!(std::io::stdout(), "ZAPP_ZEROCONF_FAIL: {}", format!("{i}").escape_debug());
        exit(1);
    }));
    let a: Vec<String> = std::env::args().skip(1).collect();
    let (mut network, mut vk, mut image, mut core, mut txid, mut anchor, mut now, mut json, mut id, mut files) =
        ("mainnet".to_string(), None, None, None, None, None, None, false, Identity::default(), Vec::new());
    let mut vk_pin: Option<String> = None;
    let mut wtxid: Option<String> = None;
    // you built both images you name (--image, --core-image) yourself: else an image that is not a published one caps
    // the verdict at DEMO
    let mut own_image = false;
    let mut it = a.into_iter();
    // each flag once, as zapp-common's identity flags and zapp-statement's (a repeat kept whichever came last), and a
    // value is never a flag (`--txid --own-image` took "--own-image" as the txid and dropped the flag): Fable f2 #14
    let mut seen: Vec<String> = Vec::new();
    while let Some(x) = it.next() {
        if matches!(x.as_str(), "--network" | "--vk" | "--vk-sha256" | "--image" | "--core-image" | "--txid" | "--wtxid" | "--anchor" | "--now") {
            if seen.contains(&x) { fail(&format!("{x}: give it once")) }
            seen.push(x.clone());
        }
        let mut val = |f: &str| it.next().filter(|v| !v.starts_with("--")).unwrap_or_else(|| fail(&format!("{f} needs a value")));
        match x.as_str() {
            "--network" => network = val("--network"),
            "--vk" => vk = Some(val("--vk")),
            "--vk-sha256" => vk_pin = Some(val("--vk-sha256")),
            "--image" => image = Some(val("--image")),
            "--core-image" => core = Some(val("--core-image")),
            "--txid" => txid = Some(val("--txid")),
            "--wtxid" => wtxid = Some(val("--wtxid")),
            "--anchor" => anchor = Some(val("--anchor")),
            "--now" => now = Some(val("--now").parse::<u64>().unwrap_or_else(|_| fail("--now: not a number"))),
            "--json" => json = true,
            "--own-image" => own_image = true,
            "-h" | "--help" => usage(),
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("unknown flag {}", esc(f))),
            f => files.push(f.to_string()),
        }
    }
    let Some(txid) = txid else { usage() };
    if files.len() != 1 { usage(); }
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let now = match now { Some(t) if t <= clock => t, Some(_) => fail("--now must not be later than this clock"), None => clock };
    let rd = |f: &str| std::fs::read(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))));
    let file = rd(&files[0]);
    // the zeroconf image: the published one (its key built in) unless --image names another; a key file only with
    // its pin (--vk-sha256, the CALLER's: review R1-6 #1, never pinned to itself), and an id that is not the
    // published one needs its key
    let published = zapp_zeroconf::published();
    let image = image.map(|h| h.trim().to_lowercase()).unwrap_or_else(|| published.id_hex.to_string());
    let given;
    let key = match &vk {
        Some(v) => {
            given = swiftsync_verify::read_pinned_key(v, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&esc(&e)));
            let pin: [u8; 32] = swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default();
            EngineKey { bytes: &given, pin }
        }
        None if vk_pin.is_some() => fail("--vk-sha256 without --vk: give the key file it pins, or neither for the published image"),
        None if image == published.id_hex => zapp_zeroconf::published_key(),
        None => fail(&format!("--image {}: not the published zeroconf image, so give its key (--vk and --vk-sha256 from your build)", esc(&image))),
    };
    // the trusted core image: the network's published record, or the record re-pointed at --core-image (an engine
    // build: node format 2). --own-image marks it the caller's own build: the one statement covers the zeroconf image too
    let img = zapp_corecheck::image_for_own(&network, core.as_deref().unwrap_or(""), true, true, own_image).unwrap_or_else(|e| fail(&e));
    let anchor: Option<ChainState> = anchor.map(|p| serde_json::from_slice(&rd(&p)).unwrap_or_else(|e| fail(&format!("{}: not a ChainState: {e}", esc(&p)))));
    let run = |tip: Option<&str>| zapp_zeroconf::verify_zeroconf_asked(&file, &image, &key, img, anchor.as_ref(), now,
                                                                      zapp_zeroconf::Asked { txid: &txid, wtxid: wtxid.as_deref() }, tip);
    // chain identity (zapp-common): the sources are asked about the tip height the proof has SHOWN (it verified first)
    let (expect, extra) = if id.needs_lookup() {
        match run(None).statement {
            Some(z) => zapp_common::tip_claim(&id, img.network, z.tip_height, &z.tip_hash, Some(&z.cum_work)),
            None => (id.expect.clone(), Vec::new()),
        }
    } else {
        (id.expect.clone(), Vec::new())
    };
    // the claim is judged by the library (a malformed --expect is a FAIL line there, naming the grammar)
    let mut r = run(expect.as_deref());
    if extra.iter().any(|c| !c.0) { r.verdict = Verdict::Fail; r.statement = None; }
    r.checks.splice(0..0, extra);
    let say = |s: &str| if json { eprintln!("{s}") } else { println!("{s}") };
    for (ok, what) in &r.checks { say(&format!("  [{}] {what}", if *ok { " ok " } else { "FAIL" })); }
    let code = match (&r.verdict, &r.statement) {
        (Verdict::Fail, _) | (_, None) => { say(&format!("ZAPP_ZEROCONF_FAIL: {} check(s) failed", r.checks.iter().filter(|c| !c.0).count())); 1 }
        (v, Some(z)) => {
            let what = format!("tx {} is consensus-valid for block {} on tip {} and spends only coins unspent there (fee {} sat, weight {}, sigops {})",
                               z.txid_hex(), z.tip_height + 1, z.tip_hex(), z.fee, z.weight, z.sigops);
            let v = *v;
            // the WASM module's fields and tokens (Fable f2 #13): "verdict" as v.json() ("current", "demo", ...),
            // "image_capped", "tip_checked"; nothing on stdout under NOT ON YOUR CHAIN (the coins' state on another
            // chain is not one to act on), as zapp-utreexo --json
            if json && v == Verdict::NotOnYourChain {
                say("  (no --json output: the verdict is NOT ON YOUR CHAIN)");
            } else if json {
                println!("{}", serde_json::json!({"verdict": v.json(), "behind": v.behind(), "proven_to": v.proven_to(), "image_capped": r.image_capped,
                    "network": img.network, "txid": z.txid_hex(), "wtxid": z.wtxid_hex(), "next_block": z.tip_height + 1, "tip": z.tip_hex(),
                    "fee": z.fee, "weight": z.weight, "sigops": z.sigops,
                    "tip_checked": matches!(r.tip, swiftsync_verify::TipStatus::Current | swiftsync_verify::TipStatus::Behind(_))}));
            }
            let why = match v {
                Verdict::Current => String::new(),
                Verdict::Behind(n) => format!(" -- but your chain is {n} block(s) past that tip: T was valid for block {}, and the {n} block(s) since are NOT covered (one may already spend its coins, so T may conflict with a confirmed transaction): ask for a proof at your current tip", z.tip_height + 1),
                Verdict::TipUnchecked => format!(" -- but {}: whether it is your chain's current tip is not known ({})", swiftsync_verify::TIP_UNPLACED, swiftsync_verify::TIP_HOW),
                Verdict::NotOnYourChain => " -- but that tip is NOT in your chain (a fork, privately mined blocks, or your source is still syncing): the coins' state there says nothing about yours".to_string(),
                Verdict::FromGenesis(g) => format!(" -- but the core chain is PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain"),
                Verdict::Demo if r.image_capped => format!(" -- but {}", swiftsync_verify::CAPPED_REASON),
                _ => " -- but the core chain is not shown to be the network's (a given anchor, below minimum work or the checkpoint)".to_string(),
            };
            say(&format!("ZAPP_ZEROCONF_{}: {what}{why}", v.token()));
            say("  ⚠ consensus-valid now, not final and not relay policy: a conflicting transaction can still confirm first");
            v.exit_code()
        }
    };
    exit(code)
}
