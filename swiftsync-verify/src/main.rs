//! `swiftsync-verify [--network mainnet|signet] --image <hex> --vk <key file> [--anchor state.json] [--bitcoin-cli "<command>"] <proof.hze>`
//!
//! Checks a libzync chain proof (the chain from genesis, its coin log, and with the product image its counting trie
//! and live-coin hash) and the facts given with it, and prints every check. The verdict line and exit code
//! (engine/VERIFIER.md "Verdicts"): 0 `HAZYNC_VERIFY_CURRENT` (valid from genesis, past the checkpoint and the
//! minimum work, and its tip is your source's current tip), 3 `HAZYNC_VERIFY_BEHIND` (valid, and its tip is in your
//! source's chain, n blocks below its tip: a stale proof), 4 `HAZYNC_VERIFY_TIP_UNCHECKED` (valid, no source placed
//! its tip), 5 `HAZYNC_VERIFY_NOT_ON_YOUR_CHAIN` (valid blocks, its tip not in your source's chain), 2
//! `HAZYNC_VERIFY_DEMO` (a valid chain, but from a supplied anchor or below the minimum work: not shown to be the
//! network's), 1 `HAZYNC_VERIFY_FAIL` (anything else, including bad input and a source that failed or disagreed).
//! The SwiftSync hints file (design B) is retired: no proof takes one.
//!
//! Step 7 (the proven tip is on YOUR most-work chain) needs your node: with `--bitcoin-cli "bitcoin-cli -signet"`
//! (any command line that accepts RPC names as arguments) it asks the node for its tip height (`getblockcount`), its
//! block at the proof's height and that block's chainwork; the chainwork must equal the proof's when the block is the
//! proven tip. Without a source, the tip and work are printed for you to compare, and the verdict is TIP UNCHECKED.
//!
//! The proof is an engine (OpenVM) proof file (`HZE1`, engine/VERIFIER.md); a RISC Zero receipt is checked with
//! v0.27.1's verifier. With no `--image` the proof is checked against the network's PUBLISHED image, its key built in
//! (reproduce/engine-release.tsv, since the Stage 4 freeze, 01.12.2026). `--image <hex>` names another image id (one
//! you rebuilt, §5 step 9) and `--vk <file>` its verifying key, which is PINNED (OpenVM's verifier trusts the key it is
//! given): `--vk-sha256 <hex>` is the key file's SHA-256 from your own build (`vk.sha256`), and a key that does not hash
//! to it is refused. The image id alone adds no security: it does not bind the key, so a key that came with the proof,
//! unpinned, proves nothing (review R1-6 #1).
//!
//! `--own-image`: you built the image `--image` names yourself (§5 step 9). An image id you name that is not a
//! published one caps the verdict at DEMO (decided 29.11.2026, review R3-4 M1: this checker does not know which code
//! the id stands for, so a valid chain under it is not shown to be the network's program; NOT ON YOUR CHAIN and FAIL
//! stay); with `--own-image` the verdicts are those of a published image. A published image is never capped.
//!
//! `--handover <image hex>:<first height>` (repeat, oldest first): the lineage an image pins, for a reader who rebuilt
//! one that pins any (docs/libzync/HANDOVER.md).
//!
//! Chain identity and freshness (is the proven tip THE network's current tip?). The proof shows a valid chain from
//! genesis; where its tip stands is a question for a source the verifier trusts:
//! - `--expect <height>:<hash>@<tip height>`: your block at the proof's height (display order, as `getblockhash`
//!   prints it) and your tip's height: the proof's tip there is CURRENT (tip height = height) or BEHIND n (n blocks
//!   past it); another block there is NOT ON YOUR CHAIN. `--expect <height>:<hash>` (bare) names a block of your chain,
//!   NOT your tip height (29.11.2026): the proof's tip there is TIP UNCHECKED (on your chain, how far your tip is past it
//!   not known), another block there NOT ON YOUR CHAIN, a block at another height TIP UNCHECKED (it cannot place it).
//!   It never gives CURRENT.
//! - `--mempool`: ask mempool.space (/api/blocks/tip/height, then /api/block-height/<height>; signet: /signet/api);
//!   `--mempool-url <base>` for another esplora-compatible API;
//! - `--bitcoin-cli` (step 7 above), your own node.
//! A lookup gives BEHIND n when its chain is n blocks past the proof's tip. A source that fails, or two that disagree,
//! is FAIL; `--expect` beside a lookup must name the lookup's block at the proof's height.
//!
//! `--coinlog`, `--product`: kept for old command lines. The engine image is the product build (coin log, counting
//! trie, live-coin hash; profile bits 4-6), and the summary follows the proven profile, so neither is needed.
//! `--trie <fact.json>` (repeat): a counting-trie fact at the tip (coin unspent / spent by / absent, a script's balance,
//! its complete history), as `zync-path trie` writes it; checked against the verified state's trie root.
//! A fact's line is `[ok]` only when it holds AND the verdict is CURRENT; one that holds under any other verdict is
//! `[NOT CURRENT: holds at block H]` (`, n behind` under BEHIND), one that does not hold `[FAIL]` (engine/VERIFIER.md
//! "Facts under a verdict").
//!
//! A proof whose chainwork is below Core's `nMinimumChainWork` for the network is at best DEMO (exit 2): a valid chain
//! from genesis, but a low-work fork costs little to mine, so it is no evidence of the network's chain.
//!
//! `<proof.hze>` may also be a proof bundle (`.sspf`, docs/libzync/PROOF_BUNDLE.md); its header is then checked
//! against the verified result. `swiftsync-verify [flags] bundle <proof.hze> <out.sspf>` writes one, and refuses a
//! proof that does not verify.

