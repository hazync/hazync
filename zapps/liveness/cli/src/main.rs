//! `zapp-liveness`: the coin-liveness zyncAPP's CLI (docs/libzync/LIVENESS_ZAPP.md), a zAPP module of its own
//! (docs/libzync/ZYNCAPPS.md §9) on the core verifier's library. Until 15.11.2026 the check was
//! `swiftsync-verify --liveness`, the producer `zync-path live` and the server route `zync-serve /live`.
//!
//! ```text
//!   zapp-liveness [--network mainnet|signet] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--coinlog | --product] [--anchor state.json]
//!                 [--now <unix seconds>] [--expect <height>:<hash>@<tip height>] [--mempool | --mempool-url <base>] [--bitcoin-cli "<cmd>"]
//!                 (--liveness <proof> <question>)... <receipt|bundle.sspf>
//!       check each liveness proof against the verified core proof and against YOUR question
//!       (`<txid>:<vout>@<h|tip>`, optionally `=unspent` / `=spent[:<h>[:<tx>:<vin>]]`, `,value=<sat>`, `,script=<hex>`, `,created=<h>`, `,coinbase=0|1`;
//!       without a claim the answer is stated). `--expect` (`<h>:<hash>@<tip height>` your block h and your tip's height; a bare `<h>:<hash>` names a block, not your tip: at most TIP UNCHECKED; engine/VERIFIER.md), `--mempool`
//!       and `--bitcoin-cli` (your node; its chainwork is compared too) are the chain-identity sources every zAPP CLI
//!       takes (zapp-common), as the core verifier's. The verdict (engine/VERIFIER.md "Verdicts"): exit 0 CURRENT, 3 BEHIND
//!       (an "unspent" is as of the proof's tip), 4 TIP UNCHECKED (no source, or a bare --expect), 5 NOT ON YOUR CHAIN, 2 DEMO, 1 FAIL.
//!       A `--liveness` line is `[ ok ]` only when it holds AND the verdict is CURRENT; one that holds under any other
//!       verdict is `[NOT CURRENT: holds at block H]` (engine/VERIFIER.md "Facts under a verdict").
//!       Without `--image` the core image is the network's published one, its key built in (since the Stage 4 freeze,
//!       01.12.2026); `--image` naming another needs its key (`--vk`, `--vk-sha256`: your own build's).
//!   zapp-liveness prove <history.bin> <tip> <at|tip> <txid>:<vout> (--blocks <dir> | --bitcoin-cli "<cmd>") [--height <h>]
//!       a liveness proof, hex: the outpoint unspent after <at>, or spent and by whom
//!   zapp-liveness serve <history.bin> <addr:port> (--blocks <dir> | --bitcoin-cli "<cmd>") [--disk <dir>]
//!       GET /tip, GET /live/<at|tip>/<txid>/<vout>: {"proof": hex, "answer": "unspent" | "spent:<h>:<tx>:<vin>"}
//!       (the answer is the server's word until the client checks the proof)
//!       --disk: keep the coin log after the history's last height on disk in <dir>, extended as history.bin grows,
//!       and answer at the tip from it; an older height still replays the history (read for that request only)
//! ```
//! ⚠ `prove`, and `serve` without --disk, replay the whole history in memory, as zync-path / zync-serve do.
//! Paths are in node format 2 (COINLOG.md §2), the engine chain's (profile bit 7); format 1 was the RISC Zero chain's.

use libzync::history::{decode_all, Rec};
use std::io::{BufRead, BufReader, Write};
use std::process::exit;
use swiftsync_verify::{hex, ChainState, Verdict};
use zapp_common::{Identity, IDENTITY_USAGE};
use zapp_liveness::{coin_source, LivenessAsk, LivenessFact};

/// The on-disk coin log `serve --disk` keeps (ROADMAP 7.7).
mod disk;

fn usage() -> ! {
    println!("HAZYNC_VERIFY_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: zapp-liveness [--network mainnet|signet] [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--coinlog | --product] [--anchor state.json] [--now <unix seconds>] {IDENTITY_USAGE} (--liveness <proof> <txid>:<vout>@<h|tip>[=unspent|=spent[:<h>[:<tx>:<vin>]]][,value=<sat>][,script=<hex>][,created=<h>][,coinbase=0|1])... <proof.hze|bundle.sspf>");
    eprintln!("       zapp-liveness prove <history.bin> <tip> <at|tip> <txid>:<vout> (--blocks <dir> | --bitcoin-cli \"<cmd>\") [--height <h>]");
    eprintln!("       zapp-liveness serve <history.bin> <addr:port> (--blocks <dir> | --bitcoin-cli \"<cmd>\") [--disk <dir>]");
    exit(1);
}

