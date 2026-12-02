#!/usr/bin/env python3
"""Pick, unpack and check the CI-built Windows binaries a release takes (Fable f3 #5, #12; 30.11.2026).

No network here: scripts/windows-engine.sh and scripts/windows-host.sh ask GitHub's REST API (`gh api`, which the old
gh on the release box has; `gh run list --json` and `gh run download` it may not) and hand this script the answers as
files, so the selection can be tested with fake JSON (scripts/test-release-driver.sh).

  select     --runs RUNS --artifacts-dir DIR --commit SHA --repo OWNER/REPO --workflow PATH --want NAME[,NAME...]
             [--forbid-suffix SUFFIX] [--title-contains TEXT] [--events push,workflow_dispatch]
             [--jobs-dir DIR --job NAME] [--only-run ID]
      RUNS: the workflow's runs (the API's {"workflow_runs": [...]} or one run object per line); DIR/<run id>.json: that
      run's artifacts (the API's {"artifacts": [...]} or one per line); DIR/<run id>.jobs.json: its jobs (--job). A run
      counts only when ALL of these hold, newest run first, and the first that does is printed:
        * head_sha is the release commit, it ran THIS workflow file of THIS repository (not a fork's), on an allowed
          event, and its status is completed with conclusion success (the run's, i.e. its latest attempt's);
        * --title-contains TEXT is in its title (windows-prove's RELEASE BUILD); --job NAME's conclusion is success;
        * every --want artifact exists EXACTLY ONCE under exactly that name, unexpired, belongs to this run and this
          commit, and carries a sha256 digest (what the download is checked against);
        * no artifact of the run ends in --forbid-suffix (engine-windows names its artifacts *-nonrelease when any
          dispatch input was not the default: such a run never counts, whatever else it uploaded).
      Output: "RUN <id>" then "ART <name> <artifact id> <sha256 digest>" per wanted artifact. Exit 1 (each skipped
      run's reason on stderr) when no run qualifies.

  unpack     --zip ZIP --digest HEX --out DIR
      ZIP (an artifact as downloaded) must have the SHA-256 the API recorded; its members are written under DIR only
      when every name is a plain relative path (no absolute path, no "..", no link).

  build-info --info BUILD-INFO.txt --dir DIR --commit SHA --run ID
      engine-windows.yml's record of an artifact (freeze/windows-pinning): "commit" is the release commit, "run" this
      run, the inputs the release defaults (cuda_arch 61,70,75,80,86,89,90,120; toolset '' or 14.44; cuda '' or
      12.9.1; artifact suffix ''), and every file under DIR but BUILD-INFO.txt is listed with its sha256, and every
      listed file is there with that sha256.

  zip        --src DIR --out ZIP NAME...
      NAME... from DIR, flat, in sorted order, fixed timestamps: the same files always give the same bytes.

  zip-check  --zip ZIP --info BUILD-INFO.txt --kind cuda|cpu --commit SHA
      A staged Windows engine zip: exactly hzengine.exe (+ one cudart64_*.dll for cuda), each the sha256 its
      BUILD-INFO.txt records, and that record names the release commit with the release inputs.
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
import zipfile

RELEASE_INPUTS = {"cuda_arch": {"61,70,75,80,86,89,90,120"}, "toolset": {"", "14.44"}, "cuda": {"", "12.9.1"},
                  "artifact suffix": {""}}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rows(path, key):
    """The API's {"<key>": [...]} or one object per line (gh api --paginate --jq '.<key>[]')."""
    try:
        text = open(path).read()
    except OSError:
        return None
    text = text.strip()
    if not text:
        return []
    try:
        d = json.loads(text)
        if isinstance(d, dict) and key in d:
            return d[key]
        if isinstance(d, list):
            return d
        if isinstance(d, dict):
            return [d]
    except ValueError:
        pass
    try:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        return None


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def cmd_select(a):
    runs = rows(a.runs, "workflow_runs")
    if runs is None:
        fail(f"cannot read the runs ({a.runs}): refusing (an unreadable answer is not an empty one)")
    want = [w for w in a.want.split(",") if w]
    events = set(a.events.split(","))
    ok_sha = re.fullmatch(r"[0-9a-f]{40}", a.commit)
    if not ok_sha:
        fail(f"want a full 40-hex commit, got {a.commit!r}")
    skip = lambda r, why: print(f"  --   run {r.get('id')}: {why}, skipped", file=sys.stderr)
    for r in sorted(runs, key=lambda r: int(r.get("id") or 0), reverse=True):
        rid = r.get("id")
        if r.get("head_sha") != a.commit:
            continue                                     # another commit's run: not even mentioned
        if a.only_run and str(rid) != a.only_run:
            continue                                     # --only-run: that run alone, under every rule below
        if (r.get("path") or "").split("@")[0] != a.workflow:
            skip(r, f"ran {r.get('path')!r}, not {a.workflow}"); continue
        if (r.get("repository") or {}).get("full_name") != a.repo or (r.get("head_repository") or {}).get("full_name") != a.repo:
            skip(r, "not this repository's own run"); continue
        if r.get("event") not in events:
            skip(r, f"event {r.get('event')!r}, want one of {sorted(events)}"); continue
        if r.get("status") != "completed" or r.get("conclusion") != "success":
            skip(r, f"{r.get('status')} / {r.get('conclusion')}, want completed / success"); continue
        if a.title_contains and a.title_contains not in (r.get("display_title") or r.get("name") or ""):
            skip(r, f"title {r.get('display_title')!r} lacks {a.title_contains!r}"); continue
        if a.job:
            jobs = rows(os.path.join(a.jobs_dir or a.artifacts_dir, f"{rid}.jobs.json"), "jobs")
            if jobs is None:
                skip(r, "its jobs could not be read"); continue
            jc = [j.get("conclusion") for j in jobs if j.get("name") == a.job]
            if jc != ["success"]:
                skip(r, f"job {a.job} concluded {jc or 'absent'}"); continue
        arts = rows(os.path.join(a.artifacts_dir, f"{rid}.json"), "artifacts")
        if arts is None:
            skip(r, "its artifacts could not be read"); continue
        if a.forbid_suffix and any((x.get("name") or "").endswith(a.forbid_suffix) for x in arts):
            skip(r, f"it uploaded *{a.forbid_suffix} artifacts (non-default inputs)"); continue
        picked, why = [], None
        for w in want:
            m = [x for x in arts if x.get("name") == w]
            if len(m) != 1:
                why = f"{len(m)} artifacts named {w}, want exactly 1"; break
            x = m[0]
            wr = x.get("workflow_run") or {}
            dg = (x.get("digest") or "")
            dg = dg[len("sha256:"):] if dg.startswith("sha256:") else ""
            if x.get("expired"):
                why = f"{w} has expired"; break
            if ("id" in wr and wr["id"] != rid) or ("head_sha" in wr and wr["head_sha"] != a.commit):
                why = f"{w} belongs to run {wr.get('id')} / {str(wr.get('head_sha'))[:12]}"; break
            if not re.fullmatch(r"[0-9a-f]{64}", dg):
                why = f"{w} has no sha256 digest to check the download against"; break
            picked.append((w, x.get("id"), dg))
        if why:
            skip(r, why); continue
        print(f"RUN {rid}")
        for w, i, d in picked:
            print(f"ART {w} {i} {d}")
        return
    fail(f"no run of {a.workflow} at {a.commit[:12]} qualifies (completed / success, this repository, "
         f"artifacts {', '.join(want)} each once, unexpired, with a digest"
         + (f", none *{a.forbid_suffix}" if a.forbid_suffix else "") + ")")


