#!/usr/bin/env python3
"""check_xver_provenance.py <assembled lineage dir> <HZ_OVM_XVER_KEYS dir, or - for none> <records dir>: the
build-time half of a handover's predecessor check (review R1-5 #1, 27.11.2026; Fable f1 L6, 30.11.2026). assemble.sh
runs it on EVERY engine assembly; the keys dir is "-" when the image carries no cross-version keys.

In the guest, a predecessor's proof is accepted under the key whose SHA-256 is the pin in LINEAGE.last().verifier, and
image_id_of(key) must equal LINEAGE.last().image (verify-core Refusal::Image). That binds the key to the pin and the
image to the key's BASELINE, but not the key itself: OpenVM's key is not self-certifying (a forged mvk can carry the
genuine baseline). So the pin must be the one the PREDECESSOR RELEASE published for that image. This script refuses an
assembly unless, for every lineage file whose last handover crosses OpenVM versions (verifier != 0):
  * a published record (records dir, <image hex>.json: {"image", "key_pin", "openvm", "test"}) names that image with
    exactly that key pin;
  * the keys dir carries a key file named by that pin (<pin>.vk, or v2.0.2/<pin>.vk; assemble.sh has already checked
    each file hashes to its name);
  * a record marked "test" (a rehearsal's predecessor, never released) is accepted only for lineage/test.rs, the
    test-lineage variant that is never a published image.
A non-test record must also carry "deferral_fold": true (Fable f1 L6): the image folds its child DAG commitment in the
guest (review round 4's fix, R4-1), so its own recursion was not forgeable.
It also refuses an ovm-xver assembly in which no lineage file crosses versions (keys embedded for nothing), and any
records dir holding a NON-test record built on OpenVM below v2.1.0 (review R4-2 F3, 28.11.2026: v2.0.x transpiled
`unimp` to a no-op, ignored a std main's error status and left ProgramAir's height unbound, so an image built on it
must never become a released predecessor; a test record of a rehearsal may name v2.0.2).
A SAME_ZKVM handover (verifier zero: the predecessor is an engine image of this OpenVM, verified by deferral) carries
no key, but it inherits the predecessor's chain state just the same (Fable f1 L6): outside lineage/test.rs it needs a
published non-test record of that image with "deferral_fold": true. lineage/test.rs (never a published image) may pin
a SAME_ZKVM predecessor with no record, as the rehearsals do. Every `Handover {` in a lineage file must parse (a form
this script cannot read is refused, never skipped).
Exit 0 and one line per checked lineage; exit 1 with the reason."""
import json, os, re, struct, sys
if sys.flags.optimize: sys.exit("check_xver_provenance.py: refuses to run under python -O / PYTHONOPTIMIZE (its checks must run; review R4-4 L-2)")

lin_dir, keys_dir, rec_dir = sys.argv[1:4]
H = re.compile(r"Handover\s*\{\s*image:\s*\[([^\]]*)\],\s*first_height:\s*([\d_]+),\s*verifier:\s*(?:\[([^\]]*)\]|((?:crate::)?(?:handover_pin::)?SAME_ZKVM))\s*,?\s*\}", re.S)


def ints(s):
    return [int(x, 0) for x in s.replace("\n", " ").split(",") if x.strip()]


def die(m):
    print(f"check_xver_provenance: {m}", file=sys.stderr)
    sys.exit(1)


MIN_OPENVM = (2, 1, 0)


def openvm_version(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v))
    return tuple(int(x) for x in m.groups()) if m else None


records = {}
if os.path.isdir(rec_dir):
    for f in sorted(os.listdir(rec_dir)):
        if f.endswith(".json"):
            r = json.load(open(os.path.join(rec_dir, f)))
            ver = openvm_version(r.get("openvm"))
            if not r.get("test") and (ver is None or ver < MIN_OPENVM):
                die(f"record {f}: a non-test record built on OpenVM {r.get('openvm')!r}: a released predecessor must be "
                    f"v{'.'.join(map(str, MIN_OPENVM))} or later (v2.0.x: unimp a no-op, a std main's error ignored)")
            # Fable f1 L6 (30.11.2026): an engine image built before review round 4's fix (R4-1: the guest folds the
            # child DAG commitment itself, engine/platform child_dag.rs, from 53c03bf8) has forgeable recursion, and a
            # successor that hands over from it inherits whatever its chain state says. A released record must say the
            # image was built with the fold.
            if not r.get("test") and r.get("deferral_fold") is not True:
                die(f"record {f}: a non-test record must carry \"deferral_fold\": true (the image folds its child DAG "
                    f"commitment in the guest, R4-1; an image without it cannot be a predecessor)")
            records[r["image"].lower()] = r