fn fail(msg: &str) -> ! {
    println!("HAZYNC_VERIFY_FAIL: {msg}");
    exit(1);
}

/// A path as printed: escaped, so a file name cannot carry a newline or look like a verdict line of its own.
fn esc(p: &str) -> String {
    format!("{p:?}")
}

fn die(m: &str) -> ! {
    eprintln!("zapp-liveness: {m}");
    exit(1);
}

fn history(p: &str) -> Vec<Rec> {
    decode_all(&std::fs::read(p).unwrap_or_else(|e| die(&format!("{p}: {e}")))).unwrap_or_else(|e| die(&format!("{p}: {e}")))
}

/// Positional arguments: everything that is not a block-source flag or its value.
fn positional(a: &[String]) -> Vec<String> {
    let (mut out, mut it) = (Vec::new(), a.iter());
    while let Some(x) = it.next() {
        if x == "--blocks" || x == "--bitcoin-cli" || x == "--height" || x == "--disk" { it.next(); } else { out.push(x.clone()); }
    }
    out
}

fn main() {
    // Any panic is a FAIL with exit 1: the documented outcomes are 0 to 5 (Verdict::exit_code) only.
    std::panic::set_hook(Box::new(|i| {
        use std::io::Write as _;
        let _ = writeln!(std::io::stdout(), "HAZYNC_VERIFY_FAIL: {}", format!("{i}").escape_debug());
        exit(1);
    }));
    let a: Vec<String> = std::env::args().skip(1).collect();
    match a.first().map(|x| x.as_str()) {
        Some("prove") => prove_main(&a[1..]),
        Some("serve") => serve_main(&a[1..]),
        _ => check_main(a),
    }
}