use std::process::{exit, Command};
use swiftsync_verify::{check_bundle, hex, verify, Bundle, ChainState, Image, Inputs, Verdict, BUNDLE_MAGIC};

fn usage() -> ! {
    println!("HAZYNC_VERIFY_FAIL: bad arguments (see usage on stderr)");
    eprintln!("usage: swiftsync-verify [--network mainnet|signet] --image <hex> --vk <key file> --vk-sha256 <hex> [--own-image] [--coinlog] [--anchor state.json] [--bitcoin-cli \"<command>\"] [--now <unix seconds, earlier than the clock>] [--product] [--expect <height>:<block hash>[@<tip height>]] [--mempool | --mempool-url <url>] [--coin <fact.json>]... [--journey <journey.json>]... [--trie <fact.json>]... <proof.hze|bundle.sspf>");
    eprintln!("       swiftsync-verify [--network ...] --image <hex> --vk <key file> bundle <proof.hze> <out.sspf>   (a valid chain, or DEMO for low work only; never from an anchor)");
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

fn main() {
    // Any panic is a FAIL with exit 1: the documented outcomes are 0 to 5 (Verdict::exit_code) only.
    std::panic::set_hook(Box::new(|i| {
        use std::io::Write as _;
        let _ = writeln!(std::io::stdout(), "HAZYNC_VERIFY_FAIL: {}", format!("{i}").escape_debug());
        exit(1);
    }));
    // `--version` / `-V`: self-identify as the ENGINE verifier and name each network's published image, exit 0. A
    // stranger's first instinct is to run it (engine/stranger-test.sh step 1); earlier it printed only a bare crate
    // version, and a binary without the handler fell through to usage() and `SWIFTSYNC_VERIFY_FAIL: bad arguments`,
    // which reads as a broken download of the headline asset.
    if std::env::args().skip(1).any(|a| a == "--version" || a == "-V") {
        println!("hazync-verify {} — Hazync engine chain verifier (libzync engine)", env!("CARGO_PKG_VERSION"));
        println!("verifies engine (OpenVM) chain proofs; the published image's verifying key is built in");
        for net in ["mainnet", "signet"] {
            if let Some(img) = swiftsync_verify::Image::by_network(net) {
                println!("published {net} image: {}", img.method_id_hex);
            }
        }
        exit(0);
    }
    let mut args = std::env::args().skip(1);
    let (mut network, mut anchor, mut cli, mut image_hex, mut files) = ("mainnet".to_string(), None, None, None, Vec::new());
    let mut now_arg: Option<String> = None;
    let mut vk_path: Option<String> = None;
    let mut vk_pin: Option<String> = None;
    let mut handovers: Vec<swiftsync_verify::Handover> = Vec::new();
    let mut coinlog = false;
    let mut own_image = false;
    let mut product = false;
    let mut trie_facts: Vec<String> = Vec::new();
    let (mut expect, mut mempool): (Option<String>, Option<String>) = (None, None);
    let mut coin_facts: Vec<String> = Vec::new();
    let mut journeys: Vec<String> = Vec::new();
    let mut n_facts = 0usize;
    // the facts' lines among rep.checks (their marker follows the verdict)
    let mut fact_lines = 0..0;
    // the block each fact line is about, in order (Fable f2 #1): a coin fact or journey below the tip held there only
    let mut fact_ats: Vec<Option<u32>> = Vec::new();
    // each flag that takes one value once (--mempool and --mempool-url are one source): a repeat kept whichever came
    // last, so a wrapper that appends its caller's arguments could have its image, pin or tip source overridden
    // (Fable f2 #14). --coin, --journey, --trie and --handover take one each time.
    let mut seen: Vec<&'static str> = Vec::new();
    while let Some(a) = args.next() {
        let one = match a.as_str() {
            "--network" => Some("--network"), "--anchor" => Some("--anchor"), "--bitcoin-cli" => Some("--bitcoin-cli"),
            "--image" => Some("--image"), "--vk" => Some("--vk"), "--vk-sha256" => Some("--vk-sha256"), "--now" => Some("--now"),
            "--expect" => Some("--expect"), "--mempool" | "--mempool-url" => Some("--mempool / --mempool-url"),
            _ => None,
        };
        if let Some(f) = one {
            if seen.contains(&f) { fail(&format!("{f}: give it once")) }
            seen.push(f);
        }
        match a.as_str() {
            "--network" => network = args.next().unwrap_or_else(|| usage()),
            "--anchor" => anchor = Some(args.next().unwrap_or_else(|| usage())),
            "--bitcoin-cli" => cli = Some(args.next().unwrap_or_else(|| usage())),
            "--image" => image_hex = Some(args.next().unwrap_or_else(|| usage())),
            "--vk" => vk_path = Some(args.next().unwrap_or_else(|| usage())),
            "--vk-sha256" => vk_pin = Some(args.next().unwrap_or_else(|| usage())),
            "--now" => now_arg = Some(args.next().unwrap_or_else(|| usage())),
            "--coinlog" => coinlog = true,
            "--own-image" => own_image = true,
            "--product" => { coinlog = true; product = true }
            "--trie" => trie_facts.push(args.next().unwrap_or_else(|| usage())),
            "--expect" => expect = Some(args.next().unwrap_or_else(|| usage())),
            "--mempool" => mempool = Some(String::new()),
            "--mempool-url" => mempool = Some(args.next().unwrap_or_else(|| usage())),
            "--coin" => coin_facts.push(args.next().unwrap_or_else(|| usage())),
            "--journey" => journeys.push(args.next().unwrap_or_else(|| usage())),
            "--handover" => {
                let v = args.next().unwrap_or_else(|| usage());
                let bad = || -> ! { fail(&format!("--handover {v:?}: want <64 hex digits>:<height>[:<64 hex digits: the predecessor's RISC Zero verifier parameters, for a cross-version handover>]")) };
                let mut it = v.split(':');
                let (id, h, ver) = (it.next().unwrap_or_else(|| bad()), it.next().unwrap_or_else(|| bad()), it.next());
                if it.next().is_some() { bad() }
                let id = swiftsync_verify::hex32(&id.to_lowercase()).unwrap_or_else(|| bad());
                let verifier = match ver {
                    None => swiftsync_verify::pin::SAME_ZKVM,
                    Some(x) => swiftsync_verify::hex32(&x.to_lowercase()).unwrap_or_else(|| bad()),
                };
                handovers.push(swiftsync_verify::Handover {
                    image: swiftsync_verify::words(&id),
                    first_height: h.parse().unwrap_or_else(|_| bad()),
                    verifier,
                });
            }
            "-h" | "--help" => usage(),
            _ if a.starts_with("--") => usage(),
            _ => files.push(a),
        }
    }
    let make_bundle = files.first().map(|f| f == "bundle").unwrap_or(false);
    if make_bundle {
        files.remove(0);
    }
    let mut image = Image::by_network(&network).unwrap_or_else(|| fail(&format!("unknown network {network:?}")));
    if let Some(h) = &image_hex {
        // A built-in image keeps its own lineage (an earlier image of the chain); any other id takes the network's.
        image = match Image::by_id(&network, h) {
            Some(i) => i,
            None => image.with_method_id(&h.to_lowercase()).unwrap_or_else(|| fail(&format!("--image {h:?}: not 64 hex digits"))),
        };
        println!("  image id given on the command line: {}", image.method_id_hex);
    }
    if !handovers.is_empty() {
        image = image.with_lineage(handovers);
    }
    if own_image {
        image = image.as_own_build();
    }
    match (&image_hex, &vk_path) {
        (Some(_), Some(vk)) => {
            let bytes = swiftsync_verify::read_pinned_key(vk, vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(&esc(&e)));
            println!("  verifying key {} matches the pin you gave ({})", esc(vk), vk_pin.as_deref().unwrap_or_default().trim().to_lowercase());
            let pin = swiftsync_verify::hex32(vk_pin.as_deref().unwrap_or_default().trim()).unwrap_or_default();
            image = image.with_pinned_engine_key(bytes, &pin).unwrap_or_else(|e| fail(&esc(&e)));
        }
        (None, Some(_)) => fail("--vk needs --image: the id of the image you rebuilt, whose key it is"),
        (Some(_), None) if image.engine_key.is_none() => fail("--image needs --vk: the verifying key from that image's build"),
        _ => {}
    }
    if product {
        image = image.with_product();
    } else if coinlog {
        image = image.with_coinlog();
    }
    let read = |p: &str| -> Vec<u8> { std::fs::read(p).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(p)))) };
    // The retired hints-file argument: say so rather than print the usage.
    if files.iter().any(|f| f == "-" || f.ends_with(".hints")) {
        fail("no proof takes a SwiftSync hints file any more (design B is retired, E2): give the proof alone");
    }
    let anchor_given = anchor.is_some();
    let anchor: Option<ChainState> = anchor.map(|p| {
        serde_json::from_slice(&read(&p)).unwrap_or_else(|e| fail(&format!("{}: not a ChainState: {e}", esc(&p))))
    });
    let mut now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).expect("clock").as_secs();
    // For testing time-too-new. Only an earlier clock is accepted: it can make the check fail, never make it pass.
    if let Some(v) = now_arg {
        let t: u64 = v.parse().unwrap_or_else(|_| fail("--now takes unix seconds"));
        if t > now {
            fail("--now may only set the clock back");
        }
        now = t;
    }
    if make_bundle {
        let [receipt, out] = files.as_slice() else { usage() };
        let b = Bundle::make(&read(receipt), image, anchor, now).unwrap_or_else(|e| fail(&e));
        std::fs::write(out, b.encode()).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(out))));
        println!("SWIFTSYNC_BUNDLE_WRITTEN: {} (height {}, image {})", esc(out), b.stop_height, image.method_id_hex);
        exit(0);
    }
    let [receipt] = files.as_slice() else { usage() };
    let receipt_bytes = read(receipt);
    let mut rep = if receipt_bytes.starts_with(BUNDLE_MAGIC) {
        let b = Bundle::decode(&receipt_bytes).unwrap_or_else(|e| fail(&format!("{}: {e}", esc(receipt))));
        println!("  {} is a proof bundle; its header is checked against the verified result", esc(receipt));
        check_bundle(&b, image, anchor, now)
    } else {
        verify(&Inputs { receipt: &receipt_bytes, image, anchor, now })
    };

    // Step 7 and chain identity: where the proven tip stands in a chain the user trusts. Each lookup source (your node,
    // an explorer) gives its tip height and, when its chain reaches the proof's height, its block there; --expect alone
    // says "my block h is hash" (bare: no tip height, so at most TIP UNCHECKED) or h:hash@t (that block, and a tip at t). The verdict says what
    // they found (engine/VERIFIER.md "Verdicts"): CURRENT, BEHIND n, TIP UNCHECKED or NOT ON YOUR CHAIN.
    let mut claim: Option<String> = None;
    if let Some(cs) = &rep.state {
        let tip = display(&cs.tip_hash);
        let mut lookups: Vec<swiftsync_verify::Lookup> = Vec::new();
        let mut src_ok = true;
        if let Some(cmd) = &cli {
            match node_tip(cmd, cs.height) {
                Err(e) => { rep.checks.push((false, format!("your node's chain ({e})"))); src_ok = false }
                Ok((t, at)) => {
                    match &at {
                        None => rep.checks.push((true, format!("your node's tip is block {t}: it has no block {}", cs.height))),
                        Some((hash, work)) => {
                            rep.checks.push((true, format!("your node's tip is block {t}; its block {} is {hash}", cs.height)));
                            // the chainwork is compared only at the proven block: another block's says nothing about this one
                            if *hash == tip {
                                let pw = work_hex(&cs.cum_work);
                                if *work != pw { src_ok = false }
                                rep.checks.push((*work == pw, format!("your node's chainwork at it equals the proven cum_work {pw} (node: {work})")));
                            }
                        }
                    }
                    lookups.push(swiftsync_verify::Lookup { source: "your node".into(), tip: t, at_height: at.map(|a| a.0) });
                }
            }
        }
        if let Some(base) = &mempool {
            let base = if base.is_empty() {
                if image.network == "signet" { "https://mempool.space/signet/api".to_string() } else { "https://mempool.space/api".to_string() }
            } else { base.trim_end_matches('/').to_string() };
            match explorer_tip(&base, cs.height) {
                Ok((t, at)) => {
                    rep.checks.push((true, match &at {
                        Some(x) => format!("{base}: the tip is block {t}; block {} is {x}", cs.height),
                        None => format!("{base}: the tip is block {t}: no block {}", cs.height),
                    }));
                    lookups.push(swiftsync_verify::Lookup { source: base.clone(), tip: t, at_height: at });
                }
                Err(e) => { rep.checks.push((false, format!("{e}: chain identity not checked"))); src_ok = false }
            }
        }
        if src_ok && !lookups.is_empty() {
            match swiftsync_verify::merge_lookups(cs.height, &lookups) {
                Ok(c) => claim = Some(c.to_string()),
                Err(e) => rep.checks.push((false, e)),
            }
            // --expect beside a lookup pins the block at its height: it must be the proof's height and the lookups' block
            if let (Some(e), Some(c)) = (&expect, claim.clone()) {
                use swiftsync_verify::TipClaim;
                // --expect names a block in either form (h:hash, or h:hash@t: beside a lookup, the lookup gives the tip)
                let named = match TipClaim::parse(e) {
                    Some(TipClaim::Tip { height, hash }) | Some(TipClaim::InChain { height, hash, .. }) => Some((height, hash)),
                    _ => None,
                };
                let agrees = match (named, TipClaim::parse(&c)) {
                    (Some((h, x)), Some(TipClaim::InChain { height, hash, .. })) => h == height && x == hash,
                    _ => false,
                };
                rep.checks.push((agrees, format!("--expect {e}: {}", if agrees { "the block your other source names" } else { "not the block your other source names at the proof's height (give --expect <proof height>:<hash>, or one source)" })));
                if !agrees { claim = None }
            }
        } else if lookups.is_empty() && src_ok {
            claim = expect.clone();
        }
        // zyncAPP coin facts (ZYNCAPPS.md §8) against this verified state.
        // Facts are checked only against a state whose receipt verified: on a failed receipt the journal is the
        // prover's word, so a fact "holding" against it means nothing (review 11-03).
        let receipt_failed = rep.verdict == Verdict::Fail;
        // the block-leaf format by height (docs/libzync/UNDO.md): facts opening a block at or above it carry its undo hash
        let uf = rep.undo_from;
        n_facts = coin_facts.len() + journeys.len() + trie_facts.len();
        if receipt_failed {
            for p in coin_facts.iter().chain(journeys.iter()).chain(trie_facts.iter()) {
                rep.checks.push((false, format!("{}: NOT checked: the receipt did not verify", esc(p))));
            }
            coin_facts.clear();
            journeys.clear();
            trie_facts.clear();
        }
        let fact_from = rep.checks.len();
        for p in &trie_facts {
            let f: Result<swiftsync_verify::TrieFact, String> = std::fs::read(p).map_err(|e| e.to_string())
                .and_then(|b| serde_json::from_slice(&b).map_err(|e| e.to_string()));
            fact_ats.push(f.as_ref().ok().map(|f| f.at));
            match f.and_then(|f| swiftsync_verify::check_trie_fact(cs, uf, &f)) {
                Ok(line) => rep.checks.push((true, format!("--trie {}: {line}", esc(p)))),
                Err(e) => rep.checks.push((false, format!("--trie {}: {e}", esc(p)))),
            }
        }
        for p in &coin_facts {
            let f: Result<swiftsync_verify::CoinFact, String> = std::fs::read(p).map_err(|e| e.to_string())
                .and_then(|b| serde_json::from_slice(&b).map_err(|e| e.to_string()));
            fact_ats.push(f.as_ref().ok().map(|f| f.at));
            match f.and_then(|f| swiftsync_verify::check_coin_fact(cs, uf, &f)) {
                Ok(line) => rep.checks.push((true, format!("--coin {}: {line}", esc(p)))),
                Err(e) => rep.checks.push((false, format!("--coin {}: {e}", esc(p)))),
            }
        }
        for p in &journeys {
            let f: Result<swiftsync_verify::CoinJourney, String> = std::fs::read(p).map_err(|e| e.to_string())
                .and_then(|b| serde_json::from_slice(&b).map_err(|e| e.to_string()));
            fact_ats.push(f.as_ref().ok().map(|f| f.fact.at));
            match f.and_then(|f| swiftsync_verify::check_coin_journey(cs, uf, &f)) {
                Ok(line) => rep.checks.push((true, format!("--journey {}: {line}", esc(p)))),
                Err(e) => rep.checks.push((false, format!("--journey {}: {e}", esc(p)))),
            }
        }
        fact_lines = fact_from..rep.checks.len();
    }
    // the other checks' FAIL first, then the tip line and the verdict (a failed source or fact is FAIL whatever the tip)
    let status = swiftsync_verify::judge_report_tip(&mut rep, claim.as_deref());

    // a fact's line is [ok] only under CURRENT: one that holds under another verdict says where it held (29.11.2026);
    // one about a block below the tip is [NOT CURRENT: holds at block <at>, <n> behind] under CURRENT too (Fable f2 #1)
    let fact_h = rep.state.as_ref().map_or(0, |c| c.height);
    for (i, (ok, what)) in rep.checks.iter().enumerate() {
        let at = |i: usize| fact_ats.get(i - fact_lines.start).copied().flatten().unwrap_or(fact_h);
        let mark = if fact_lines.contains(&i) { swiftsync_verify::FactStanding::of_at(*ok, rep.verdict, fact_h, at(i)).mark() }
            else if *ok { "ok".to_string() } else { "FAIL".to_string() };
        println!("  [{mark}] {what}");
    }
    // Only a journal that passed: under FAIL its fields are the prover's word (review round 3).
    if let Some(cs) = rep.state.as_ref().filter(|_| rep.verdict != Verdict::Fail) {
        println!("  chain: tip {} at height {}, cum_work 0x{}", display(&cs.tip_hash), cs.height, work_hex(&cs.cum_work));
        // What a consumer reads from the block forest: which blocks' leaves commit their undo data (docs/libzync/UNDO.md).
        println!("  block forest: {}", match rep.undo_from {
            swiftsync_verify::pin::NO_UNDO => "no block's leaf commits its undo data (an image before the commitment)".to_string(),
            1 => "every block's leaf (1 to the tip) commits its undo hash (docs/libzync/UNDO.md)".to_string(),
            u => format!("leaves commit their undo hash from block {u} (the blocks below were proved by an image without it)"),
        });
        // Described by the PROVEN profile (it passed: cs.profile == the image's), not by the flags: the published images
        // already are the product build, so without --product a v2 journal was summarised the v1 way ("UTXO set at H:
        // N coins (Utreexo roots)"), its verdict right and its description wrong (stranger test 11-12, ROADMAP O8).
        if cs.profile & swiftsync_verify::PROFILE_COINLOG != 0 {
            println!("  coin log: {} coins ever appended, {} sat live (COINLOG.md)", cs.utxo_leaves, cs.utxo_value);
            if cs.profile & swiftsync_verify::PROFILE_TRIE != 0 {
                println!("  counting trie root: {} (absence, history, balances: --trie)", hex(&cs.trie_root));
                // live_set is a flag, not a count: 0 = the hash is the identity (no live coins), 1 = live_hash is the point
                println!("  live-coin hash: {} (instant IBD: a downloaded UTXO set must hash to it)",
                         if cs.live_set == 0 { "the empty set".to_string() } else { format!("x {:08x}..", cs.live_hash[7]) });
            }
        } else {
            println!("  UTXO set at H: {} coins (Utreexo roots, UTREEXO_FORMAT.md)", cs.utxo_leaves);
        }
    }
    // Facts about a chain whose tip nobody placed: a valid chain with enough work can still be a stale branch, and a
    // transaction "in block h" of it may have been reorged out (adversarial review, 11-03): TIP UNCHECKED says so.
    let h = rep.state.as_ref().map_or(0, |c| c.height);
    let tiph = rep.state.as_ref().map_or(String::new(), |c| display(&c.tip_hash));
    let av = rep.state.as_ref().map_or(false, |c| c.profile & swiftsync_verify::PROFILE_ASSUMEVALID != 0);
    let avs = if av { " (ASSUMEVALID: scripts and signatures NOT checked)" } else { "" };
    let facts = if n_facts > 0 { format!(", and the {n_facts} fact(s) given hold on it") } else { String::new() };
    // under any verdict but CURRENT the facts' lines are NOT CURRENT, not [ok]: they held at block H only
    let facts_nc = if n_facts > 0 { format!(" (the {n_facts} fact(s) hold at block {h} only: their lines are NOT CURRENT, not ok)") } else { String::new() };
    let what = "the chain and its coin log";
    let unchecked = format!("compare block {h} = {tiph} with a source you trust (--bitcoin-cli, --mempool, or --expect {h}:<your block {h}>@<your tip height>)");
    // under DEMO the tip is still reported: what the source said, or how to ask one
    let tipnote = match status {
        swiftsync_verify::TipStatus::Current => "; its tip is your source's current tip".to_string(),
        swiftsync_verify::TipStatus::Behind(n) => format!("; its tip is in your source's chain, {n} block(s) below your source's tip"),
        _ => format!("; tip unchecked: {unchecked}"),
    };
    match rep.verdict {
        Verdict::Current => println!("HAZYNC_VERIFY_CURRENT: the chain above and its coin log are proven at height {h}{avs}{facts}; block {h} is your source's current tip"),
        Verdict::Behind(n) => println!("HAZYNC_VERIFY_BEHIND: {n} block(s): the chain above and its coin log are proven at height {h}{avs}{facts}; your source's chain is {n} block(s) further on: a stale proof, it shows nothing after block {h}{}",
            if n_facts > 0 { format!(" (a fact about the tip, an unspent coin or a balance, is as of block {h}: it may have changed since; the facts' lines are NOT CURRENT, not ok)") } else { String::new() }),
        Verdict::TipUnchecked => println!("HAZYNC_VERIFY_TIP_UNCHECKED: the chain above and its coin log are proven at height {h}{avs}{facts}; whether block {h} is your chain's current tip is NOT checked: {unchecked}{facts_nc}"),
        Verdict::NotOnYourChain => println!("HAZYNC_VERIFY_NOT_ON_YOUR_CHAIN: valid blocks to height {h}, but its tip {tiph} is NOT in your source's chain (a fork, privately mined blocks, or a source still syncing): nothing that depends on the tip holds"),
        Verdict::FromGenesis(g) => println!("HAZYNC_VERIFY_FROM_GENESIS: {what}: a valid chain from genesis to block {g}{avs}; the proof has not yet reached Core's minimum chainwork and the checkpoint (block {}) for {}, so it is not yet compared with your chain{tipnote}", image.checkpoint_height, image.network),
        Verdict::Demo if rep.image_capped => println!("HAZYNC_VERIFY_DEMO: {what}: a valid chain at height {h}{avs}, but {}{tipnote}", swiftsync_verify::capped_reason()),
        Verdict::Demo if rep.low_work && anchor_given => println!("HAZYNC_VERIFY_DEMO: {what}: FROM THE GIVEN ANCHOR ONLY, and below Core's minimum chainwork or the pinned checkpoint{tipnote}"),
        Verdict::Demo if rep.low_work => println!("HAZYNC_VERIFY_DEMO: {what}: a valid chain from genesis, but below Core's minimum chainwork or the pinned checkpoint for {}: not shown to be the network's chain{tipnote}", image.network),
        Verdict::Demo => println!("HAZYNC_VERIFY_DEMO: consistent with {what} FROM THE GIVEN ANCHOR ONLY -- not a proof{tipnote}"),
        Verdict::Fail => println!("HAZYNC_VERIFY_FAIL: {} check(s) failed", rep.checks.iter().filter(|(ok, _)| !ok).count()),
    }
    exit(rep.verdict.exit_code());
}