def cmd_unpack(a):
    got = sha256(a.zip)
    if got != a.digest:
        fail(f"{a.zip}: sha256 {got}, the API recorded {a.digest}: not the artifact CI uploaded")
    with zipfile.ZipFile(a.zip) as z:
        for i in z.infolist():
            n = i.filename
            mode = (i.external_attr >> 16) & 0o170000
            if n.startswith("/") or "\\" in n or any(p in ("..", "") for p in n.rstrip("/").split("/")) or mode == 0o120000:
                fail(f"{a.zip}: member {n!r} is not a plain relative path")
        z.extractall(a.out)


def parse_info(path):
    info = {"sha256": {}}
    for line in open(path, encoding="utf-8", errors="replace").read().splitlines():
        p = line.split(" ", 1)
        if len(p) != 2:
            continue
        k, v = p
        if k == "sha256":
            h, _, f = v.partition(" ")
            if f in info["sha256"]:
                info.setdefault("dups", []).append(f)
            info["sha256"][f] = h
        elif k == "inputs":
            info["inputs"] = dict(re.findall(r"([a-z_ ]+?)='([^']*)'", " " + v))
            info["inputs"] = {k.strip(): v for k, v in info["inputs"].items()}
        elif k in ("commit", "run"):
            info[k] = v.split()[0]
    return info


def info_problems(info, commit, run=None):
    bad = []
    if info.get("commit") != commit:
        bad.append(f"BUILD-INFO.txt names commit {info.get('commit')}, not {commit}")
    if run is not None and info.get("run") != str(run):
        bad.append(f"BUILD-INFO.txt names run {info.get('run')}, not {run}")
    inp = info.get("inputs")
    if inp is None:
        bad.append("BUILD-INFO.txt has no inputs line")
    else:
        for k, allowed in RELEASE_INPUTS.items():
            if inp.get(k) not in allowed:
                bad.append(f"BUILD-INFO.txt input {k}={inp.get(k)!r} is not the release's")
    if info.get("dups"):
        bad.append(f"BUILD-INFO.txt lists {info['dups']} twice")
    return bad