crossing = 0
for f in sorted(os.listdir(lin_dir)):
    if not f.endswith(".rs"):
        continue
    text = open(os.path.join(lin_dir, f)).read()
    hs = H.findall(text)
    if len(hs) != len(re.findall(r"\bHandover\s*\{", text)):
        die(f"lineage/{f}: a Handover entry this check cannot parse (image: [8 words], first_height: N, verifier: [32 bytes] or SAME_ZKVM)")
    if not hs:
        continue
    words, first, ver, same = hs[-1]
    first = first.replace("_", "")
    w, pin = ints(words), (bytes(32) if same else bytes(ints(ver)))
    if len(w) != 8 or len(pin) != 32:
        die(f"lineage/{f}: the last handover is not 8 image words and a 32-byte verifier")
    image = struct.pack("<8I", *w).hex()
    if pin == bytes(32):
        # SAME_ZKVM: an OpenVM deferral, no carried key; the predecessor must still be a released image built with the
        # fold (Fable f1 L6), except in the never-published test lineage
        r = records.get(image)
        if f == "test.rs" and r is None:
            print(f"  provenance: lineage/test.rs hands over at {first} from {image[:16]}... (SAME_ZKVM, test lineage, no record)")
            continue
        if r is None:
            die(f"lineage/{f}: no published record for the SAME_ZKVM predecessor image {image} in {rec_dir}")
        if r.get("test") and f != "test.rs":
            die(f"lineage/{f}: the record for {image} is a TEST record (a rehearsal's predecessor): only lineage/test.rs may use it")
        print(f"  provenance: lineage/{f} hands over at {first} from {image[:16]}... (SAME_ZKVM, record with deferral_fold)"
              f"{' (TEST record)' if r.get('test') else ''}")
        continue
    crossing += 1
    if keys_dir == "-":
        die(f"lineage/{f}: hands over across OpenVM versions (a key pin), but HZ_OVM_XVER_KEYS is not set: the key must be carried")
    p = pin.hex()
    r = records.get(image)
    if r is None:
        die(f"lineage/{f}: no published record for the predecessor image {image} in {rec_dir}")
    if r["key_pin"].lower() != p:
        die(f"lineage/{f}: the lineage pins key {p}, but the predecessor's published record says {r['key_pin']}")
    if r.get("test") and f != "test.rs":
        die(f"lineage/{f}: the record for {image} is a TEST record (a rehearsal's predecessor): only lineage/test.rs may use it")
    # The guest takes the verifier by where the key sits (v2.0.2/<pin>.vk: OpenVM v2.0.2's; <pin>.vk: this one's), so the
    # place must agree with the record's version, or a record saying v2.1.0 gets v2.0.2's verifier (review round 5)
    at = [d for d in ("", "v2.0.2") if os.path.exists(os.path.join(keys_dir, d, p + ".vk"))]
    if not at:
        die(f"lineage/{f}: no carried key {p}.vk in {keys_dir}")
    if len(at) > 1:
        die(f"lineage/{f}: the key {p}.vk is in both {keys_dir} and its v2.0.2/: which verifier checks it is ambiguous")
    rv = openvm_version(r.get("openvm"))
    want = "v2.0.2" if rv == (2, 0, 2) else ""
    if rv is None or at[0] != want or (want == "" and rv < MIN_OPENVM):
        die(f"lineage/{f}: the record says OpenVM {r.get('openvm')!r} but its key is under {keys_dir}/{at[0]}: the key "
            f"must sit {'under v2.0.2/' if want else 'at the top of the keys dir'} (the verifier is chosen by where it sits)")
    print(f"  provenance: lineage/{f} hands over at {first} from {image[:16]}... under the published key {p[:16]}..."
          f"{' (TEST record)' if r.get('test') else ''}")
if crossing == 0 and keys_dir != "-":
    die("HZ_OVM_XVER_KEYS is set, but no lineage file hands over across OpenVM versions")
