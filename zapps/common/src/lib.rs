//! `zapp-common`: what every zAPP's CLI shares (docs/libzync/ZYNCAPPS.md §9), so each takes the same flags and means the
//! same by them. Not a zAPP and not part of the core verifier.
//!
//! **Chain identity.** A proof shows a valid chain; WHICH chain it is, is a block hash at a height, compared with a
//! source the user trusts. Every zAPP CLI takes the core verifier's three sources, with the core's meaning:
//!
//! - `--expect <height>:<hash>@<tip height>`: your block at that height (display order, as `getblockhash` prints it)
//!   and your tip's height (swiftsync_verify::TipClaim); a bare `--expect <height>:<hash>` names a block of your chain
//!   but not your tip height, so it gives at most TIP UNCHECKED (29.11.2026);
//! - `--mempool` (mempool.space: `/api/blocks/tip/height` and `/api/block-height/<height>`, signet `/signet/api`) or
//!   `--mempool-url <base>` (another esplora-compatible API): the tip height, and the block at the height the proof is about;
//! - `--bitcoin-cli "<command>"`: the user's own node (`getblockcount`, `getblockhash`, and `getblockheader` for its
//!   chainwork).
//!
//! **Freshness** (28.11.2026, engine/VERIFIER.md "Verdicts"). A proof alone cannot know it is stale, so a reader's
//! verdict on a valid chain says what its source said: CURRENT (the proof's tip is the source's tip), BEHIND n (in the
//! source's chain, n blocks below its tip), NOT ON YOUR CHAIN (not in it), TIP UNCHECKED (no source, or a bare
//! `--expect h:hash`, which names a block of your chain but not your tip height). [`tip_claim`] asks the lookup sources and returns their
//! answer in the TipClaim grammar (`<h>:<hash>@<tip>`, or `@<tip>` when their chain ends below the proof's tip), which the
//! zAPP's library, C ABI and WASM module judge exactly as a caller's own `expect` (swiftsync_verify::judge_tip).
//! [`check_core_tip`] judges a verified core state's tip (and compares the node's chainwork at the proven block, as the
//! core CLI); [`expect_for_core`] is [`tip_claim`] for a core state.
//!
//! **Placement** of a block below the tip (the hints and utreexo zAPPs' block H): [`Identity::resolve`] asks each source
//! given for the block at one height, requires them to agree, and returns the answer as a `<height>:<hash>` string,
//! checked as the block at that height (swiftsync_verify::identity_matches); [`expect_at`] is it for a zAPP. A source that
//! fails or disagrees is a FAIL check.
//!
//! CLIs only: no zAPP library, C ABI or WASM module depends on this crate (each zAPP's CLI is its own crate, `cli/`).
//! The core receipt check a zAPP resting on a core proof makes is `zapps/corecheck`.

use std::process::Command;
pub use swiftsync_verify::{judge_tip, TipClaim, TipStatus};
use swiftsync_verify::{merge_lookups, ChainState, Lookup};

#[cfg(all(feature = "regtest-test", not(debug_assertions)))]
compile_error!("zapp-common's `regtest-test` feature is for tests only: it never builds without debug assertions (a release build).");

/// The explorer API for `--mempool` (`given` empty: mempool.space's for the network) or `--mempool-url <base>`. A network
/// mempool.space does not serve (regtest, under a zAPP's tests-only `regtest-test` feature) has no default: asking
/// mainnet's API about another chain would compare its block with the wrong network's.
fn explorer_base(given: &str, network: &str) -> Result<String, String> {
    match (given.is_empty(), network) {
        (false, _) => Ok(given.trim_end_matches('/').to_string()),
        (true, "mainnet") => Ok("https://mempool.space/api".into()),
        (true, "signet") => Ok("https://mempool.space/signet/api".into()),
        (true, n) => Err(format!("--mempool: mempool.space serves no {n:?} chain: give --bitcoin-cli (your node) or --mempool-url")),
    }
}

/// curl's arguments before the URL: `-q` first (no ~/.curlrc: a config file could add a proxy, -k or another URL),
/// `-g` (no {}[] globbing in the URL), fail on HTTP errors, quiet, 30 s, https only (redirects too), and `--` so the URL
/// is never read as an option.
const CURL: [&str; 10] = ["-q", "-g", "-sf", "--max-time", "30", "--proto", "=https", "--proto-redir", "=https", "--"];

/// How long one `--bitcoin-cli` call may take before it is a failed check (a node that hangs must not hang the zAPP).
const NODE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(60);

/// The identity flags, for a zAPP's usage line. `--expect <height>:<hash>@<tip height>` states your tip height; a bare
/// `<height>:<hash>` names a block of your chain only, so it gives at most TIP UNCHECKED (29.11.2026).
pub const IDENTITY_USAGE: &str = "[--expect <height>:<hash>@<your tip height> | --expect <height>:<hash> (a block, no tip height: at most TIP UNCHECKED) | --expect @<tip height>] [--mempool | --mempool-url <base>] [--bitcoin-cli \"<command>\"]";

