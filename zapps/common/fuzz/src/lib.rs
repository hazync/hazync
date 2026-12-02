//! zapps/common's fuzz property (docs/libzync/ZAPP_TESTING.md §3.4, §5: "fuzz the --expect parser"); the stable corpus
//! replay (tests/replay.rs) runs the same code. A property that fails panics.
//!
//! `identity`: NUL-separated CLI arguments taken by `Identity::take` as a zAPP CLI takes them; each identity source is
//! given at most once and `--mempool-url` is https. With `--expect` as the only source (the others ask the network or
//! run a command, so they are never resolved here), `check_core_tip` against the engine chain's real 1..200 proof is
//! CURRENT or BEHIND only for an `--expect` naming block 200 (canonical decimal) by its hash (any case), CURRENT for exactly
//! that, and `expect_for_core` returns the `--expect` given, unchanged.

use std::sync::OnceLock;
use swiftsync_verify::{ChainState, Image, Inputs, Verdict};
use zapp_common::Identity;

pub const RCPT: &[u8] = include_bytes!("../../../../swiftsync-verify/vectors/mainnet_1_200_engine.hze");
const VK: &[u8] = include_bytes!("../../../../swiftsync-verify/vectors/mainnet_1_200_engine.vk");
const ID: &str = include_str!("../../../../swiftsync-verify/vectors/mainnet_1_200_engine.image_id");
pub const TIP_200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";

pub fn state() -> &'static ChainState {
    static S: OnceLock<ChainState> = OnceLock::new();
    S.get_or_init(|| {
        let image = Image::by_network("mainnet").unwrap().with_method_id(ID.trim()).unwrap().with_engine_key_unchecked(VK.to_vec());
        let r = swiftsync_verify::verify(&Inputs { receipt: RCPT, image, anchor: None, now: 1_800_000_000 });
        assert_eq!(r.verdict, Verdict::FromGenesis(200));
        r.state.unwrap()
    })
}

/// Whether `e` names block 200 by its hash: the height exactly "200" (canonical decimal: "+200" and "0200" are refused,
/// as parse_expect refuses them), the hash the tip's in any case. Anything else must not match.
fn names_block_200(e: &str) -> bool {
    let Some((h, x)) = e.trim().split_once(':') else { return false };
    h == "200" && x.to_lowercase() == TIP_200
}

pub fn identity(data: &[u8]) {
    let Ok(s) = std::str::from_utf8(data) else { return };
    let args: Vec<&str> = s.split('\0').collect();
    let mut id = Identity::default();
    let mut i = 0;
    let mut seen: Vec<String> = Vec::new();
    while i < args.len() {
        let flag = args[i];
        i += 1;
        let mut next = || { let v = args.get(i).map(|x| x.to_string()); if v.is_some() { i += 1; } v };
        match id.take(flag, &mut next) {
            Err(_) => return,
            Ok(true) => seen.push(if flag == "--mempool-url" { "--mempool".into() } else { flag.into() }),
            Ok(false) => {}
        }
    }
    for f in ["--expect", "--mempool", "--bitcoin-cli"] {
        assert!(seen.iter().filter(|x| *x == f).count() <= 1, "TAKE: {f} taken twice: {args:?}");
    }
    if let Some(u) = id.mempool.as_ref().filter(|u| !u.is_empty()) { assert!(u.starts_with("https://"), "TAKE: --mempool-url {u:?}"); }
    if id.needs_lookup() { return; }
    let cs = state();
    let t = zapp_common::check_core_tip(&id, "mainnet", cs);
    use zapp_common::TipStatus::*;
    match &id.expect {
        None => assert!(t.status == Unchecked && t.sources.is_empty(), "no source given, yet {t:?}"),
        Some(e) => {
            // exactly block 200's hash, bare: it names a block of your chain, not your tip (bf4703d3, 29.11.2026), so
            // TIP UNCHECKED; with @200, CURRENT. CURRENT or BEHIND only for a claim whose block part names block 200
            if names_block_200(e) { assert_eq!(t.status, Unchecked, "WRONG: --expect {e:?}: {t:?}"); }
            // the block part before '@' exactly (fuzz, 02.12.2026: "200:<hash>\r\r@200" was expected CURRENT because
            // names_block_200 trims; the parser trims only the value's ends and refuses whitespace inside it, Malformed:
            // the stricter answer, never a better verdict than the evidence)
            if let Some((b, at)) = e.trim().split_once('@') {
                if b == b.trim() && names_block_200(b) && at == "200" { assert_eq!(t.status, Current, "WRONG: --expect {e:?}: {t:?}"); }
            }
            if matches!(t.status, Current | Behind(_)) {
                assert!(names_block_200(e.trim().split('@').next().unwrap_or("")), "WRONG: --expect {e:?} gives {:?}", t.status);
            }
            assert!(t.sources.is_empty(), "no lookup source, yet {t:?}");
        }
    }
    let (e2, extra) = zapp_common::expect_for_core(&id, "mainnet", cs);
    assert!(e2 == id.expect && extra.is_empty(), "expect_for_core changed --expect with no lookup source");
}
