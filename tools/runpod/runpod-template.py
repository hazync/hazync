#!/usr/bin/env python3
"""Create or update the "Prove Bitcoin for Hazync" RunPod template from tools/runpod/template.json (docs/RUNPOD.md).

  tools/runpod/runpod-template.py                     # DRY RUN: prints what it would send, calls nothing
  tools/runpod/runpod-template.py --image ghcr.io/hazync/hazync-prover:v1.0.0
  tools/runpod/runpod-template.py --apply             # creates it, or updates the one with the same name

⛔ --apply IS AN OUTWARD ACTION: with "public": true the template is listed for every RunPod user. It is run once, at
1.0.0, with the release's image published and anonymously pullable (checked here first: a public template on an image
nobody can pull is a pod that never starts).

RunPod REST API v2 (coordinator/sponsor_bot.py's client, whose rate-limit handling and error reading it reuses):
  GET   /v2/templates          find ours by name (cursor-paginated)
  POST  /v2/templates          create
  PATCH /v2/templates/{id}     update: only the fields sent change
v2 has no README field: the readme in template.json is printed for pasting into the console once.

The API key is read from RUNPOD_API_KEY_FILE (default ~/.hazync/runpod.key) and never printed.
"""
import argparse
import json
import os
import pathlib
import re
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "coordinator"))
import sponsor_bot  # noqa: E402  (the repo's v2 client)

SENT = (   # all of them mutable by PATCH
    "name", "image", "category", "disk", "ports", "env", "allowedCudaVersions", "startSsh", "startJupyter", "public")
SECRET_REF = re.compile(r"^\{\{ RUNPOD_SECRET_[a-z0-9_]+ \}\}$")


def load(path, image=None):
    t = json.loads(pathlib.Path(path).read_text())
    if image:
        t["image"] = image
    body = {k: t[k] for k in SENT if k in t}
    return body, t.get("readme", "")


def check_body(body):
    """Refuse a template that would publish a secret, or that points at no release image."""
    errs = []
    env = body.get("env") or {}
    for k in ("HAZYNC_KEY_HEX", "HAZYNC_HANDLE"):
        if not SECRET_REF.match(env.get(k, "")):
            errs.append(f"env {k} must be a RunPod secret reference {{{{ RUNPOD_SECRET_... }}}}, not a value "
                        "(template env is public)")
    for k, v in env.items():
        if re.fullmatch(r"[0-9a-fA-F]{64}", v.strip()):
            errs.append(f"env {k} looks like a key (64 hex digits): template env is public")
    m = re.fullmatch(r"ghcr\.io/hazync/hazync-prover:(v\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)", body.get("image", ""))
    if not m:
        errs.append(f"image must be ghcr.io/hazync/hazync-prover:<release tag>, got {body.get('image')!r}")
    if not isinstance(body.get("disk"), int) or body["disk"] < 10:
        errs.append("disk must be a whole number of GB, at least 10")
    return errs


def anonymously_pullable(image):
    """(ok, detail): ghcr hands out an anonymous pull token and serves the manifest with it."""
    repo, tag = image.split("/", 1)[1].rsplit(":", 1)
    try:
        with urllib.request.urlopen(f"https://ghcr.io/token?scope=repository:{repo}:pull&service=ghcr.io",
                                    timeout=20) as r:
            tok = json.load(r).get("token", "")
        if not tok:
            return False, "no anonymous pull token (the package is private)"
        req = urllib.request.Request(f"https://ghcr.io/v2/{repo}/manifests/{tag}", method="HEAD", headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, "
                      "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status == 200, f"HTTP {r.status}"
    except Exception as e:  # noqa: BLE001  (any failure means "not shown pullable")
        return False, f"{type(e).__name__}: {e}"


def find_by_name(api, name):
    cursor = None
    while True:
        q = {"limit": 100}
        if cursor:
            q["cursor"] = cursor
        page = api._req("GET", "/templates", query=q) or {}
        for t in page.get("templates") or []:
            if t.get("name") == name:
                return t
        cursor = (page.get("pagination") or {}).get("nextCursor")
        if not cursor:
            return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--template", default=str(HERE / "template.json"))
    ap.add_argument("--image", help="override the image (ghcr.io/hazync/hazync-prover:<tag>)")
    ap.add_argument("--apply", action="store_true", help="really create/update it on RunPod (an outward action)")
    a = ap.parse_args(argv)

    body, readme = load(a.template, a.image)
    errs = check_body(body)
    if errs:
        for e in errs:
            print(f"refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(body, indent=2))
    if not a.apply:
        print("\nDRY RUN: nothing was sent. --apply creates or updates this template on RunPod.")
        return 0

    ok, why = anonymously_pullable(body["image"])
    if not ok:
        print(f"refused: {body['image']} is not anonymously pullable ({why}); publish it and make the package public "
              "first (.github/workflows/publish-pod-image.yml)", file=sys.stderr)
        return 1
    os.environ.setdefault("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.hazync/runpod.key"))
    api = sponsor_bot.RunPod.from_env()
    try:
        old = find_by_name(api, body["name"])
        if old:
            api._req("PATCH", f"/templates/{old['id']}", body)      # every field we send is a mutable one
            print(f"updated template {old['id']}")
        else:
            got = api._req("POST", "/templates", body)
            print(f"created template {(got or {}).get('id')}")
    except sponsor_bot.RunPodError as e:
        print(f"RunPod refused: {e}", file=sys.stderr)
        return 1
    print("\nRunPod's API has no README field. Paste this into the template's README in the console once:\n")
    print(readme)
    return 0


if __name__ == "__main__":
    sys.exit(main())