/// The chain-identity sources a CLI was given.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Identity {
    pub expect: Option<String>,
    /// `Some("")`: mempool.space for the network; `Some(base)`: that esplora-compatible API.
    pub mempool: Option<String>,
    pub bitcoin_cli: Option<String>,
}

/// What [`Identity::resolve`] found.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Resolved {
    /// `<height>:<hash>` for the zAPP to check against its proof: the given `--expect`, else the sources' answer.
    pub expect: Option<String>,
    /// One line per source asked; a source that failed or disagrees with another is `false`.
    pub checks: Vec<(bool, String)>,
    /// `--bitcoin-cli`: the node's chainwork at that block (display order hex, as `getblockheader` prints it).
    pub node_chainwork: Option<String>,
}

impl Identity {
    /// Takes `flag` if it is an identity flag, its value (if it has one) from `next`. `Ok(false)`: not one of them.
    pub fn take(&mut self, flag: &str, next: &mut dyn FnMut() -> Option<String>) -> Result<bool, String> {
        let mut val = || next().ok_or_else(|| format!("{flag} needs a value"));
        match flag {
            // each source once: a repeated flag would silently keep whichever came last
            "--expect" if self.expect.is_some() => return Err("--expect: give it once".into()),
            "--bitcoin-cli" if self.bitcoin_cli.is_some() => return Err("--bitcoin-cli: give it once".into()),
            "--expect" => self.expect = Some(val()?),
            // one explorer: --mempool and --mempool-url together would silently keep whichever came last
            "--mempool" | "--mempool-url" if self.mempool.is_some() => return Err("--mempool and --mempool-url: give one of them, once".into()),
            "--mempool" => self.mempool = Some(String::new()),
            // https only: the answer names the network's block, so it must come from the server asked, unaltered
            "--mempool-url" => {
                let u = val()?;
                if !u.starts_with("https://") { return Err(format!("--mempool-url {u:?}: an https:// URL")); }
                self.mempool = Some(u)
            }
            "--bitcoin-cli" => self.bitcoin_cli = Some(val()?),
            _ => return Ok(false),
        }
        Ok(true)
    }

    /// No source given: the verdict says the chain identity was NOT checked.
    pub fn is_empty(&self) -> bool {
        self.expect.is_none() && self.mempool.is_none() && self.bitcoin_cli.is_none()
    }

    /// A source that needs the proof's height before it can be asked (all but `--expect`).
    pub fn needs_lookup(&self) -> bool {
        self.mempool.is_some() || self.bitcoin_cli.is_some()
    }

    /// Asks every source given for the block at `height` of `network` ("mainnet" / "signet"; "regtest" under the tests-only
    /// `regtest-test` feature, where `--mempool` has no default API and `--bitcoin-cli "bitcoin-cli -regtest ..."` is the
    /// source). Nothing here asks a node `gettxout`; a lookup that does must pass `include_mempool=false`, or after a reorg
    /// a coin the active chain holds unspent reads as spent by the disconnected branch's pooled transaction
    /// (scripts/zapp-regtest/README.md).
    pub fn resolve(&self, network: &str, height: u32) -> Resolved {
        let mut r = Resolved::default();
        // (what said it, the height it is about, the hash)
        let mut answers: Vec<(String, u32, String)> = Vec::new();
        if let Some(e) = &self.expect {
            match expect_block(e) {
                Some((h, x)) => answers.push(("--expect".into(), h, x)),
                None => r.checks.push((false, format!("--expect {e:?}: want <height>:<64 hex digits>[@<tip height>]"))),
            }
        }
        let base = self.mempool.as_deref().map(|b| explorer_base(b, network));
        if let Some(Err(e)) = &base {
            r.checks.push((false, format!("{e}: chain identity not checked")));
        }
        if let Some(Ok(base)) = base {
            let url = format!("{base}/block-height/{height}");
            // `--` ends curl's options (a base starting with '-' is a URL, not a flag); https only, redirects included
            match Command::new("curl").args(CURL).arg(&url).output() {
                Ok(o) if o.status.success() => {
                    let got = String::from_utf8_lossy(&o.stdout).trim().to_lowercase();
                    if is_hash(&got) {
                        r.checks.push((true, format!("{url} says block {height} is {got}")));
                        answers.push((url, height, got));
                    } else {
                        r.checks.push((false, format!("{url}: not a block hash ({:?}): chain identity not checked", got.chars().take(80).collect::<String>())));
                    }
                }
                Ok(o) => r.checks.push((false, format!("{url}: request failed ({}): chain identity not checked", o.status))),
                Err(e) => r.checks.push((false, format!("curl {url}: {e}"))),
            }
        }
        if let Some(cmd) = &self.bitcoin_cli {
            match node(cmd, &["getblockhash", &height.to_string()]) {
                Ok(hash) if is_hash(&hash.to_lowercase()) => {
                    let hash = hash.to_lowercase();
                    r.checks.push((true, format!("your node's block {height} is {hash}")));
                    // the node's chainwork is compared with the proven one; a node that cannot say is a FAIL, not a
                    // silently skipped comparison. Any hex up to 64 digits, as getblockheader prints it, padded to 64.
                    match node(cmd, &["getblockheader", &hash]) {
                        Err(e) => r.checks.push((false, format!("your node's getblockheader {hash} failed ({e}): the proven chainwork is not compared"))),
                        Ok(j) => match serde_json::from_str::<serde_json::Value>(&j).ok().and_then(|v| v["chainwork"].as_str().map(str::to_string))
                            .filter(|w| !w.is_empty() && w.len() <= 64 && w.bytes().all(|b| b.is_ascii_hexdigit())) {
                            Some(w) => r.node_chainwork = Some(format!("{:0>64}", w.to_lowercase())),
                            None => r.checks.push((false, format!("your node's getblockheader {hash} has no chainwork: the proven chainwork is not compared"))),
                        },
                    }
                    answers.push(("your node".into(), height, hash));
                }
                Ok(other) => r.checks.push((false, format!("your node's chain: getblockhash {height} gave {other:?}"))),
                Err(e) => r.checks.push((false, format!("your node's chain ({e})"))),
            }
        }
        // Every answer about the same block must name the same hash; --expect at another height than the lookups'
        // would leave one of them unchecked, so it is refused rather than half used.
        // Sources that disagree give NO answer: returning the first one's would let a caller that uses only `expect`
        // (expect_for_core, expect_at) check against a hash another source contradicts.
        if let Some((s0, h0, x0)) = answers.first().cloned() {
            let mut agree = true;
            for (s, h, x) in answers.iter().skip(1) {
                if *h != h0 {
                    r.checks.push((false, format!("{s0} is about block {h0}, {s} about block {h}: give sources about the same block")));
                    agree = false;
                } else if *x != x0 {
                    r.checks.push((false, format!("{s} says block {h} is {x}, {s0} says {x0}: the sources disagree")));
                    agree = false;
                }
            }
            if agree {
                r.expect = Some(format!("{h0}:{x0}"));
            }
        }
        r
    }
}