fn check_main(a: Vec<String>) -> ! {
    let (mut network, mut image_hex, mut anchor, mut now, mut id) = ("mainnet".to_string(), String::new(), None, None, Identity::default());
    let mut vk: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let (mut coinlog, mut product, mut liveness, mut files) = (false, false, Vec::<(String, String)>::new(), Vec::new());
    // you built the image --image names yourself: else an image that is not a published one caps the verdict at DEMO
    let mut own_image = false;
    let mut it = a.into_iter();
    // each flag once (--liveness excepted: one per question), as zapp-common's identity flags and zapp-statement's: a
    // repeat would silently keep whichever came last (Fable f2 #14)
    let mut seen: Vec<String> = Vec::new();
    while let Some(x) = it.next() {
        if matches!(x.as_str(), "--network" | "--image" | "--vk" | "--vk-sha256" | "--anchor" | "--now") {
            if seen.contains(&x) { fail(&format!("{x}: give it once")) }
            seen.push(x.clone());
        }
        match x.as_str() {
            "--network" => network = it.next().unwrap_or_else(|| usage()),
            "--image" => image_hex = it.next().unwrap_or_else(|| usage()),
            "--vk" => vk = Some(it.next().unwrap_or_else(|| usage())),
            "--vk-sha256" => vk_pin = Some(it.next().unwrap_or_else(|| usage())),
            "--anchor" => anchor = Some(it.next().unwrap_or_else(|| usage())),
            "--now" => now = Some(it.next().unwrap_or_else(|| usage()).parse::<u64>().unwrap_or_else(|_| fail("--now: not a number"))),
            "--coinlog" => coinlog = true,
            "--product" => { coinlog = true; product = true }
            "--own-image" => own_image = true,
            "--liveness" => {
                let f = it.next().unwrap_or_else(|| usage());
                liveness.push((f, it.next().unwrap_or_else(|| usage())));
            }
            "-h" | "--help" => usage(),
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("unknown flag {}", esc(f))),
            f => files.push(f.to_string()),
        }
    }
    if files.len() != 1 || liveness.is_empty() { usage(); }
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let now = match now { Some(t) if t <= clock => t, Some(_) => fail("--now must not be later than this clock"), None => clock };
    let rd = |f: &str| std::fs::read(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))));
    // the core image (engine/VERIFIER.md): the network's published one (its key built in, since the Stage 4 freeze,
    // 01.12.2026) unless --image names another; a key given is pinned by the CALLER (review R1-6 #1): never by itself
    let image = zapp_liveness::image_for_own(&network, &image_hex, coinlog, product, own_image).unwrap_or_else(|e| fail(&e));
    let image = match &vk {
        Some(vk) => {
            let i = swiftsync_verify::read_pinned_key(vk, vk_pin.as_deref(), "--vk").and_then(|b| {
                zapp_corecheck::with_key(image, &b, &swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default())
            }).unwrap_or_else(|e| fail(&e));
            println!("  image id {}; its key {} matches the pin you gave", i.method_id_hex, esc(vk));
            i
        }
        None if image.engine_key.is_some() => {
            println!("  image id {}: the published core image, its key built in", image.method_id_hex);
            image
        }
        None => fail("--image names an image that is not a published one: give --vk <its key file> and --vk-sha256 <its pin> (your own build's)"),
    };
    let anchor: Option<ChainState> = anchor.map(|p| serde_json::from_slice(&rd(&p)).unwrap_or_else(|e| fail(&format!("{}: not a ChainState: {e}", esc(&p)))));
    // The proof file's bytes (raw or hex) as the C ABI and WASM take them: lower-case hex.
    let facts: Vec<LivenessFact> = liveness.iter().map(|(p, q)| {
        let b = zapp_liveness::liveness_bytes(&rd(p)).unwrap_or_else(|e| fail(&format!("--liveness {}: {e}", esc(p))));
        LivenessFact { proof: hex(&b), ask: q.clone() }
    }).collect();
    let rb = rd(&files[0]);
    // chain identity (zapp-common): --mempool / --bitcoin-cli are asked for the block at the proof's height, which the
    // receipt gives, and their answer is checked as an --expect is
    // only about a height the receipt has SHOWN: a receipt that does not verify asks no source (review 11-16)
    let (expect, extra) = match id.needs_lookup() {
        true => {
            let pre = zapp_corecheck::verify_core(&rb, image, anchor.clone(), now, None).report;
            match pre.state.filter(|_| pre.verdict != Verdict::Fail) {
                Some(cs) => zapp_common::expect_for_core(&id, image.network, &cs),
                None => (id.expect.clone(), Vec::new()),
            }
        }
        false => (id.expect.clone(), Vec::new()),
    };
    let mut o = zapp_liveness::verify_liveness(&rb, image, anchor, now, &facts, expect.as_deref(), false);
    if o.report.verdict != Verdict::Fail {
        println!("  the receipt verified against image {} ({})", o.image.method_id_hex, o.image.network);
    }
    if extra.iter().any(|c| !c.0) { o.report.verdict = Verdict::Fail; }
    o.report.checks.splice(0..0, extra);
    for (ok, what) in &o.report.checks { println!("  [{}] {what}", if *ok { " ok " } else { "FAIL" }); }
    // a fact's line is [ ok ] only under CURRENT; one that holds under another verdict says where it held (29.11.2026);
    // a question about a block below the tip is [NOT CURRENT: holds at block <at>, <n> behind] under CURRENT too (Fable f2 #2)
    let tip_h = o.report.state.as_ref().map_or(0, |c| c.height);
    let held = |i: usize| {
        let m = swiftsync_verify::FactStanding::of_at(true, o.report.verdict, tip_h, o.facts_at.get(i).copied().unwrap_or(tip_h)).mark();
        if m == "ok" { " ok ".to_string() } else { m }
    };
    for (i, ((p, _), r)) in liveness.iter().zip(o.facts.iter().chain(std::iter::repeat(&Err(String::new())))).enumerate() {
        match r {
            Ok(w) => println!("  [{}] --liveness {}: {w}", held(i), esc(p)),
            Err(e) => println!("  [FAIL] --liveness {}: {e}", esc(p)),
        }
    }
    for r in o.facts.iter().skip(liveness.len()) {
        if let Err(e) = r { println!("  [FAIL] {e}"); }
    }
    let n = facts.len();
    let v = o.report.verdict;
    match v {
        Verdict::Current => println!("HAZYNC_VERIFY_CURRENT: {n} liveness proof(s) hold on the proven chain, its tip your source's current tip"),
        Verdict::Behind(b) => println!("HAZYNC_VERIFY_BEHIND: {b} block(s): {n} liveness proof(s) hold on the proven chain, its tip in your source's chain {b} block(s) below your source's tip: an \"unspent\" answer is as of the proof's tip, and a spend in the {b} block(s) since is NOT covered (a \"spent\" answer stays true)"),
        Verdict::TipUnchecked => println!("HAZYNC_VERIFY_TIP_UNCHECKED: {n} liveness proof(s) hold on the proven chain, but {}: whether it is your chain's current tip is not known ({})", swiftsync_verify::TIP_UNPLACED, swiftsync_verify::TIP_HOW),
        Verdict::NotOnYourChain => println!("HAZYNC_VERIFY_NOT_ON_YOUR_CHAIN: the liveness proof(s) hold on valid blocks whose tip is NOT in your source's chain: do not rely on them"),
        Verdict::FromGenesis(g) => println!("HAZYNC_VERIFY_FROM_GENESIS: {n} liveness proof(s) hold on a chain PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain"),
        Verdict::Demo if o.report.image_capped => println!("HAZYNC_VERIFY_DEMO: the liveness proof(s) hold on a valid chain, {}", swiftsync_verify::capped_reason()),
        Verdict::Demo => println!("HAZYNC_VERIFY_DEMO: the liveness proof(s) hold, but the chain is not shown to be the network's (below minimum work or the checkpoint, or from an anchor)"),
        Verdict::Fail => println!("HAZYNC_VERIFY_FAIL: {} check(s) failed", o.report.checks.iter().filter(|c| !c.0).count() + o.facts.iter().filter(|r| r.is_err()).count()),
    }
    exit(v.exit_code())
}

