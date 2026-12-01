//! `zapp-headers`: the header-chain zyncAPP's CLI (ROADMAP K1, N3), a zAPP module of its own (docs/libzync/ZYNCAPPS.md
//! §9) on the core verifier's library. Until 15.11.2026 it was `swiftsync-verify headers`.
//!
//! Verdicts and exit codes (engine/VERIFIER.md "Verdicts", 28.11.2026): 0 `SWIFTSYNC_VERIFY_CURRENT` (enough work, and the
//! tip is your source's current tip), 3 `SWIFTSYNC_VERIFY_BEHIND` (the tip is in your source's chain, n blocks below its
//! tip: an inclusion shown holds, n blocks deeper), 4 `SWIFTSYNC_VERIFY_TIP_UNCHECKED` (no source given), 5
//! `SWIFTSYNC_VERIFY_NOT_ON_YOUR_CHAIN` (the tip is not in your source's chain: an inclusion shown is on THIS chain, not
//! yours), 2 `SWIFTSYNC_VERIFY_DEMO` (below Core's minimum chain work), 1 `SWIFTSYNC_VERIFY_FAIL`. The text after the
//! token of every line but DEMO and FAIL starts `header chain from genesis to <height> <hash> ` (a follower reads it).

use std::process::exit;
use swiftsync_verify::Verdict;
use zapp_common::{Identity, IDENTITY_USAGE};