def cmd_build_info(a):
    info = parse_info(a.info)
    bad = info_problems(info, a.commit, a.run)
    have = {}
    for root, _, files in os.walk(a.dir):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), a.dir).replace(os.sep, "/")
            if rel != "BUILD-INFO.txt":
                have[rel] = sha256(os.path.join(root, f))
    if not info["sha256"]:
        bad.append("BUILD-INFO.txt lists no file")
    for f, h in sorted(have.items()):
        if f not in info["sha256"]:
            bad.append(f"{f} is not in BUILD-INFO.txt")
        elif info["sha256"][f] != h:
            bad.append(f"{f} is {h[:16]}, BUILD-INFO.txt records {info['sha256'][f][:16]}")
    bad += [f"BUILD-INFO.txt lists {f}, which the artifact does not hold" for f in sorted(set(info["sha256"]) - set(have))]
    if bad:
        fail("; ".join(bad))
    print(f"BUILD-INFO.txt: commit {a.commit[:12]}, run {a.run}, release inputs, {len(have)} file(s) as recorded")


def cmd_zip(a):
    names = sorted(a.names)
    tmp = a.out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n in names:
            i = zipfile.ZipInfo(n, date_time=(1980, 1, 1, 0, 0, 0))
            i.compress_type = zipfile.ZIP_DEFLATED
            i.external_attr = 0o100755 << 16
            with open(os.path.join(a.src, n), "rb") as f:
                z.writestr(i, f.read(), compresslevel=9)
    os.replace(tmp, a.out)
    print("zipped: " + ", ".join(names))


def cmd_zip_check(a):
    info = parse_info(a.info)
    bad = info_problems(info, a.commit)
    try:
        with zipfile.ZipFile(a.zip) as z:
            names = z.namelist()
            got = {n: hashlib.sha256(z.read(n)).hexdigest() for n in names}
    except (OSError, zipfile.BadZipFile) as e:
        fail(f"{a.zip}: {e}")
    dlls = [n for n in names if fnmatch.fnmatch(n, "cudart64_*.dll")]
    want_n = 2 if a.kind == "cuda" else 1
    if "hzengine.exe" not in names or len(names) != want_n or len(names) != len(set(names)) or (a.kind == "cuda" and len(dlls) != 1):
        bad.append(f"{a.zip} holds {names}, want hzengine.exe" + (" and one cudart64_*.dll" if a.kind == "cuda" else " alone"))
    for n, h in sorted(got.items()):
        if info["sha256"].get(n) != h:
            bad.append(f"{n} in the zip is {h[:16]}, BUILD-INFO.txt records {str(info['sha256'].get(n))[:16]}")
    if bad:
        fail("; ".join(bad))
    print(f"{os.path.basename(a.zip)}: {', '.join(sorted(names))} = BUILD-INFO.txt's (commit {a.commit[:12]}, release inputs)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("select")
    for k in ("--runs", "--artifacts-dir", "--commit", "--repo", "--workflow", "--want"):
        x.add_argument(k, required=True)
    x.add_argument("--forbid-suffix", default="")
    x.add_argument("--title-contains", default="")
    x.add_argument("--events", default="push,workflow_dispatch")
    x.add_argument("--jobs-dir")
    x.add_argument("--job")
    # one run alone (release-sign.yml's windows-provenance job re-derives the zip of EVERY qualifying run of the commit,
    # not only the newest: a release staged from an older qualifying run must still match one of them)
    x.add_argument("--only-run", default="")
    x = s.add_parser("unpack")
    for k in ("--zip", "--digest", "--out"):
        x.add_argument(k, required=True)
    x = s.add_parser("build-info")
    for k in ("--info", "--dir", "--commit", "--run"):
        x.add_argument(k, required=True)
    x = s.add_parser("zip")
    x.add_argument("--src", required=True)
    x.add_argument("--out", required=True)
    x.add_argument("names", nargs="+")
    x = s.add_parser("zip-check")
    for k in ("--zip", "--info", "--commit"):
        x.add_argument(k, required=True)
    x.add_argument("--kind", choices=("cuda", "cpu"), required=True)
    a = p.parse_args()
    {"select": cmd_select, "unpack": cmd_unpack, "build-info": cmd_build_info, "zip": cmd_zip,
     "zip-check": cmd_zip_check}[a.cmd](a)


if __name__ == "__main__":
    main()
