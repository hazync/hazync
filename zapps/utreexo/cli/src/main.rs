//! zapp-utreexo: check a Utreexo roots zyncAPP proof (docs/libzync/UTREEXO_ZAPP.md §6) and print the proven
//! accumulator in Floresta's `AssumeUtreexoValue` form.
//!
//!   zapp-utreexo verify <final run proof.hze> [--image <hex> --vk <key file> --vk-sha256 <hex>] [--core-image <hex>] [--base-image <hex>]
//!                       [--network mainnet|signet] [--expect <H>:<hash>[@<tip height>]] [--mempool | --mempool-url <base>]
//!                       [--bitcoin-cli "<cmd>"] [--expect-tip <T>:<hash>@<tip height>] [--json] [--floresta] [--allow-demo]
//!   zapp-utreexo id
//!
//! The proof is an ENGINE (OpenVM) proof file. By default it is checked against the PUBLISHED images (reproduce/
//! engine-release.tsv, since the Stage 4 freeze, 01.12.2026): the utreexo image (the utreexo-tip image for a tip step),
//! its key built in, the base image of a tip step, and the network's core image. `--image` names an image you rebuilt
//! instead, with `--vk`, its key file from your own build, and `--vk-sha256`, that file's SHA-256 (engine/VERIFIER.md:
//! the key, not the image id, authenticates an engine proof); a published id takes only its own key. `--core-image` and
//! `--base-image` name other core and base images. A RISC Zero receipt is checked with v0.27.1.
//! `--network`: the network the proof must be for (default mainnet, as every zAPP CLI); a proof of another network is
//! FAIL, and the identity sources are asked about this network. `--expect`: block H from YOUR node's header chain
//! (`bitcoin-cli getblockhash H`, or Floresta's own headers; until 16.11.2026 `--expect-at`); `--expect-tip`: your tip
//! source for the core tip T, in swiftsync_verify::TipClaim's grammar (`T:hash@<tip height>` your block T and your
//! tip's height, `@<tip height>` a chain ending below T, a bare `T:hash` your block T with no tip height: at most TIP
//! UNCHECKED, 29.11.2026). With T = H and no `--expect-tip`, `--expect` is the tip claim too (`H:hash@<tip height>` for
//! CURRENT or BEHIND; a bare `H:hash` places block H, and the tip is TIP UNCHECKED). The chain-identity flags every zAPP CLI takes (zapps/common:
//! `--mempool`, `--mempool-url`, `--bitcoin-cli`) are asked for block H and for the core tip T (its height there and
//! the source's tip height; a given `--expect-tip` must name the block they name, and the node's chainwork at T is
//! compared with the proven one).
//! The verdict (engine/VERIFIER.md "Verdicts", 28.11.2026) and exit code: 0 `ZAPP_UTREEXO_CURRENT` (the core tip is
//! your source's current tip and block H is your block H), 3 `ZAPP_UTREEXO_BEHIND` (the core proof is n blocks behind
//! your tip: the roots for block H stand while block H stays in your chain), 4 `ZAPP_UTREEXO_TIP_UNCHECKED` (block H
//! or the core tip not placed in your chain, or no tip height stated), 5 `ZAPP_UTREEXO_NOT_ON_YOUR_CHAIN` (block H or the core tip is not in
//! your chain), 2 `ZAPP_UTREEXO_DEMO` (below minimum work or the checkpoint, or an image you named that is not a published
//! one, without `--own-image`), 1 `ZAPP_UTREEXO_FAIL` or a usage error.
//! `--own-image`: you built the images you name (`--image`, `--base-image`, `--core-image`) yourself. Without it an id
//! you name that is not a published one caps the verdict at DEMO (decided 29.11.2026; FAIL and NOT ON YOUR CHAIN stay);
//! a published image is never capped.
//!
//! Output: the check lines and the verdict line on stdout. With `--json` or `--floresta`, stdout holds ONLY that
//! output (the checks and the verdict line go to stderr), and it is printed only on CURRENT or BEHIND, or on TIP
//! UNCHECKED or DEMO with `--allow-demo` (the JSON's `verdict` says which: "current", "behind" with `behind` the block
//! count, "tip-unchecked", "demo"; never on NOT ON YOUR CHAIN or FAIL): an unchecked value is never emitted where a
//! script would take it as proven. The
//! JSON names the `network` checked and where the `image` comes from (`image_source`: "builtin-pinned", the published
//! image, or "caller" for an id named with `--image` that is not a published one); the
//! `--floresta` source starts with a comment line naming the network.
use swiftsync_verify::Verdict;
use zapp_common::Identity;
use zapp_utreexo::{journal_kind, published_key, verify_utreexo_on_own, verify_utreexo_tip_on_own, TipStatement, UtreexoReport, IMAGE_BUILTIN_UNPINNED,
                   IMAGE_CALLER, KIND_UTREEXO_TIP, NETWORKS, UTREEXO_IMAGE_ID, UTREEXO_IMAGE_LABEL, UTREEXO_TIP_IMAGE_ID};