/// The network's tip height from the sources that can give one (`--bitcoin-cli`: `getblockcount`; `--mempool`:
/// `/blocks/tip/height`), for a recency check (`--max-age`). Every source asked must answer and agree; `--expect` gives
/// no tip height. Err: none given, one failed, or they disagree.
pub fn tip_height(id: &Identity, network: &str) -> Result<(u32, Vec<String>), String> {
    let mut got: Vec<(String, u32)> = Vec::new();
    if let Some(base) = &id.mempool {
        let base = explorer_base(base, network)?;
        let url = format!("{base}/blocks/tip/height");
        let o = Command::new("curl").args(CURL).arg(&url).output().map_err(|e| format!("curl {url}: {e}"))?;
        let t = String::from_utf8_lossy(&o.stdout).trim().to_string();
        let h = t.parse::<u32>().ok().filter(|_| o.status.success()).ok_or_else(|| format!("{url}: no tip height ({:?})", t.chars().take(40).collect::<String>()))?;
        got.push((url, h));
    }
    if let Some(cmd) = &id.bitcoin_cli {
        let t = node(cmd, &["getblockcount"])?;
        got.push(("your node".into(), t.parse().map_err(|_| format!("your node's getblockcount gave {t:?}"))?));
    }
    let (s0, h0) = got.first().cloned().ok_or("a recency check needs the network's tip: give --mempool, --mempool-url or --bitcoin-cli")?;
    if let Some((s, h)) = got.iter().find(|(_, h)| *h != h0) {
        // a tip one source has seen and another not yet is a real race, but the check cannot pick one
        return Err(format!("{s} says the tip is {h}, {s0} says {h0}: ask again, or use one source"));
    }
    Ok((h0, got.into_iter().map(|(s, h)| format!("{s}: the network's tip is block {h}")).collect()))
}

/// The tip check of a zAPP resting on a verified core state: the source lines (a false one is FAIL), and the tip's status
/// with its line ([`swiftsync_verify::judge_tip`]; its `ok` is false for NOT ON YOUR CHAIN). A reader takes its other
/// checks' FAIL with the source lines, then adds the tip line, and gives `Verdict::judge(failed, demo, &status)`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TipCheck {
    pub sources: Vec<(bool, String)>,
    pub status: TipStatus,
    pub line: (bool, String),
}

/// Chain identity and freshness for a zAPP resting on a verified CORE state `cs`, as the core CLI checks it: the sources'
/// claim ([`tip_claim`]: the lookups' tip height and block at the proof's height, `--bitcoin-cli` also the node's
/// chainwork at the proven block) judged against the proven tip. No source given: no source lines, TIP UNCHECKED.
pub fn check_core_tip(id: &Identity, network: &str, cs: &ChainState) -> TipCheck {
    let (claim, sources) = tip_claim(id, network, cs.height, &cs.tip_hash, Some(&cs.cum_work));
    // a source that failed gives no claim: the tip is then not placed, and the failed source line makes it FAIL
    let (status, line) = judge_tip(cs.height, &cs.tip_hash, claim.as_deref());
    TipCheck { sources, status, line }
}