fn prove_main(all: &[String]) -> ! {
    let a = positional(all);
    if a.len() != 4 { usage(); }
    let num = |i: usize| -> u32 { a[i].parse().unwrap_or_else(|_| die(&format!("{}: not a number", a[i]))) };
    let tip = num(1);
    let at = if a[2] == "tip" { tip } else { num(2) };
    let src = coin_source::Source::from_args(all).unwrap_or_else(|| die("prove needs --blocks <dir> or --bitcoin-cli \"<cmd>\""));
    let ask = LivenessAsk::parse(&format!("{}@{at}", a[3])).unwrap_or_else(|e| die(&e));
    let height = all.iter().position(|x| x == "--height").and_then(|i| all.get(i + 1)).map(|h| h.parse().unwrap_or_else(|_| die("--height?")));
    let recs = history(&a[0]);
    match zapp_liveness::prove(&recs, tip, at, &src, &ask.txid, ask.vout, height) {
        Ok(p) => { println!("{}", hex(&p)); exit(0) }
        Err(e) => die(&e),
    }
}

/// GET /live/<at|tip>/<txid>/<vout>: the outpoint's liveness proof after `at`.
fn live(recs: &[Rec], tip: u32, src: &coin_source::Source, at: &str, txid: &str, vout: &str) -> Result<String, (u16, String)> {
    let at = if at == "tip" { tip } else { at.parse().map_err(|_| (400, "at: a height or tip".to_string()))? };
    if at > tip {
        return Err((404, format!("height {at} is above this server's tip {tip}")));
    }
    let ask = LivenessAsk::parse(&format!("{txid}:{vout}@{at}")).map_err(|e| (400, e))?;
    let p = zapp_liveness::prove(recs, tip, at, src, &ask.txid, ask.vout, None).map_err(|e| (404, e))?;
    let st = libzync::liveness::decode(&p).map_err(|e| (500, e.text().to_string()))?.state;
    Ok(serde_json::json!({ "proof": hex(&p), "answer": zapp_liveness::liveness_token(&st), "at": at, "tip": tip }).to_string())
}

/// GET /live/... from the disk store: at its tip from the store, below it by replaying the history for this request.
fn live_disk(d: &disk::DiskLog, hist: &str, src: &coin_source::Source, at: &str, txid: &str, vout: &str) -> Result<String, (u16, String)> {
    let tip = d.tip().ok_or((503, "the liveness store is empty".to_string()))?;
    let at_h = if at == "tip" { tip } else { at.parse().map_err(|_| (400, "at: a height or tip".to_string()))? };
    if at_h < tip {
        let recs = decode_all(&std::fs::read(hist).map_err(|e| (500, format!("{hist}: {e}")))?).map_err(|e| (500, e.to_string()))?;
        return live(&recs, tip, src, at, txid, vout);
    }
    if at_h > tip {
        return Err((404, format!("height {at_h} is above this server's tip {tip}")));
    }
    let ask = LivenessAsk::parse(&format!("{txid}:{vout}@{at_h}")).map_err(|e| (400, e))?;
    let mut coins = coin_source::candidates(src, &ask.txid, ask.vout, None).map_err(|e| (404, e))?;
    coins.sort_by(|a, b| b.height.cmp(&a.height));
    let mut last = "no candidate coin".to_string();
    for c in &coins {
        match d.prove_at_tip(c) {
            Ok(p) => {
                let b = libzync::liveness::encode(&p);
                return Ok(serde_json::json!({ "proof": hex(&b), "answer": zapp_liveness::liveness_token(&p.state), "at": at_h, "tip": tip }).to_string());
            }
            // a store fault outranks "not this candidate": say the store refused its own proof
            Err(e) => if !last.contains("own check") { last = e },
        }
    }
    Err((404, last))
}

