"""Cross-check payloads after cosign authenticates both the manifest and provenance."""

import base64
import hashlib
import json
from pathlib import Path
import re
import sys


def supported_tags(tags):
    versions = sorted(
        (tuple(map(int, tag[1:].split("."))) for tag in tags if re.fullmatch(r"v[1-9][0-9]*\.[0-9]+\.[0-9]+", tag)),
        reverse=True,
    )
    latest = {}
    for major, minor, patch in versions:
        latest.setdefault((major, minor), f"v{major}.{minor}.{patch}")
    if not latest:
        raise ValueError("no published stable releases")
    return list(latest.values())[:2]


def check_assets(root):
    manifest = "sha256sums.txt"
    provenance = "openbao-config-operator.intoto.jsonl"
    evidence = {manifest, manifest + ".sigstore.json", provenance}
    for path in root.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError("unexpected link or directory in release")
    hashes = {}
    for line in (root / manifest).read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *]([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if not match or match[2] in hashes or match[2] in evidence:
            raise ValueError("invalid or duplicate checksum entry")
        hashes[match[2]] = match[1]
    if not hashes or set(hashes) | evidence != {path.name for path in root.iterdir()}:
        raise ValueError("unexpected or missing release asset")
    bundle = json.loads((root / provenance).read_text())
    payload = base64.b64decode(bundle["dsseEnvelope"]["payload"], validate=True)
    subjects = json.loads(payload)["subject"]
    if len(subjects) != len(hashes) or {s["name"]: s["digest"]["sha256"] for s in subjects} != hashes:
        raise ValueError("SLSA subjects do not match signed checksums")
    for name, digest in hashes.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"checksum mismatch for {name}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--supported-tags"]:
        print(json.dumps(supported_tags(json.load(sys.stdin))))
    else:
        check_assets(Path(sys.argv[1]))