/// For a zAPP whose own check judges a core tip against an `expect` string (as its C ABI and WASM take it): the sources'
/// claim about block `cs.height` ([`tip_claim`]; the given `--expect` unchanged when there is no lookup source), and the
/// source lines to add to its checks.
pub fn expect_for_core(id: &Identity, network: &str, cs: &ChainState) -> (Option<String>, Vec<(bool, String)>) {
    tip_claim(id, network, cs.height, &cs.tip_hash, Some(&cs.cum_work))
}

/// The lookup sources' claim about a proof's tip `tip` (internal order) at `height`, in swiftsync_verify::TipClaim's
/// grammar, and one line per source asked: each source's tip height, and (when its chain reaches `height`) its block
/// there; `work`: the proof's chainwork at its tip (little-endian), which `--bitcoin-cli`'s chainwork at the proven
/// block must equal (another block's chainwork says nothing about this one, so it is compared only when the block is the
/// proof's). No lookup source: the given `--expect` unchanged (a caller's own claim). Sources that disagree, or one that
/// fails: no claim and a false line. `--expect` beside a lookup pins the block at the proof's height: it must name the
/// lookups' block there.
pub fn tip_claim(id: &Identity, network: &str, height: u32, tip: &[u8; 32], work: Option<&[u8; 32]>) -> (Option<String>, Vec<(bool, String)>) {
    if !id.needs_lookup() {
        return (id.expect.clone(), Vec::new());
    }
    let shown = display_hex(tip);
    let mut checks: Vec<(bool, String)> = Vec::new();
    let mut lookups: Vec<Lookup> = Vec::new();
    let mut ok = true;
    if let Some(given) = &id.mempool {
        match explorer_base(given, network) {
            Err(e) => { checks.push((false, format!("{e}: chain identity not checked"))); ok = false }
            Ok(base) => match explorer_lookup(&base, height) {
                Ok(l) => {
                    checks.push((true, match &l.at_height {
                        Some(x) => format!("{base}: the tip is block {}; block {height} is {x}", l.tip),
                        None => format!("{base}: the tip is block {}: no block {height}", l.tip),
                    }));
                    lookups.push(l);
                }
                Err(e) => { checks.push((false, format!("{e}: chain identity not checked"))); ok = false }
            },
        }
    }
    if let Some(cmd) = &id.bitcoin_cli {
        match node_lookup(cmd, height) {
            Err(e) => { checks.push((false, format!("your node's chain ({e})"))); ok = false }
            Ok((l, chainwork)) => {
                checks.push((true, match &l.at_height {
                    Some(x) => format!("your node's tip is block {}; its block {height} is {x}", l.tip),
                    None => format!("your node's tip is block {}: it has no block {height}", l.tip),
                }));
                if l.at_height.as_deref() == Some(shown.as_str()) {
                    match (chainwork, work) {
                        (Err(e), _) => { checks.push((false, e)); ok = false }
                        (Ok(w), Some(pw)) => {
                            let pw = display_hex(pw);
                            if w != pw { ok = false }
                            checks.push((w == pw, format!("your node's chainwork at block {height} equals the proven chainwork {pw} (node: {w})")));
                        }
                        (Ok(_), None) => {}
                    }
                }
                lookups.push(l);
            }
        }
    }
    if !ok {
        return (None, checks);
    }
    let claim = match merge_lookups(height, &lookups) {
        Ok(c) => c,
        Err(e) => { checks.push((false, e)); return (None, checks) }
    };
    if let Some(e) = &id.expect {
        let agrees = matches!((expect_block(e), &claim), (Some((h, x)), TipClaim::InChain { height: ch, hash, .. }) if h == *ch && x == *hash);
        checks.push((agrees, format!("--expect {e}: {}", if agrees { "the block your other source names" }
            else { "not the block your other source names at the proof's height (give --expect <proof height>:<hash>, or one source)" })));
        if !agrees {
            return (None, checks);
        }
    }
    (Some(claim.to_string()), checks)
}

/// An explorer's tip height and, when its chain reaches `height`, its block there.
fn explorer_lookup(base: &str, height: u32) -> Result<Lookup, String> {
    let get = |url: String| -> Result<String, String> {
        match Command::new("curl").args(CURL).arg(&url).output() {
            Ok(o) if o.status.success() => Ok(String::from_utf8_lossy(&o.stdout).trim().to_lowercase()),
            Ok(o) => Err(format!("{url}: request failed ({})", o.status)),
            Err(e) => Err(format!("curl {url}: {e}")),
        }
    };
    let t = get(format!("{base}/blocks/tip/height"))?;
    let tip: u32 = t.parse().map_err(|_| format!("{base}/blocks/tip/height: no tip height ({:?})", t.chars().take(40).collect::<String>()))?;
    if tip < height {
        return Ok(Lookup { source: base.to_string(), tip, at_height: None });
    }
    let x = get(format!("{base}/block-height/{height}"))?;
    if !is_hash(&x) {
        return Err(format!("{base}/block-height/{height}: not a block hash ({:?})", x.chars().take(80).collect::<String>()));
    }
    Ok(Lookup { source: base.to_string(), tip, at_height: Some(x) })
}

