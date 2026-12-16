"""Report schema fields present on Ready lab resources without logging resource values."""
import argparse
import json
import os
from pathlib import Path
import subprocess

DIRECTORY_SCOPES = ("", "lab-alpha", "lab-beta")
SCOPES = {"ldap": DIRECTORY_SCOPES, "groups": DIRECTORY_SCOPES, "pki": ("", "lab-pki", "lab-pki-2")}
PREFIXES = {"ldap": ("ldap", "jwtauth"), "groups": ("identity", "jwtauth", "aclpolic"), "pki": ("pki",)}
# UPN binding needs Active Directory. External keys run in the HSM profiles.
OUTSIDE_PROFILE = {
    "LDAPAuthConfig": {"upnDomain"},
    "LDAPSecretsConfig": {"upnDomain"},
    "PKIKey": {"externalKeyRef"},
    "PKIIssuer": {"key.externalKeyRef"},
}
BASES = Path(__file__).resolve().parents[2] / "config/crd/bases"


def schemas(profile):
    files = sorted(path for prefix in PREFIXES[profile] for path in BASES.glob(f"*_{prefix}*.yaml"))
    crds = json.loads(subprocess.check_output(["bin/yq", "ea", "-o=json", "[.]", *files]))
    for crd in crds:
        spec = crd["spec"]
        version = next(v for v in spec["versions"] if v["storage"])
        yield (spec["names"]["kind"], crd["metadata"]["name"],
               version["schema"]["openAPIV3Schema"]["properties"]["spec"])


def fields(schema, values, prefix=""):
    for name, child in schema["properties"].items():
        path = prefix + name
        present = [v[name] for v in values if v.get(name) is not None]
        if child.get("properties"):
            yield from fields(child, present, path + ".")
        elif child.get("items", {}).get("properties"):
            yield from fields(child["items"], [v for items in present for v in items], path + "[].")
        else:
            yield path, bool(present)


def current(obj):
    generation = obj["metadata"]["generation"]
    status = obj.get("status", {})
    conditions = {c["type"] for c in status.get("conditions", [])
                  if c["status"] == "True" and c.get("observedGeneration") == generation}
    return (not obj["metadata"].get("deletionTimestamp") and status.get("observedGeneration") == generation
            and {"Ready", "Synced"} <= conditions)


def report(profile, fetch):
    lines = ["| Kind | Ready objects | Spec fields present | Absent fields |", "|---|---:|---:|---|"]
    failures = []
    for kind, resource, schema in schemas(profile):
        objects = fetch(resource)
        ready = [o["spec"] for o in objects if current(o)]
        if len(ready) != len(objects):
            failures.append(f"{kind} has stale or unready objects")
        for scope in SCOPES[profile]:
            if not any(s.get("openbaoNamespace", "").strip("/") == scope for s in ready):
                failures.append(f"{kind} missing in {scope or 'root'}")
        coverage = dict(fields(schema, ready))
        absent = sorted(k for k, seen in coverage.items() if not seen)
        missing = sorted(set(absent) - OUTSIDE_PROFILE.get(kind, set()))
        if missing and kind.startswith(("LDAP", "PKI")):
            failures.append(f"{kind} fields missing: {', '.join(missing)}")
        lines.append(f"| {kind} | {len(ready)} | {sum(coverage.values())}/{len(coverage)} | {', '.join(absent)} |")
    return "\n".join(lines), failures


if __name__ == "__main__":
    from bootstrap import kubectl, namespace

    parser = argparse.ArgumentParser()
    parser.add_argument("profile", choices=SCOPES)
    args = parser.parse_args()
    selector = ["-l", "obco.dev/profile=" + args.profile] if args.profile in ("groups", "ldap") else []
    table, errors = report(args.profile, lambda r: json.loads(kubectl("get", r, "-n", namespace, *selector, "-o", "json"))["items"])
    print(table)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print(table, file=out)
    if errors:
        raise SystemExit("\n".join(errors))