fn answer_disk(d: &disk::DiskLog, hist: &str, src: &coin_source::Source, path: &str) -> (u16, String) {
    let p: Vec<&str> = path.trim_matches('/').split('/').collect();
    let err = |c: u16, m: String| (c, serde_json::json!({ "error": m }).to_string());
    match p.as_slice() {
        ["tip"] => match d.tip() {
            Some(t) => (200, serde_json::json!({ "tip": t }).to_string()),
            None => err(503, "the liveness store is empty".into()),
        },
        ["live", at, txid, vout] => live_disk(d, hist, src, at, txid, vout).map(|b| (200, b)).unwrap_or_else(|(c, e)| err(c, e)),
        // Bitcoin's supply after block h, for a core proof at `tip` (the page checks it against that proof)
        ["supply", tip, h] => match (tip.parse::<u32>(), h.parse::<u32>()) {
            (Ok(t), Ok(h)) if d.tip().is_some_and(|s| t <= s) && h <= t => match d.supply(h, t) {
                Ok(f) => (200, serde_json::to_string(&f).unwrap()),
                Err(e) => err(500, e),
            },
            (Ok(_), Ok(_)) => err(404, format!("the store reaches block {}; the proof and the block must be at or below it, the block at or below the proof", d.tip().unwrap_or(0))),
            _ => err(400, "supply: /supply/<proof tip>/<height>, both whole numbers".into()),
        },
        _ => err(404, "routes: /tip, /live/<at|tip>/<txid>/<vout>, /supply/<tip>/<height>".into()),
    }
}

fn answer(recs: &[Rec], tip: u32, src: Option<&coin_source::Source>, path: &str) -> (u16, String) {
    let p: Vec<&str> = path.trim_matches('/').split('/').collect();
    let err = |c: u16, m: String| (c, serde_json::json!({ "error": m }).to_string());
    match p.as_slice() {
        ["tip"] => (200, serde_json::json!({ "tip": tip }).to_string()),
        ["live", at, txid, vout] => match src {
            None => err(404, "no block source loaded (--blocks or --bitcoin-cli)".into()),
            Some(s) => live(recs, tip, s, at, txid, vout).map(|b| (200, b)).unwrap_or_else(|(c, e)| err(c, e)),
        },
        _ => err(404, "routes: /tip, /live/<at|tip>/<txid>/<vout>".into()),
    }
}