/// A node's tip height and, when its chain reaches `height`, its block there, with that block's chainwork (Err: the
/// node could not say; a FAIL line when the block is the proof's).
fn node_lookup(cmd: &str, height: u32) -> Result<(Lookup, Result<String, String>), String> {
    let t = node(cmd, &["getblockcount"])?;
    let tip: u32 = t.parse().map_err(|_| format!("getblockcount gave {t:?}"))?;
    if tip < height {
        return Ok((Lookup { source: "your node".into(), tip, at_height: None }, Err("no block".into())));
    }
    let hash = node(cmd, &["getblockhash", &height.to_string()])?.to_lowercase();
    if !is_hash(&hash) {
        return Err(format!("getblockhash {height} gave {hash:?}"));
    }
    let work = match node(cmd, &["getblockheader", &hash]) {
        Err(e) => Err(format!("your node's getblockheader {hash} failed ({e}): the proven chainwork is not compared")),
        Ok(j) => serde_json::from_str::<serde_json::Value>(&j).ok().and_then(|v| v["chainwork"].as_str().map(str::to_string))
            .filter(|w| !w.is_empty() && w.len() <= 64 && w.bytes().all(|b| b.is_ascii_hexdigit()))
            .map(|w| format!("{:0>64}", w.to_lowercase()))
            .ok_or_else(|| format!("your node's getblockheader {hash} has no chainwork: the proven chainwork is not compared")),
    };
    Ok((Lookup { source: "your node".into(), tip, at_height: Some(hash) }, work))
}

/// For a zAPP that PLACES a block at `height` below its tip (not the tip itself: that is [`tip_claim`]) with an `expect`
/// string: the sources' answer as that string (the given `--expect` unchanged when there is no other source), and the source lines to add to its checks.
/// `work`: the proof's chainwork at that block (little-endian, as the journals hold it), when the proof gives one; with
/// `--bitcoin-cli` the node's chainwork there must equal it, as [`check_core_tip`] requires of a core tip.
pub fn expect_at(id: &Identity, network: &str, height: u32, work: Option<&[u8; 32]>) -> (Option<String>, Vec<(bool, String)>) {
    if !id.needs_lookup() {
        return (id.expect.clone(), Vec::new());
    }
    let r = id.resolve(network, height);
    let mut checks = r.checks;
    if let (Some(w), Some(work)) = (&r.node_chainwork, work) {
        let pw = display_hex(work);
        checks.push((*w == pw, format!("your node's chainwork at block {height} equals the proven chainwork {pw} (node: {w})")));
    }
    (r.expect, checks)
}

/// The block a caller's `--expect` names, in either form that names one: `<height>:<hash>` or `<height>:<hash>@<tip
/// height>` (beside a lookup source the lookups give the tip height; the block must be theirs).
fn expect_block(e: &str) -> Option<(u32, String)> {
    match TipClaim::parse(e)? {
        TipClaim::Tip { height, hash } | TipClaim::InChain { height, hash, .. } => Some((height, hash)),
        TipClaim::Ends { .. } => None,
    }
}

/// A hash in display order (as `getblockhash` prints it), from internal byte order.
pub fn display_hex(h: &[u8; 32]) -> String {
    h.iter().rev().map(|b| format!("{b:02x}")).collect()
}

fn is_hash(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
}

/// One `bitcoin-cli` call: `cmd` is the command line (program and its own flags), `extra` the RPC and its arguments.
fn node(cmd: &str, extra: &[&str]) -> Result<String, String> {
    node_within(cmd, extra, NODE_TIMEOUT)
}

