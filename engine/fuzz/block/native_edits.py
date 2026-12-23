#!/usr/bin/env python3
"""native_edits.py <assembled guest dir> <native platform dir> <core lib dir>: turn an engine guest assembled by
engine/guest/assemble.sh into a NATIVE build of the same sources (README.md). Each edit checks its anchor occurs
exactly once. The guest's Rust and C/C++ sources are otherwise untouched: these change only what OpenVM provides.

1. main.rs: OpenVM's hinted `Sqrt` has no host implementation (unimplemented!() off the zkVM); hz_fe_sqrt calls the
   platform's native_sqrt instead (a^((p+1)/4), checked by squaring: what engine/guest/difftest and
   engine/fuzz/native/hooks substitute).
2. Cargo.toml: `risc0_zkvm` is the native platform (platform/), not engine/platform/risc0-zkvm; the profile drops fat LTO
   (link memory on an 8 GB laptop; it does not change what the code decides) and aborts on panic, as the guest target.
3. build.rs: link the C/C++ objects build.sh compiled for the host (the same TUs, defines and lifted Core functions as
   engine/guest/build.rs, read from it by engine/fuzz/native/guestcfg.py), instead of the riscv32 toolchain.
"""
import os, sys
if sys.flags.optimize: sys.exit("native_edits.py: refuses to run under python -O (its checks must run)")
g, plat, lib = sys.argv[1:4]


def edit(path, old, new):
    s = open(path).read()
    if s.count(old) != 1:
        sys.exit(f"native_edits.py: {os.path.basename(path)}: anchor not unique / missing ({s.count(old)}x): {old[:70]!r}")
    open(path, "w").write(s.replace(old, new))


edit(f"{g}/src/main.rs", "match x.sqrt() {", "match risc0_zkvm::native_sqrt(&x) {   // NATIVE (fuzz/block native_edits.py 1)\n       ")
edit(f"{g}/Cargo.toml", 'risc0-zkvm = { path = "hz-platform/risc0-zkvm", package = "hazync-engine-platform" }',
     f'risc0-zkvm = {{ path = "{plat}", package = "hazync-native-platform" }}')
edit(f"{g}/Cargo.toml", 'lto = "fat"\ncodegen-units = 1', 'lto = false\ncodegen-units = 16\npanic = "abort"\ndebug = false')
open(f"{g}/build.rs", "w").write(f'''// NATIVE (fuzz/block native_edits.py 3): the C/C++ half, compiled for the host by engine/fuzz/block/build.sh.
fn main() {{
    println!("cargo:rustc-link-search=native={lib}");
    println!("cargo:rustc-link-lib=static=enginecore");
    println!("cargo:rustc-link-lib=static=stdc++");
    println!("cargo:rustc-link-arg=-static-libgcc");
    println!("cargo:rustc-link-arg=-Wl,--gc-sections");
    println!("cargo:rerun-if-changed={lib}/libenginecore.a");
}}
''')
# 4. openvm_init.rs, which `cargo openvm` generates from the VM config at an image build (openvm::init!() includes it):
#    the same two lines, from the engine's config (engine/host/src/engine.rs BASE_CONFIG), read, not restated.
import re
cfg = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../host/src/engine.rs")).read()
cfg = cfg[cfg.index('pub const BASE_CONFIG: &str = r#"'):]
mod = re.search(r'supported_moduli = \[(.*?)\]', cfg).group(1)
curves = re.findall(r'struct_name = "(\w+)"', cfg)
if not mod or curves != ["Secp256k1Point"]:
    sys.exit("native_edits.py: engine.rs BASE_CONFIG moved (moduli / curves)")
open(f"{g}/openvm_init.rs", "w").write(
    "// NATIVE (fuzz/block native_edits.py 4): as `cargo openvm` generates it from engine.rs BASE_CONFIG\n"
    f"openvm_algebra_guest::moduli_macros::moduli_init! {{ {mod} }}\n"
    f"openvm_ecc_guest::sw_macros::sw_init! {{ {', '.join(chr(34) + c + chr(34) for c in curves)} }}\n")
# 5. HZ_ACT_HEIGHTS=dersig@H,cltv@H,csv@H,segwit@H (regtest builds only, build.sh refuses it otherwise): the regtest
#    buried-deployment heights, as Core's -testactivationheight sets them for bitcoind, in the ASSEMBLED copy only. They
#    are compile-time constants in three places (libzync/src/net.rs REGTEST, script_flags.rs, verify_input.cpp
#    net_params()), each rewritten here; assert_core_constants still pins the Rust ones to Core's compiled chainparams at
#    every run, so a missed one stops the guest. bip34 is not offered: the product host reads REGTEST.bip34_height too
#    (prover/host/src/tracked.rs), so it would need a host built from the same edit.
act = os.environ.get("HZ_ACT_HEIGHTS", "")
if act:
    hs = dict(x.split("@") for x in act.split(","))
    if set(hs) != {"dersig", "cltv", "csv", "segwit"} or not all(v.isdigit() for v in hs.values()):
        sys.exit("native_edits.py: HZ_ACT_HEIGHTS must name exactly dersig, cltv, csv, segwit (name@height)")
    net = os.path.normpath(f"{g}/../../../libzync/src/net.rs")
    edit(net, "    bip66_height: 1,\n    bip65_height: 1,\n    csv_height: 1,\n    segwit_height: 0,",
         f"    bip66_height: {hs['dersig']},\n    bip65_height: {hs['cltv']},\n    csv_height: {hs['csv']},\n    segwit_height: {hs['segwit']},   // NATIVE (fuzz/block native_edits.py 5)")
    sf = f"{g}/src/script_flags.rs"
    for name, key in (("BIP66_HEIGHT", "dersig"), ("BIP65_HEIGHT", "cltv"), ("CSV_HEIGHT", "csv")):
        edit(sf, f'#[cfg(any(feature = "signet", feature = "regtest"))]\npub const {name}: u32 = 1;',
             f'#[cfg(feature = "signet")]\npub const {name}: u32 = 1;\n#[cfg(feature = "regtest")]\npub const {name}: u32 = {hs[key]}; // NATIVE (native_edits.py 5)')
    edit(sf, '#[cfg(feature = "regtest")]\npub const SEGWIT_HEIGHT: u32 = 0;',
         f'#[cfg(feature = "regtest")]\npub const SEGWIT_HEIGHT: u32 = {hs["segwit"]}; // NATIVE (native_edits.py 5)')
    edit(f"{g}/verify_input.cpp", "        o.activation_heights[Consensus::DEPLOYMENT_HEIGHTINCB] = 110;\n",
         "        o.activation_heights[Consensus::DEPLOYMENT_HEIGHTINCB] = 110;\n"
         f"        o.activation_heights[Consensus::DEPLOYMENT_DERSIG] = {hs['dersig']};   // NATIVE (native_edits.py 5)\n"
         f"        o.activation_heights[Consensus::DEPLOYMENT_CLTV] = {hs['cltv']};\n"
         f"        o.activation_heights[Consensus::DEPLOYMENT_CSV] = {hs['csv']};\n"
         f"        o.activation_heights[Consensus::DEPLOYMENT_SEGWIT] = {hs['segwit']};\n")
    print("native edit 5: regtest activation heights", act)
for f in ("Cargo.lock",):
    if os.path.exists(f"{g}/{f}"):
        os.remove(f"{g}/{f}")
print("native edits applied:", g)