fn usage() -> ! {
    println!("SWIFTSYNC_VERIFY_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: zapp-headers [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] {IDENTITY_USAGE} [--now <s>] [--include <height>:<hash> --path <file> [--tx <txid>:<tx.json>]] <receipt>...");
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

/// `zapp-headers [--image <hex> --vk <key file> --vk-sha256 <hex> [--own-image]] [--expect <height>:<hash>[@<tip height>]] [--now <unix seconds>]
/// [--include <height>:<hash> --path <file> [--tx <txid>:<tx.json>]] <proof.hze>...`: a
/// proof of the mainnet header chain from genesis (the header-chain zyncAPP), as one engine proof file or a chain of
/// runs, the first from genesis and each next one starting where the one before ended. With no `--image` the proof is
/// checked against the PUBLISHED headers image, its key built in (reproduce/engine-release.tsv, since the Stage 4 freeze,
/// 01.12.2026); naming the published id alone takes the same key. `--image` / `--vk` / `--vk-sha256`: another headers
/// image id (one you rebuilt), its verifying key and your own build's pin (engine/VERIFIER.md). A RISC Zero receipt is checked with v0.27.1's verifier. Exit 0 OK (chainwork at least Core's
/// minimum), 2 DEMO (below it), 1 FAIL.
/// `--include`: also check that block <hash> (as explorers print it) is at <height> on the proven chain, by its MMR
/// path (`--path`: the file `zyncapp headers-mmr-path` prints, one 64-hex hash per line, lowest first; empty for a
/// one-block peak). `--tx <txid>:<tx.json>`: and that transaction <txid> (as explorers print it: the one YOU ask about)
/// is in that block, by the JSON the path service's /tx answers: the block's header, the raw transaction and its
/// merkle branch, and the raw coinbase and its branch, which pin the tree's depth (headers.rs, verify_tx_in_header,
/// explains the 64-byte attack this closes). The raw transaction must hash to <txid>; the answer's own "txid" is not
/// read, so an answer about another transaction is refused. What was shown (block height and hash, and the txid) is
/// printed on the verdict line.
fn run(a: Vec<String>) -> ! {
    let (mut image, mut id, mut now, mut files) = (None::<String>, Identity::default(), None, Vec::new());
    let mut vk_path: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let (mut include, mut path, mut tx) = (None, None, None);
    // you built the headers image --image names yourself: else (an id that is not the published one) the verdict is at most DEMO
    let mut own_image = false;
    let mut it = a.into_iter();
    while let Some(x) = it.next() {
        match x.as_str() {
            "--image" => image = Some(it.next().unwrap_or_else(|| usage())),
            "--vk" => vk_path = Some(it.next().unwrap_or_else(|| usage())),
            "--vk-sha256" => vk_pin = Some(it.next().unwrap_or_else(|| usage())),
            "--now" => now = Some(it.next().unwrap_or_else(|| usage()).parse::<u64>().unwrap_or_else(|_| fail("--now: not a number"))),
            "--include" => include = Some(it.next().unwrap_or_else(|| usage())),
            "--path" => path = Some(it.next().unwrap_or_else(|| usage())),
            "--tx" => tx = Some(it.next().unwrap_or_else(|| usage())),
            "--own-image" => own_image = true,
            f if id.take(f, &mut || it.next()).unwrap_or_else(|e| fail(&e)) => {}
            f if f.starts_with("--") => fail(&format!("unknown flag {}", esc(f))),
            f => files.push(f.to_string()),
        }
    }
    if files.is_empty() { usage(); }
    let (pub_id, pub_key) = zapp_headers::published_key();
    let image = image.map(|h| h.trim().to_lowercase()).unwrap_or_else(|| {
        if vk_path.is_some() { fail("--vk needs --image: the id of the image you rebuilt, whose key it is") }
        println!("  the published headers image {pub_id}, its key built in");
        pub_id.to_string()
    });
    let vk: Vec<u8>;
    let key = match &vk_path {
        // the key pinned by the CALLER (review R1-6 #1): never pinned to itself
        Some(p) => {
            vk = swiftsync_verify::read_pinned_key(p, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&esc(&e)));
            let k = swiftsync_verify::EngineKey { bytes: &vk, pin: swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default() };
            println!("  verifying key {} matches the pin you gave ({})", esc(p), swiftsync_verify::hex(&k.pin));
            k
        }
        None if zapp_headers::is_published(&image) => pub_key,
        None => fail("--image needs --vk and --vk-sha256: the verifying key from that image's build, and your build's pin"),
    };
    let read_lines = |f: &str| -> Vec<String> {
        std::fs::read_to_string(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))))
            .lines().map(|l| l.trim().to_string()).filter(|l| !l.is_empty()).collect()
    };
    let inc = match (&include, &path) {
        (None, None) if tx.is_none() => None,
        (Some(i), Some(p)) => {
            let (h, x) = i.split_once(':').unwrap_or_else(|| fail("--include <height>:<hash>"));
            let h = h.parse::<i64>().unwrap_or_else(|_| fail("--include: bad height"));
            let pl = read_lines(p);
            let pr: Vec<&str> = pl.iter().map(|s| s.as_str()).collect();
            let t = tx.as_ref().map(|a: &String| {
                let (txid, f) = a.split_once(':').unwrap_or_else(|| fail("--tx <txid>:<tx.json> (the txid you ask about, then the answer's file)"));
                let j = std::fs::read(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))));
                // strict: the /tx answer's documented keys only, each once (review 11-18)
                zapp_headers::TxInclusion::from_json_bytes(txid, &j).unwrap_or_else(|e| fail(&format!("--tx {}: {e}", esc(f))))
            });
            Some(zapp_headers::Inclusion::parse(h, x, &pr, t).unwrap_or_else(|e| fail(&format!("--include: {e}"))))
        }
        _ => fail("--include <height>:<hash> needs --path <file> (and --tx needs --include)"),
    };
    let clock = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let now = match now { Some(t) if t <= clock => t, Some(_) => fail("--now must not be later than this clock"), None => clock };
    let bytes: Vec<Vec<u8>> = files.iter().map(|f| std::fs::read(f).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(f))))).collect();
    let refs: Vec<&[u8]> = bytes.iter().map(|b| b.as_slice()).collect();
    // chain identity and freshness (zapp-common): --mempool / --bitcoin-cli are asked for their tip height and the block
    // at the proven header tip, which the receipts give; their claim is judged by the library, as --expect is
    let (mut expect, mut extra) = (id.expect.clone(), Vec::new());
    if id.needs_lookup() {
        let pre = zapp_headers::verify_headers_own(&refs, &image, &key, now, None, None, own_image);
        if let Some(st) = pre.state.as_ref().filter(|_| pre.verdict != Verdict::Fail) {
            let h = u32::try_from(st.height).unwrap_or_else(|_| fail("the proven tip height is not a block height"));
            let (x, c) = zapp_common::tip_claim(&id, "mainnet", h, &st.hash, Some(&st.work));
            expect = x;
            extra = c;
        }
    }
    let mut rep = zapp_headers::verify_headers_own(&refs, &image, &key, now, expect.as_deref(), inc.as_ref(), own_image);
    if extra.iter().any(|c| !c.0) { rep.verdict = Verdict::Fail; }
    rep.checks.splice(0..0, extra);
    for (ok, what) in &rep.checks { println!("  [{}] {what}", if *ok { " ok " } else { "FAIL" }); }
    match (rep.verdict, &rep.state) {
        (Verdict::Fail, _) | (_, None) => { println!("SWIFTSYNC_VERIFY_FAIL: {} check(s) failed", rep.checks.iter().filter(|c| !c.0).count()); exit(1) }
        (v, Some(s)) => {
            let shown = rep.included.as_ref().map(|i| format!("; INCLUDED: block {} {} is at that height on this chain{}", i.height, i.hash_hex(),
                i.txid_hex().map(|t| format!(", with transaction {t} in it")).unwrap_or_default())).unwrap_or_default();
            let what = format!("header chain from genesis to {} {} (chainwork {}, MMR root {}){shown}", s.height, s.hash_hex(), s.work_hex(), s.mmr_root_hex());
            match v {
                Verdict::Current => println!("SWIFTSYNC_VERIFY_CURRENT: {what}; its tip is your source's current tip"),
                Verdict::Behind(n) => println!("SWIFTSYNC_VERIFY_BEHIND: {what}; your source's chain is {n} block(s) further on: a stale proof, it shows nothing after block {}{}",
                    s.height, if rep.included.is_some() { format!(" (the inclusion holds, {n} block(s) deeper in your chain)") } else { String::new() }),
                Verdict::TipUnchecked => println!("SWIFTSYNC_VERIFY_TIP_UNCHECKED: {what}; chain identity NOT checked: whether its tip is on your chain is not known (give --expect <height>:<hash>@<your tip height>, --mempool or --bitcoin-cli: a source you trust; a bare <height>:<hash> names a block, not your tip height)"),
                Verdict::NotOnYourChain => println!("SWIFTSYNC_VERIFY_NOT_ON_YOUR_CHAIN: {what}; but its tip is NOT in your source's chain (a fork, privately mined headers, or a source still syncing){}",
                    if rep.included.is_some() { ": the inclusion is on THIS chain, not yours" } else { "" }),
                Verdict::FromGenesis(g) => println!("SWIFTSYNC_VERIFY_FROM_GENESIS: {what}; PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain"),
                Verdict::Demo if rep.image_capped => println!("SWIFTSYNC_VERIFY_DEMO: {what}; {}", swiftsync_verify::capped_reason()),
                _ => {
                    let note = match rep.tip {
                        swiftsync_verify::TipStatus::Current => "; its tip is your source's current tip",
                        swiftsync_verify::TipStatus::Behind(_) => "; its tip is in your source's chain",
                        _ => "; chain identity NOT checked (give --expect <height>:<hash>@<your tip height>, --mempool or --bitcoin-cli: a source you trust; a bare <height>:<hash> names a block, not your tip height)",
                    };
                    println!("SWIFTSYNC_VERIFY_DEMO: a valid header chain below Core's minimum chain work: {what}{note}")
                }
            }
            exit(v.exit_code())
        }
    }
}