/// Ask the node for its tip height (`getblockcount`) and, when its chain reaches `height`, (its block hash there, that
/// block's chainwork), both as the node prints them.
fn node_tip(cmd: &str, height: u32) -> Result<(u32, Option<(String, String)>), String> {
    let run = |extra: &[&str]| -> Result<String, String> {
        let mut parts = cmd.split_whitespace();
        let prog = parts.next().ok_or("empty --bitcoin-cli")?;
        let out = Command::new(prog).args(parts).args(extra).output().map_err(|e| format!("{prog}: {e}"))?;
        if !out.status.success() {
            return Err(format!("{cmd} {}: {:?}", extra.join(" "), String::from_utf8_lossy(&out.stderr).trim()));
        }
        Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
    };
    let t = run(&["getblockcount"])?;
    let t: u32 = t.parse().map_err(|_| format!("getblockcount gave {t:?}"))?;
    if t < height {
        return Ok((t, None));
    }
    let hash = run(&["getblockhash", &height.to_string()])?.to_lowercase();
    if hash.len() != 64 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(format!("getblockhash {height} gave {hash:?}"));
    }
    let header: serde_json::Value = serde_json::from_str(&run(&["getblockheader", &hash])?).map_err(|e| e.to_string())?;
    let work = header["chainwork"].as_str().ok_or("getblockheader has no chainwork")?.to_string();
    Ok((t, Some((hash, work))))
}