/// [`node`] with its time limit: past it the call is killed and is an error. Its output is read on threads of their own,
/// which are left behind on a timeout (a grandchild the command started may keep the pipes open; the zAPP does not wait).
fn node_within(cmd: &str, extra: &[&str], limit: std::time::Duration) -> Result<String, String> {
    use std::io::Read;
    use std::process::Stdio;
    let mut parts = cmd.split_whitespace();
    let prog = parts.next().ok_or("empty --bitcoin-cli")?;
    let mut child = Command::new(prog).args(parts).args(extra).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().map_err(|e| format!("{prog}: {e}"))?;
    let reader = |mut p: Box<dyn Read + Send>| std::thread::spawn(move || { let mut v = Vec::new(); let _ = p.read_to_end(&mut v); v });
    let (o, e) = (reader(Box::new(child.stdout.take().unwrap())), reader(Box::new(child.stderr.take().unwrap())));
    let start = std::time::Instant::now();
    let status = loop {
        match child.try_wait().map_err(|e| format!("{prog}: {e}"))? {
            Some(s) => break s,
            None if start.elapsed() >= limit => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("{cmd} {}: no answer within {} s", extra.join(" "), limit.as_secs()));
            }
            None => std::thread::sleep(std::time::Duration::from_millis(20)),
        }
    };
    let out = std::process::Output { status, stdout: o.join().unwrap_or_default(), stderr: e.join().unwrap_or_default() };
    if !out.status.success() {
        // {:?}: the node's stderr escaped, so it cannot forge a line of this tool's own output
        return Err(format!("{cmd} {}: {:?}", extra.join(" "), String::from_utf8_lossy(&out.stderr).trim()));
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";

    /// A node that does not answer is a failed call within the limit, not a hang (review 11-16).
    #[test]
    fn a_hanging_node_times_out() {
        let t = std::time::Instant::now();
        let e = node_within("sleep", &["30"], std::time::Duration::from_millis(300)).unwrap_err();
        assert!(e.contains("no answer within") && t.elapsed() < std::time::Duration::from_secs(5), "{e} after {:?}", t.elapsed());
        assert_eq!(node_within("echo", &["hi"], std::time::Duration::from_secs(5)).unwrap(), "hi");
        assert!(node_within("false", &[], std::time::Duration::from_secs(5)).is_err());
    }

    fn take_all(args: &[&str]) -> Result<Identity, String> {
        let mut id = Identity::default();
        let mut it = args.iter().map(|s| s.to_string());
        while let Some(f) = it.next() {
            if !id.take(&f, &mut || it.next())? { return Err(format!("not an identity flag: {f}")); }
        }
        Ok(id)
    }

    #[test]
    fn one_explorer_only() {
        assert!(take_all(&["--mempool", "--mempool-url", "https://x"]).unwrap_err().contains("give one"));
        assert!(take_all(&["--mempool-url", "https://x", "--mempool"]).is_err());
        assert!(take_all(&["--mempool", "--mempool"]).is_err());
        // review 11-16: --expect and --bitcoin-cli once each, as the explorer
        assert!(take_all(&["--expect", "1:a", "--expect", "2:b"]).unwrap_err().contains("once"));
        assert!(take_all(&["--bitcoin-cli", "a", "--bitcoin-cli", "b"]).unwrap_err().contains("once"));
        assert_eq!(take_all(&["--mempool-url", "https://x"]).unwrap().mempool.as_deref(), Some("https://x"));
    }

    #[test]
    fn flags_parse_as_the_core_cli_does() {
        let id = take_all(&["--expect", &format!("200:{H200}"), "--mempool", "--bitcoin-cli", "bitcoin-cli -signet"]).unwrap();
        assert_eq!(id.expect.as_deref(), Some(format!("200:{H200}").as_str()));
        assert_eq!(id.mempool.as_deref(), Some(""));
        assert_eq!(id.bitcoin_cli.as_deref(), Some("bitcoin-cli -signet"));
        assert_eq!(take_all(&["--mempool-url", "https://x/api"]).unwrap().mempool.as_deref(), Some("https://x/api"));
        assert!(take_all(&["--mempool-url", "http://x/api"]).is_err(), "not https");
        assert!(take_all(&["--mempool-url", "-K/etc/passwd"]).is_err(), "an option, not a URL");
        assert!(take_all(&["--expect"]).is_err(), "a flag without its value");
        assert!(Identity::default().is_empty() && !Identity::default().needs_lookup());
        let mut id = Identity::default();
        assert_eq!(id.take("--image", &mut || None), Ok(false));
    }

    #[test]
    fn expect_alone_is_passed_through() {
        let id = take_all(&["--expect", &format!("200:{H200}")]).unwrap();
        let r = id.resolve("mainnet", 200);
        assert_eq!(r.expect.as_deref(), Some(format!("200:{}", H200).as_str()));
        assert!(r.checks.is_empty());
        let r = take_all(&["--expect", "200:xyz"]).unwrap().resolve("mainnet", 200);
        assert_eq!((r.expect, r.checks.len(), r.checks[0].0), (None, 1, false));
    }

    /// A fake node (a shell script) answers getblockhash / getblockheader; a disagreeing --expect is refused.
    #[test]
    fn node_answers_and_disagreement() {
        let d = std::env::temp_dir().join(format!("zapp-common-test-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let cli = d.join("cli");
        std::fs::write(&cli, format!("#!/bin/sh\ncase \"$1\" in getblockhash) echo {H200};; getblockheader) echo '{{\"chainwork\": \"00000000000000000000000000000000000000000000000000000000000000ab\"}}';; esac\n")).unwrap();
        #[cfg(unix)]
        { use std::os::unix::fs::PermissionsExt; std::fs::set_permissions(&cli, std::fs::Permissions::from_mode(0o755)).unwrap(); }
        // each fake node runs as `sh <file>`, never exec'd itself: tests run on parallel threads, and a file another
        // thread's fork still holds open for writing cannot be exec'd (ETXTBSY, "Text file busy": a flaky FAIL)
        let c = &format!("sh {}", cli.to_str().unwrap());
        let r = take_all(&["--bitcoin-cli", c]).unwrap().resolve("mainnet", 200);
        assert_eq!(r.expect.as_deref(), Some(format!("200:{H200}").as_str()));
        assert_eq!(r.node_chainwork.as_deref(), Some("00000000000000000000000000000000000000000000000000000000000000ab"));
        assert!(r.checks.iter().all(|c| c.0), "{:?}", r.checks);
        let other = format!("200:{}1", &H200[..63]);
        let r = take_all(&["--bitcoin-cli", c, "--expect", &other]).unwrap().resolve("mainnet", 200);
        assert!(r.checks.iter().any(|c| !c.0 && c.1.contains("disagree")), "{:?}", r.checks);
        assert!(r.expect.is_none(), "disagreeing sources give no answer");
        let r = take_all(&["--bitcoin-cli", c, "--expect", &format!("199:{H200}")]).unwrap().resolve("mainnet", 200);
        assert!(r.checks.iter().any(|c| !c.0 && c.1.contains("same block")), "{:?}", r.checks);
        // --expect with a tip height names the same block beside a lookup (29.11.2026: the form that states the tip)
        let r = take_all(&["--bitcoin-cli", c, "--expect", &format!("200:{H200}@205")]).unwrap().resolve("mainnet", 200);
        assert!(r.checks.iter().all(|c| c.0) && r.expect.as_deref() == Some(format!("200:{H200}").as_str()), "{:?}", r.checks);
        // a node whose getblockheader has no chainwork, or fails: a FAIL line, never a silent skip
        let cli2 = d.join("cli2");
        std::fs::write(&cli2, format!("#!/bin/sh\ncase \"$1\" in getblockhash) echo {H200};; getblockheader) echo '{{}}';; esac\n")).unwrap();
        let cli3 = d.join("cli3");
        std::fs::write(&cli3, format!("#!/bin/sh\ncase \"$1\" in getblockhash) echo {H200};; *) exit 1;; esac\n")).unwrap();
        #[cfg(unix)]
        for f in [&cli2, &cli3] { use std::os::unix::fs::PermissionsExt; std::fs::set_permissions(f, std::fs::Permissions::from_mode(0o755)).unwrap(); }
        for (f, want) in [(&cli2, "no chainwork"), (&cli3, "failed")] {
            let r = take_all(&["--bitcoin-cli", &format!("sh {}", f.to_str().unwrap())]).unwrap().resolve("mainnet", 200);
            assert!(r.node_chainwork.is_none() && r.checks.iter().any(|c| !c.0 && c.1.contains(want)), "{:?}", r.checks);
        }
        let r = take_all(&["--bitcoin-cli", "/nonexistent/cli"]).unwrap().resolve("mainnet", 200);
        assert!(r.expect.is_none() && r.checks.iter().any(|c| !c.0));
        std::fs::remove_dir_all(&d).unwrap();
    }


    /// A short chainwork is padded as getblockheader's number; a malformed one is a FAIL; expect_at compares the
    /// node's chainwork with the proof's when the proof gives one, and not when it does not.
    #[test]
    fn node_chainwork_and_expect_at() {
        let d = std::env::temp_dir().join(format!("zapp-common-test-cw-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let mk = |name: &str, hdr: &str| -> String {
            let p = d.join(name);
            std::fs::write(&p, format!("#!/bin/sh\ncase \"$1\" in getblockhash) echo {H200};; getblockheader) {hdr};; esac\n")).unwrap();
            #[cfg(unix)]
            { use std::os::unix::fs::PermissionsExt; std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o755)).unwrap(); }
            format!("sh {}", p.to_str().unwrap()) // run by sh, not exec'd: see node_answers_and_disagreement
        };
        let c = mk("short", "echo '{\"chainwork\": \"00ab\"}'");
        let r = take_all(&["--bitcoin-cli", &c]).unwrap().resolve("mainnet", 200);
        assert_eq!(r.node_chainwork.as_deref(), Some(format!("{:0>64}", "ab").as_str()));
        for (name, hdr) in [("junk", "echo 'not json'"), ("badwork", "echo '{\"chainwork\": \"zz\"}'")] {
            let r = take_all(&["--bitcoin-cli", &mk(name, hdr)]).unwrap().resolve("mainnet", 200);
            assert!(r.node_chainwork.is_none() && r.checks.iter().any(|c| !c.0 && c.1.contains("chainwork")), "{name}: {:?}", r.checks);
        }
        let id = take_all(&["--bitcoin-cli", &c]).unwrap();
        let mut w = [0u8; 32];
        w[0] = 0xab;
        let (x, ch) = expect_at(&id, "mainnet", 200, Some(&w));
        assert_eq!(x.as_deref(), Some(format!("200:{H200}").as_str()));
        assert!(ch.iter().all(|c| c.0) && ch.iter().any(|c| c.1.contains("proven chainwork")), "{ch:?}");
        w[0] = 0xac;
        assert!(expect_at(&id, "mainnet", 200, Some(&w)).1.iter().any(|c| !c.0));
        assert!(expect_at(&id, "mainnet", 200, None).1.iter().all(|c| c.0));
        std::fs::remove_dir_all(&d).unwrap();
    }

    /// Against the engine chain's real mainnet 1..200 proof's state (verified by the core verifier): its tip expected holds,
    /// another height does not, no source gives no check.
    #[test]
    fn core_tip_against_a_real_state() {
        use swiftsync_verify::{verify, Image, Inputs};
        let rd = |f: &str| std::fs::read(format!("{}/../../swiftsync-verify/vectors/{f}", env!("CARGO_MANIFEST_DIR"))).unwrap();
        let id = String::from_utf8(rd("mainnet_1_200_engine.image_id")).unwrap();
        let img = Image::by_network("mainnet").unwrap().with_method_id(id.trim()).unwrap().with_engine_key_unchecked(rd("mainnet_1_200_engine.vk"));
        let cs = verify(&Inputs { receipt: &rd("mainnet_1_200_engine.hze"), image: img, anchor: None, now: 1_800_000_000 }).state.unwrap();
        let id = Identity { expect: Some(format!("200:{H200}")), ..Default::default() };
        // a bare h:hash names a block of the caller's chain, not its tip height (29.11.2026): never CURRENT
        assert_eq!(check_core_tip(&id, "mainnet", &cs).status, TipStatus::Unchecked);
        let t = check_core_tip(&id, "mainnet", &cs);
        assert!(t.line.0 && t.line.1.contains("@<your tip height>"), "{t:?}");
        let cur = Identity { expect: Some(format!("200:{H200}@200")), ..Default::default() };
        assert_eq!(check_core_tip(&cur, "mainnet", &cs).status, TipStatus::Current);
        let behind = Identity { expect: Some(format!("200:{H200}@212")), ..Default::default() };
        assert_eq!(check_core_tip(&behind, "mainnet", &cs).status, TipStatus::Behind(12));
        assert_eq!(check_core_tip(&Identity { expect: Some(format!("199:{H200}")), ..Default::default() }, "mainnet", &cs).status, TipStatus::Unchecked,
                   "a bare block below the proof's tip cannot place it");
        assert_eq!(check_core_tip(&Identity { expect: Some(format!("200:{}1", &H200[..63])), ..Default::default() }, "mainnet", &cs).status, TipStatus::NotOnYourChain);
        let none = check_core_tip(&Identity::default(), "mainnet", &cs);
        assert!(none.sources.is_empty() && none.status == TipStatus::Unchecked && none.line.1.starts_with("TIP UNCHECKED"), "{none:?}");
        assert_eq!(expect_for_core(&id, "mainnet", &cs), (id.expect.clone(), Vec::new()));
        assert_eq!(expect_at(&id, "mainnet", 7, None), (id.expect.clone(), Vec::new()));
        // block 200's chainwork: 201 blocks of difficulty 1, 0x100010001 each
        assert_eq!(display_hex(&cs.cum_work), format!("{:064x}", 201u128 * 0x1_0001_0001));
    }

    /// No explorer default for a network mempool.space does not serve: a FAIL line (resolve), an error (tip_height),
    /// never mainnet's API asked about another chain. mainnet / signet and a given base are unchanged.
    #[test]
    fn no_explorer_default_for_regtest() {
        assert_eq!(explorer_base("", "mainnet").unwrap(), "https://mempool.space/api");
        assert_eq!(explorer_base("", "signet").unwrap(), "https://mempool.space/signet/api");
        assert_eq!(explorer_base("https://x/api/", "regtest").unwrap(), "https://x/api");
        let id = take_all(&["--mempool"]).unwrap();
        let r = id.resolve("regtest", 112);
        assert!(r.expect.is_none() && r.checks.len() == 1 && !r.checks[0].0 && r.checks[0].1.contains("serves no \"regtest\""), "{:?}", r.checks);
        assert!(tip_height(&id, "regtest").unwrap_err().contains("serves no"));
    }

    /// A regtest node after the harness's reorg (scripts/zapp-regtest: b 113 the active tip, a 112 disconnected), as
    /// `bitcoin-cli -regtest` answers: getblockhash 112 names b's block, so a's tip expected disagrees. The hashes are
    /// Core's (scripts/zapp-regtest/oracle/snap_a112.json, blocks_b.json); this crate is on branches without that
    /// directory, so they are written here and each zAPP's test-regtest.sh reads them from the oracle.
    #[test]
    fn regtest_node_names_the_active_chain() {
        const A112: &str = "67c1d2e718067bba4ffd07a10f2ce27f5e6b55702eb2c766fafbf36db6160574";
        const B112: &str = "4395baa44c0364ae2f6f415e439b4ce82a5d9e77cb9ad80bdf51eebb2406ce16";
        let d = std::env::temp_dir().join(format!("zapp-common-test-rt-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let cli = d.join("cli");
        std::fs::write(&cli, format!("#!/bin/sh\ncase \"$1\" in -regtest) shift;; esac\ncase \"$1\" in getblockhash) echo {B112};; \
            getblockheader) echo '{{\"chainwork\": \"00000000000000000000000000000000000000000000000000000000000000e3\"}}';; esac\n")).unwrap();
        let c = format!("sh {} -regtest", cli.to_str().unwrap());
        let r = take_all(&["--bitcoin-cli", &c]).unwrap().resolve("regtest", 112);
        assert_eq!(r.expect.as_deref(), Some(format!("112:{B112}").as_str()), "{:?}", r.checks);
        let r = take_all(&["--bitcoin-cli", &c, "--expect", &format!("112:{A112}")]).unwrap().resolve("regtest", 112);
        assert!(r.expect.is_none() && r.checks.iter().any(|c| !c.0 && c.1.contains("disagree")), "{:?}", r.checks);
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn display_order() {
        let mut h = [0u8; 32];
        h[0] = 0xab;
        assert!(display_hex(&h).ends_with("ab") && display_hex(&h).starts_with("00"));
    }
}