fn serve_main(all: &[String]) -> ! {
    let a = positional(all);
    if a.len() != 2 { usage(); }
    let src = coin_source::Source::from_args(all).unwrap_or_else(|| die("serve needs --blocks <dir> or --bitcoin-cli \"<cmd>\""));
    let disk_dir = all.iter().position(|x| x == "--disk").and_then(|i| all.get(i + 1)).cloned();
    libzync::coinlog::set_node_format(2);   // the store and every path in node format 2, the engine chain's
    let hist = std::path::PathBuf::from(&a[0]);
    let mut store = disk_dir.map(|d| {
        let mut s = disk::DiskLog::open(std::path::Path::new(&d)).unwrap_or_else(|e| die(&format!("{d}: {e}")));
        s.catch_up(&hist).unwrap_or_else(|e| die(&e));
        s
    });
    let (recs, tip) = if store.is_some() { (Vec::new(), 0) } else {
        let recs = history(&a[0]);
        let tip = recs.len().checked_sub(1).unwrap_or_else(|| die("empty history")) as u32;
        (recs, tip)
    };
    let l = std::net::TcpListener::bind(&a[1]).unwrap_or_else(|e| die(&format!("{}: {e}", a[1])));
    match &store {
        Some(s) => eprintln!("zapp-liveness serve: disk store at {}, listening on {}", s.tip().map(|t| t.to_string()).unwrap_or("-".into()), a[1]),
        None => eprintln!("zapp-liveness serve: tip {tip}, listening on {}", a[1]),
    }
    for s in l.incoming().flatten() {
        // One request line, at most 8 KiB, within 10 s: a slow or endless client cannot stall or exhaust the service.
        let _ = s.set_read_timeout(Some(std::time::Duration::from_secs(10)));
        let _ = s.set_write_timeout(Some(std::time::Duration::from_secs(10)));
        let mut rd = BufReader::new(std::io::Read::take(&s, 8192));
        let mut line = String::new();
        if rd.read_line(&mut line).is_err() {
            continue;
        }
        let path = line.split_whitespace().nth(1).unwrap_or("/").to_string();
        let (code, body) = if !line.starts_with("GET ") { (405, "{}".into()) } else if let Some(s) = store.as_mut() {
            // the history grows after each follower run: apply what is new before answering
            if let Err(e) = s.catch_up(&hist) { eprintln!("zapp-liveness: catch-up: {e}"); }
            answer_disk(s, &a[0], &src, &path)
        } else { answer(&recs, tip, Some(&src), &path) };
        let mut w = &s;
        let _ = write!(w, "HTTP/1.1 {code} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
    }
    exit(0)
}

#[cfg(test)]
mod live_tests {
    use super::*;

    fn tmpdir(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("zl-disk-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn engine200() -> (Vec<Rec>, coin_source::Source, String) {
        let dir = env!("CARGO_MANIFEST_DIR");
        let p = format!("{dir}/../../../swiftsync-verify/tests/data/engine200/history.bin");
        let recs = decode_all(&std::fs::read(&p).unwrap()).unwrap();
        (recs, coin_source::Source::Dir(format!("{dir}/../../../prover/testdata/libzync/mainnet").into()), p)
    }

    /// Every outpoint created in blocks 1..=200 (txid shown order, vout).
    fn outpoints() -> Vec<(String, u32)> {
        let dir = env!("CARGO_MANIFEST_DIR");
        let mut out = Vec::new();
        for h in 1..=200u32 {
            let v: serde_json::Value = serde_json::from_slice(&std::fs::read(format!("{dir}/../../../prover/testdata/libzync/mainnet/block_{h}.json")).unwrap()).unwrap();
            let mut raws = vec![swiftsync_verify::unhex(v["coinbase_hex"].as_str().unwrap()).unwrap()];
            for t in v["txs"].as_array().unwrap() { raws.push(swiftsync_verify::unhex(t["raw"].as_str().unwrap()).unwrap()); }
            for r in raws {
                let mut o = 0;
                let t = libzync::facts::parse_tx(&r, &mut o).unwrap();
                let mut id = libzync::facts::txid(&t);
                id.reverse();
                for vout in 0..t.outputs.len() as u32 { out.push((hex(&id), vout)); }
            }
        }
        out
    }

    fn write_hist(p: &std::path::Path, recs: &[Rec]) {
        let b: Vec<u8> = recs.iter().flat_map(|r| r.encode()).collect();
        std::fs::write(p, b).unwrap();
    }

    /// Supply facts from the disk store are the producer's (swiftsync_verify::supply_fact, which tests/engine.rs checks
    /// against the real engine proof of 0..200) at every height, built in one go or caught up in two steps and reopened;
    /// block 170's is the recorded fixture. The route refuses heights past the store or the proof, and non-numbers.
    #[test]
    fn disk_supply_facts() {
        libzync::coinlog::set_node_format(2);
        let (recs, src, hist) = engine200();
        let dir = env!("CARGO_MANIFEST_DIR");
        let fixture = std::fs::read_to_string(format!("{dir}/../../../swiftsync-verify/tests/data/engine200/supply_170.json")).unwrap();
        let d = tmpdir("supply");
        let mut s = disk::DiskLog::open(&d).unwrap();
        // first 150 records, then the rest, then a fresh open of the same directory
        let part = d.join("part.bin");
        write_hist(&part, &recs[..151]);
        s.catch_up(&part).unwrap();
        assert_eq!(s.tip(), Some(150));
        drop(s);
        let mut s = disk::DiskLog::open(&d).unwrap();
        s.catch_up(std::path::Path::new(&hist)).unwrap();
        drop(s);
        let s = disk::DiskLog::open(&d).unwrap();
        assert_eq!(s.tip(), Some(200));
        for tip in [170u32, 200] {
            for h in 0..=tip {
                let want = swiftsync_verify::supply_fact(&recs, h, tip).unwrap();
                let got = s.supply(h, tip).unwrap();
                assert_eq!(serde_json::to_value(&got).unwrap(), serde_json::to_value(&want).unwrap(), "height {h} at {tip}");
            }
        }
        let f170: serde_json::Value = serde_json::from_str(&fixture).unwrap();
        assert_eq!(serde_json::to_value(s.supply(170, 200).unwrap()).unwrap(), f170, "the recorded fact");
        let (c, b) = answer_disk(&s, &hist, &src, "/supply/200/170");
        assert_eq!(c, 200);
        assert_eq!(serde_json::from_str::<serde_json::Value>(&b).unwrap(), f170);
        assert_eq!(answer_disk(&s, &hist, &src, "/supply/201/170").0, 404, "a proof past the store");
        assert_eq!(answer_disk(&s, &hist, &src, "/supply/170/171").0, 404, "a block past the proof");
        assert_eq!(answer_disk(&s, &hist, &src, "/supply/tip/170").0, 400);
        assert_eq!(answer_disk(&s, &hist, &src, "/supply/200").0, 404);
        let _ = std::fs::remove_dir_all(&d);
    }

    /// The disk store answers at the tip exactly as the in-memory replay: the same proof bytes, the same answer, for
    /// every outpoint of blocks 1..=200 (spent and unspent), and the same refusals.
    #[test]
    fn disk_matches_memory_at_tip() {
        libzync::coinlog::set_node_format(2);
        let (recs, src, hist) = engine200();
        let d = tmpdir("match");
        let mut s = disk::DiskLog::open(&d).unwrap();
        s.catch_up(std::path::Path::new(&hist)).unwrap();
        assert_eq!(s.tip(), Some(200));
        let ops = outpoints();
        assert!(ops.len() > 200);
        let (mut spent, mut same) = (0, 0);
        for (t, v) in &ops {
            let path = format!("/live/tip/{t}/{v}");
            let m = answer(&recs, 200, Some(&src), &path);
            let k = answer_disk(&s, &hist, &src, &path);
            assert_eq!(m, k, "{path}");
            if m.1.contains("spent:") { spent += 1; }
            same += 1;
        }
        assert!(spent > 0, "the chain 1..200 spends some coins");
        // below the tip the history is replayed for the request, as before
        let t9 = "0437cd7f8525ceed2324359c2d0ba26006d92d856a9c20fa0241106ee5a597c9";
        assert_eq!(answer(&recs, 200, Some(&src), &format!("/live/169/{t9}/0")), answer_disk(&s, &hist, &src, &format!("/live/169/{t9}/0")));
        assert_eq!(answer_disk(&s, &hist, &src, &format!("/live/201/{t9}/0")).0, 404);
        assert_eq!(answer_disk(&s, &hist, &src, &format!("/live/tip/{}/0", "42".repeat(32))).0, 404);
        assert_eq!(answer_disk(&s, &hist, &src, "/tip").1, "{\"tip\":200}");
        eprintln!("{same} outpoints, {spent} spent: disk == memory");
        // the block records equal the replay's block leaves, states and undo hashes, height by height
        let r = libzync::history::replay(&recs, 200, 200).unwrap();
        let bl = s.blocks(200).unwrap();
        assert_eq!(bl.len(), 201);
        for (h, b) in bl.iter().enumerate() {
            assert_eq!(b.hash, recs[h].hash, "hash {h}");
            assert_eq!(b.leaf, r.block_leaves[h], "leaf {h}");
            assert_eq!(b.state, r.states[h], "state {h}");
            assert_eq!(b.undo, r.undos[h], "undo {h}");
        }
        assert!(s.blocks(201).is_err());
        let _ = std::fs::remove_dir_all(&d);
    }

    /// Built in steps as the history grows (and reopened between them), the store equals one built in one go; a store
    /// left mid-write (DIRTY) or whose tip block is not in the history is rebuilt; a tampered node is refused.
    #[test]
    fn disk_catch_up_crash_and_tamper() {
        libzync::coinlog::set_node_format(2);
        let (recs, src, hist) = engine200();
        let d = tmpdir("steps");
        let h = d.join("history.bin");
        let st = d.join("store");
        for cut in [0usize, 57, 120, 199, 200] {
            write_hist(&h, &recs[..=cut]);
            let mut s = disk::DiskLog::open(&st).unwrap();
            s.catch_up(&h).unwrap();
            assert_eq!(s.tip(), Some(cut as u32));
        }
        let mut s = disk::DiskLog::open(&st).unwrap();
        s.catch_up(&h).unwrap();
        // in one process too: grow the file under an open store
        let d2 = tmpdir("grow");
        let h2 = d2.join("history.bin");
        write_hist(&h2, &recs[..=90]);
        let mut g = disk::DiskLog::open(&d2.join("store")).unwrap();
        g.catch_up(&h2).unwrap();
        write_hist(&h2, &recs[..=200]);
        g.catch_up(&h2).unwrap();
        assert_eq!(g.tip(), Some(200));
        let ops = outpoints();
        for (t, v) in ops.iter().step_by(7) {
            let path = format!("/live/tip/{t}/{v}");
            let want = answer(&recs, 200, Some(&src), &path);
            assert_eq!(answer_disk(&s, &hist, &src, &path), want, "steps {path}");
            assert_eq!(answer_disk(&g, &hist, &src, &path), want, "grow {path}");
        }
        drop(s);
        // a crash mid-write: DIRTY left behind -> the store is rebuilt and comes back the same
        std::fs::write(st.join("DIRTY"), b"").unwrap();
        let mut s = disk::DiskLog::open(&st).unwrap();
        assert_eq!(s.tip(), None, "a DIRTY store starts again");
        s.catch_up(&h).unwrap();
        assert_eq!(s.tip(), Some(200));
        let (t, v) = &ops[ops.len() / 2];
        let path = format!("/live/tip/{t}/{v}");
        assert_eq!(answer_disk(&s, &hist, &src, &path), answer(&recs, 200, Some(&src), &path));
        // a history whose block at the store's tip differs: the store is rebuilt from it
        let mut other = recs[..=200].to_vec();
        other[200].hash[0] ^= 1;
        write_hist(&h, &other);
        let mut s2 = disk::DiskLog::open(&st).unwrap();
        s2.catch_up(&h).unwrap();
        assert_eq!(s2.tip(), Some(200));
        let state = std::fs::read_to_string(st.join("STATE")).unwrap();
        assert!(state.contains(&swiftsync_verify::hex(&other[200].hash)), "rebuilt from the new history: {state}");
        drop(s2);
        write_hist(&h, &recs[..=200]);
        let mut s3 = disk::DiskLog::open(&st).unwrap();
        s3.catch_up(&h).unwrap();
        // tamper: the level-1 node that is position 0's sibling at that level (its path reads it) changed on disk ->
        // the proof fails its own check against the roots and is not served
        let f = std::fs::OpenOptions::new().write(true).open(st.join("L1.bin")).unwrap();
        std::os::unix::fs::FileExt::write_all_at(&f, &[0x55u8; 32], 32).unwrap();
        let s4 = disk::DiskLog::open(&st).unwrap();
        let (code, body) = answer_disk(&s4, &hist, &src, &format!("/live/tip/{}/0", ops[0].0));
        assert_eq!(code, 404, "{body}");
        assert!(body.contains("failed its own check"), "{body}");
        let _ = std::fs::remove_dir_all(&d);
        let _ = std::fs::remove_dir_all(&d2);
    }

    /// /live against the engine chain's mainnet 1..200 history (node format 2, the default) and the repo's block files
    /// (moved from zync-serve, 15.11.2026)
    #[test]
    fn live_route() {
        let dir = env!("CARGO_MANIFEST_DIR");
        let recs = decode_all(&std::fs::read(format!("{dir}/../../../swiftsync-verify/tests/data/engine200/history.bin")).unwrap()).unwrap();
        let src = coin_source::Source::Dir(format!("{dir}/../../../prover/testdata/libzync/mainnet").into());
        let t9 = "0437cd7f8525ceed2324359c2d0ba26006d92d856a9c20fa0241106ee5a597c9";
        assert_eq!(answer(&recs, 200, Some(&src), "/tip").1, "{\"tip\":200}");
        let (c, b) = answer(&recs, 200, Some(&src), &format!("/live/tip/{t9}/0"));
        assert_eq!(c, 200, "{b}");
        let v: serde_json::Value = serde_json::from_str(&b).unwrap();
        assert_eq!(v["answer"], "spent:170:1:0");
        let want = std::fs::read_to_string(format!("{dir}/../vectors/engine/b9_0_at200.hex")).unwrap();
        assert_eq!(v["proof"].as_str().unwrap(), want.trim());
        let (_, b) = answer(&recs, 200, Some(&src), &format!("/live/169/{t9}/0"));
        assert_eq!(serde_json::from_str::<serde_json::Value>(&b).unwrap()["answer"], "unspent");
        assert_eq!(answer(&recs, 200, Some(&src), &format!("/live/201/{t9}/0")).0, 404);
        assert_eq!(answer(&recs, 200, Some(&src), &format!("/live/tip/{t9}/1")).0, 404, "no output 1");
        assert_eq!(answer(&recs, 200, Some(&src), &format!("/live/tip/{}/0", "42".repeat(32))).0, 404);
        assert_eq!(answer(&recs, 200, None, &format!("/live/tip/{t9}/0")).0, 404, "no block source");
        assert_eq!(answer(&recs, 200, Some(&src), &format!("/live/x/{t9}/0")).0, 400);
    }
}