/// Ask an esplora-compatible API for its tip height (`/blocks/tip/height`) and, when its chain reaches `height`, its
/// block there (`/block-height/<height>`).
fn explorer_tip(base: &str, height: u32) -> Result<(u32, Option<String>), String> {
    let get = |url: String| -> Result<String, String> {
        match Command::new("curl").args(["-q", "-g", "-sf", "--max-time", "30", "--proto", "=https", "--proto-redir", "=https", "--", &url]).output() {
            Ok(o) if o.status.success() => Ok(String::from_utf8_lossy(&o.stdout).trim().to_lowercase()),
            Ok(o) => Err(format!("{url}: request failed ({})", o.status)),
            Err(e) => Err(format!("curl {url}: {e}")),
        }
    };
    let t = get(format!("{base}/blocks/tip/height"))?;
    let t: u32 = t.parse().map_err(|_| format!("{base}/blocks/tip/height: not a height ({:?})", t.chars().take(40).collect::<String>()))?;
    if t < height {
        return Ok((t, None));
    }
    let x = get(format!("{base}/block-height/{height}"))?;
    if x.len() != 64 || !x.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(format!("{base}/block-height/{height}: not a block hash ({:?})", x.chars().take(80).collect::<String>()));
    }
    Ok((t, Some(x)))
}

/// A hash as `getblockhash` prints it (reversed internal order).
fn display(h: &[u8; 32]) -> String {
    let mut r = *h;
    r.reverse();
    hex(&r)
}

/// cum_work (32 bytes LE) as `getblockheader` prints chainwork: 64 hex digits, big-endian.
fn work_hex(w: &[u8; 32]) -> String {
    display(w)
}