const USAGE: &str = "usage: zapp-utreexo verify <proof.hze> [--image hex --vk <key file> --vk-sha256 hex] [--core-image hex] [--base-image hex] [--network mainnet|signet] [--expect H:hash] [--mempool | --mempool-url <base>] [--bitcoin-cli \"<cmd>\"] [--expect-tip T:hash[@tip height]] [--json] [--floresta] [--allow-demo] [--own-image] | id";

fn usage(m: &str) -> ! {
    eprintln!("zapp-utreexo: {m}\n{USAGE}");
    std::process::exit(1)
}

#[derive(Default)]
struct Opts {
    receipt: String,
    network: Option<String>,
    id: Identity,
    expect_tip: Option<String>,
    image: Option<String>,
    base_image: Option<String>,
    core_image: Option<String>,
    vk: Option<String>,
    vk_pin: Option<String>,
    json: bool,
    floresta: bool,
    allow_demo: bool,
    /// `--own-image`: the caller built every image it names (29.11.2026)
    own_image: bool,
}

fn parse(a: &[String]) -> Opts {
    let mut o = Opts::default();
    let mut it = a.iter();
    let val = |it: &mut std::slice::Iter<String>, f: &str| -> String {
        match it.next() {
            Some(v) if !v.starts_with("--") => v.clone(),
            _ => usage(&format!("{f} needs a value")),
        }
    };
    let mut pos = Vec::new();
    while let Some(x) = it.next() {
        match x.as_str() {
            "--network" if o.network.is_some() => usage("--network: give it once"),
            "--network" => {
                let n = val(&mut it, x);
                if !NETWORKS.contains(&n.as_str()) { usage(&format!("--network {n:?}: mainnet or signet")) }
                o.network = Some(n)
            }
            "--expect-tip" if o.expect_tip.is_some() => usage("--expect-tip: give it once"),
            "--expect-tip" => o.expect_tip = Some(val(&mut it, x)),
            "--image" if o.image.is_some() => usage("--image: give it once"),
            "--image" => o.image = Some(val(&mut it, x)),
            "--base-image" if o.base_image.is_some() => usage("--base-image: give it once"),
            "--base-image" => o.base_image = Some(val(&mut it, x)),
            "--core-image" if o.core_image.is_some() => usage("--core-image: give it once"),
            "--core-image" => o.core_image = Some(val(&mut it, x)),
            "--vk" if o.vk.is_some() => usage("--vk: give it once"),
            "--vk" => o.vk = Some(val(&mut it, x)),
            "--vk-sha256" if o.vk_pin.is_some() => usage("--vk-sha256: give it once"),
            "--vk-sha256" => o.vk_pin = Some(val(&mut it, x)),
            "--json" => o.json = true,
            "--floresta" => o.floresta = true,
            "--allow-demo" => o.allow_demo = true,
            "--own-image" => o.own_image = true,
            f if o.id.take(f, &mut || match it.next() { Some(v) if !v.starts_with("--") => Some(v.clone()), _ => None })
                .unwrap_or_else(|e| usage(&e)) => {}
            f if f.starts_with("--") => usage(&format!("unknown flag {f}")),
            p => pos.push(p.to_string()),
        }
    }
    if pos.len() != 1 {
        usage("give exactly one receipt");
    }
    o.receipt = pos.remove(0);
    if o.vk.is_some() && o.image.is_none() {
        usage("--vk needs --image: the id of the image you rebuilt, whose key it is");
    }
    o
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    match a.first().map(|s| s.as_str()) {
        Some("id") if a.len() == 1 => {
            println!("ZAPP_UTREEXO_IMAGE_ID {UTREEXO_IMAGE_ID} ({UTREEXO_IMAGE_LABEL})");
            println!("ZAPP_UTREEXO_TIP_IMAGE_ID {UTREEXO_TIP_IMAGE_ID} (the published utreexo-tip image)");
        }
        Some("verify") => {
            let o = parse(&a[1..]);
            let machine = o.json || o.floresta;
            // with machine output, everything human goes to stderr
            let say = |s: &str| if machine { eprintln!("{s}") } else { println!("{s}") };
            let fail = |m: String| -> ! { say(&format!("ZAPP_UTREEXO_FAIL: {m}")); std::process::exit(1) };
            let r = std::fs::read(&o.receipt).unwrap_or_else(|e| fail(format!("{}: {e}", o.receipt)));
            // a base receipt (a walk from genesis, kind 'ZU' 1) or a tip step ('ZU' 2, §10): the journal's kind word
            // picks which statement the receipt is checked as (and under which image); the receipt then must verify
            let tip = journal_kind(&r) == Some(KIND_UTREEXO_TIP);
            // the image: the one named, else the published image of the proof's kind (its key built in)
            let image = o.image.clone().unwrap_or_else(|| (if tip { UTREEXO_TIP_IMAGE_ID } else { UTREEXO_IMAGE_ID }).to_string());
            let lid = image.trim().to_lowercase();
            let published = if lid == UTREEXO_IMAGE_ID { Some("utreexo") } else if lid == UTREEXO_TIP_IMAGE_ID { Some("utreexo-tip") } else { None };
            // --vk: the key file, pinned by the CALLER (--vk-sha256; review R1-6 #1): never pinned to itself; a published
            // id takes only its own key (Fable f2 #3: a published id never vouches for a caller's key)
            let vk: Vec<u8> = match (&o.vk, published) {
                (Some(vkp), p) => {
                    let vk = swiftsync_verify::read_pinned_key(vkp, o.vk_pin.as_deref(), "--vk").unwrap_or_else(|e| fail(e));
                    if let Some(name) = p {
                        if published_key(name).map(|k| k.bytes) != Some(&vk[..]) {
                            fail(format!("--vk: the {name} image {lid} is a published one, with its own key built in: it takes no other key"));
                        }
                    }
                    vk
                }
                (None, Some(name)) => published_key(name).unwrap_or_else(|| fail(format!("the built-in {name} key is not its published pin's"))).bytes.to_vec(),
                (None, None) => usage("--image names an image that is not a published one: give its --vk and --vk-sha256 (from your own build)"),
            };
            let pin: [u8; 32] = { use sha2::Digest as _; sha2::Sha256::digest(&vk).into() };
            let key = swiftsync_verify::EngineKey { bytes: &vk, pin };
            let core = o.core_image.as_deref().unwrap_or("");
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
            let net = o.network.as_deref().unwrap_or("mainnet");
            if o.base_image.is_some() && !tip { usage("--base-image: only for a tip receipt"); }
            // a tip step's base: the one named, else the published utreexo image
            let base_image = o.base_image.as_deref().unwrap_or(UTREEXO_IMAGE_ID);
            let image = image.as_str();
            if tip { say(&format!("  a tip receipt (UTREEXO_ZAPP.md §10): base image {base_image}")); }
            let check = |e1: Option<&str>, e2: Option<&str>| -> (UtreexoReport, Option<TipStatement>) {
                if tip {
                    let t = verify_utreexo_tip_on_own(net, &r, image, &key, base_image, core, now, e1, e2, o.own_image);
                    (t.report, t.tip)
                } else {
                    (verify_utreexo_on_own(net, &r, image, &key, core, now, e1, e2, o.own_image), None)
                }
            };
            say(&format!("  network {net} (the proof must be for it{})", if o.network.is_none() { "; the default, --network names another" } else { "" }));
            // chain identity (zapp-common): --mempool / --bitcoin-cli are asked, about the network the CALLER named, for
            // block H (placement) and for the core tip T (freshness: their tip height and block T), which the receipt
            // names, only once it verifies; --expect must agree with their block H, --expect-tip with their block T
            let (mut expect, mut expect_tip, mut extra) = (o.id.expect.clone(), o.expect_tip.clone(), Vec::new());
            if o.id.needs_lookup() {
                let (pre, _) = check(None, None);
                if let Some(z) = pre.statement.as_ref().filter(|_| pre.verdict != Verdict::Fail) {
                    // block H: placement only (the chainwork is compared at T, by tip_claim)
                    let (x, c) = zapp_common::expect_at(&o.id, net, z.height, None);
                    expect = x;
                    extra.extend(c);
                    let (x, c) = zapp_common::tip_claim(&Identity { expect: o.expect_tip.clone(), ..o.id.clone() }, net, z.core_height,
                                                        &z.tip_hash, Some(&z.cum_work));
                    expect_tip = x;
                    extra.extend(c);
                }
            }
            let (mut rep, tz) = check(expect.as_deref(), expect_tip.as_deref());
            if extra.iter().any(|c| !c.0) { rep.verdict = Verdict::Fail; }
            rep.checks.splice(0..0, extra);
            for (ok, what) in &rep.checks { say(&format!("  [{}] {what}", if *ok { " ok " } else { "FAIL" })); }
            let z = match (&rep.verdict, &rep.statement) {
                (Verdict::Fail, _) | (_, None) => fail(rep.checks.iter().find(|c| !c.0).map(|c| c.1.clone()).unwrap_or_default()),
                (_, Some(z)) => z,
            };
            // the roots are for block H of a chain placed in yours: CURRENT, or BEHIND (block H stands while it stays in your chain)
            let placed = matches!(rep.verdict, Verdict::Current | Verdict::Behind(_));
            let shown = placed || (o.allow_demo && matches!(rep.verdict, Verdict::TipUnchecked | Verdict::FromGenesis(_) | Verdict::Demo));
            if machine && shown {
                if o.json {
                    let mut j = serde_json::json!({"verdict": rep.verdict.json(), "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(), "network": rep.network, "identity_checked": rep.identity_checked,
                                                       "height": z.height, "block_hash": z.block_hash_hex(), "leaves": z.leaves,
                                                       "roots": z.roots_hex(), "empty_root_encoding": "\"empty\" (32 zero bytes in the journal)",
                                                       "n_live": z.n_live, "runs": z.runs, "core_height": z.core_height, "image": image.to_lowercase(),
                                                       "image_source": rep.image_source,
                                                       // DEMO only because an image named is not a published one and --own-image was not given
                                                       "image_capped": rep.image_capped,
                                                       "image_label": (rep.image_source == Some(IMAGE_BUILTIN_UNPINNED)).then_some(UTREEXO_IMAGE_LABEL),
                                                       // the roots as a fact (engine/VERIFIER.md "Facts under a verdict"): ok ONLY under CURRENT
                                                       "statement": swiftsync_verify::FactStanding::of(true, rep.verdict, z.height).json(&format!("{}the utreexo roots at block {} {}",
                                                           swiftsync_verify::FactStanding::note(rep.verdict, z.height), z.height, z.block_hash_hex()))});
                    if let Some(t) = &tz {
                        // tip mode: the live-leaf count is not tracked (n_live null); the chain of steps is named instead
                        j["mode"] = "tip".into();
                        j["n_live"] = serde_json::Value::Null;
                        j["steps"] = t.steps.into();
                        j["from"] = t.from.into();
                        j["base_height"] = t.base_height.into();
                        j["base_image"] = base_image.to_lowercase().into();
                    }
                    println!("{j}");
                }
                if o.floresta {
                    if o.json { println!("---"); }
                    println!("{}", z.floresta_rust(&rep.network));
                }
            } else if machine && rep.verdict == Verdict::NotOnYourChain {
                say("  (no --json / --floresta output: the verdict is NOT ON YOUR CHAIN)");
            } else if machine {
                say(&format!("  (no --json / --floresta output: the verdict is {}; --allow-demo prints it anyway, marked \"{}\")", rep.verdict.name(), rep.verdict.json()));
            }
            let line = match &tz {
                None => format!("{} Utreexo accumulator (Floresta's) after block {} {} is leaves={} roots={} ({} live leaves; {} runs; core tip {})",
                                rep.network, z.height, z.block_hash_hex(), z.leaves, z.roots_hex().join(","), z.n_live, z.runs, z.core_height),
                Some(t) => format!("{} Utreexo accumulator (Floresta's) after block {} {} is leaves={} roots={} (tip mode: {} steps from the base at {}, the last from {}; core tip {})",
                                   rep.network, z.height, z.block_hash_hex(), z.leaves, z.roots_hex().join(","), t.steps, t.base_height, t.from, z.core_height),
            };
            // CURRENT / BEHIND / TIP UNCHECKED under a caller-named image come only with --own-image (29.11.2026)
            let caller = if rep.image_source == Some(IMAGE_CALLER) { " (under images you built yourself: --own-image)" } else { "" };
            let tok = rep.verdict.token();
            match rep.verdict {
                Verdict::Current => say(&format!("ZAPP_UTREEXO_{tok}: {line}{caller}")),
                Verdict::Behind(n) => say(&format!("ZAPP_UTREEXO_{tok}: {line}{caller} -- the core proof is {n} block(s) behind your tip: the roots for block {} stand while block {} stays in your chain", z.height, z.height)),
                Verdict::TipUnchecked => say(&format!("ZAPP_UTREEXO_{tok}: {line}{caller} -- but block H or the core tip was not placed at your tip (--expect H:hash@<your tip height>, --expect-tip T:hash@<your tip height>, --mempool or --bitcoin-cli; a bare h:hash names a block, not your tip height)")),
                Verdict::NotOnYourChain => say(&format!("ZAPP_UTREEXO_{tok}: {line} -- but block H or the core tip is NOT in your chain (a fork, privately mined blocks, or a source still syncing): do not start from these roots")),
                Verdict::FromGenesis(g) => say(&format!("ZAPP_UTREEXO_{tok}: {line}{caller} -- the core chain is PROVEN FROM GENESIS TO {g}, not yet at Core's minimum chainwork and the checkpoint, so not yet compared with your chain")),
                _ if rep.image_capped => say(&format!("ZAPP_UTREEXO_{tok}: {line} -- but {}", swiftsync_verify::CAPPED_REASON)),
                _ => say(&format!("ZAPP_UTREEXO_{tok}: {line} -- but {}", if rep.image_source != Some(IMAGE_BUILTIN_UNPINNED) { "the chain is not shown to be the network's (below minimum work or the checkpoint)" } else { "the utreexo image is the built-in one, not yet a pinned reproducible build (or the chain is not shown to be the network's)" })),
            }
            std::process::exit(rep.verdict.exit_code())
        }
        _ => usage("unknown command"),
    }
}
