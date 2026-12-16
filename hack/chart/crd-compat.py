"""Enforce additive CRD changes under ADR 0020 against generated CRD directories."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def load(directory):
    files = sorted(Path(directory).absolute().glob("*.yaml"))
    if not files or any(path.is_symlink() or not path.is_file() for path in files):
        sys.exit(f"expected regular CRD files in {directory}")
    output = subprocess.check_output(
        [os.environ.get("YQ", "bin/yq"), "-o=json", "-I=0", ".", *files], text=True
    )
    crds = {}
    for line in output.splitlines():
        obj = json.loads(line)
        name = obj["metadata"]["name"]
        if obj["kind"] != "CustomResourceDefinition" or name in crds:
            sys.exit(f"{directory}: unexpected or duplicate CRD {name}")
        crds[name] = obj["spec"]
    if len(crds) != len(files):
        sys.exit(f"{directory}: expected one CRD per file")
    return crds


def normalized_validations(rules, *, adding_ca_source=False):
    # controller-gen v0.23 counts the same two presence tests with ternaries.
    result = []
    for item in rules:
        # Existing objects cannot have the new field. Evaluate only these exact guards with it absent.
        if adding_ca_source:
            if item["rule"] == "!has(self.kubernetesCACertFrom) || !has(self.kubernetesCACert)":
                continue
            original = "!has(self.disableLocalCAJWT) || !self.disableLocalCAJWT || has(self.kubernetesCACert)"
            if item["rule"] == original + " || has(self.kubernetesCACertFrom)":
                item = {**item, "rule": original,
                        "message": item.get("message", "").removesuffix(" unless kubernetesCACertFrom is set")}
        match = re.fullmatch(
            r"\[(has\(self\.[a-zA-Z0-9_]+\)),(has\(self\.[a-zA-Z0-9_]+\))\]"
            r"\.filter\(x,x==true\)\.size\(\) (==|<=) 1", item["rule"]
        )
        if match:
            a, b, operator = match.groups()
            item = {**item, "rule": f"({a}?1:0)+({b}?1:0) {operator} 1"}
        result.append(item)
    return result


def schema_changes(old, new, path):
    fields = new.get("properties", {})
    for name, child in old.get("properties", {}).items():
        if name not in fields:
            yield f"{path}.{name} removed"
        else:
            yield from schema_changes(child, fields[name], f"{path}.{name}")
    for field in sorted(set(new.get("required", [])) - set(old.get("required", []))):
        yield f"{path}.{field} became required"
    for key in sorted(old.keys() | new.keys()):
        if key in {"description", "title", "properties", "required"}:
            continue
        if key in {"items", "additionalProperties"} and all(
            isinstance(s.get(key), dict) for s in (old, new)
        ):
            yield from schema_changes(old[key], new[key], f"{path}[{key}]")
        elif (
            key == "enum"
            and "enum" in old
            and ("enum" not in new or all(value in new[key] for value in old[key]))
        ):
            continue
        elif key == "x-kubernetes-validations" and key in old and key in new:
            adding_ca_source = (
                "kubernetesCACertFrom" not in old.get("properties", {})
                and "kubernetesCACertFrom" in fields
                and "default" not in fields["kubernetesCACertFrom"]
            )
            if normalized_validations(old[key]) != normalized_validations(new[key], adding_ca_source=adding_ca_source):
                yield f"{path}: changed {key}"
        elif key not in old or key not in new or old[key] != new[key]:
            yield f"{path}: changed {key}"


def changes(base, candidate):
    for name, old in base.items():
        if name not in candidate:
            yield f"{name} removed"
            continue
        new = candidate[name]
        for key in ("group", "scope", "names", "conversion"):
            if old.get(key) != new.get(key):
                yield f"{name}: changed {key}"
        versions = {v["name"]: v for v in new["versions"]}
        # With conversion None, a new version must still describe stored objects.
        storage = next(v for v in old["versions"] if v["storage"])
        for added in sorted(versions.keys() - {v["name"] for v in old["versions"]}):
            yield from schema_changes(
                storage["schema"]["openAPIV3Schema"],
                versions[added]["schema"]["openAPIV3Schema"],
                f"{name}/{added}",
            )
        for version in old["versions"]:
            path = f"{name}/{version['name']}"
            updated = versions.get(version["name"])
            if not updated or (version["served"] and not updated["served"]):
                yield f"{path} removed or no longer served"
                continue
            if version.get("subresources") != updated.get("subresources"):
                yield f"{path}: changed subresources"
            yield from schema_changes(
                version["schema"]["openAPIV3Schema"],
                updated["schema"]["openAPIV3Schema"],
                path,
            )


def self_test():
    field = {"type": "string", "enum": ["a", "b"]}

    def roles(item):
        return {"properties": {"roles": {"type": "array", "items": item}}}

    old = roles(field)
    for candidate, reason in [
        ({}, "roles removed"),
        ({**old, "required": ["roles"]}, "became required"),
        (roles({"enum": ["a"], "type": "string"}), "changed enum"),
        ({"properties": {"roles": {"type": "string"}}}, "changed type"),
    ]:
        if not any(
            reason in change for change in schema_changes(old, candidate, "spec")
        ):
            sys.exit(f"expected rejection for {reason}")
    added = {"properties": {**old["properties"], "optional": field}}
    if list(schema_changes(old, added, "spec")):
        sys.exit("rejected an optional field")
    version = {
        "name": "v1",
        "storage": True,
        "served": True,
        "schema": {"openAPIV3Schema": old},
    }
    base = {"example": {"versions": [version]}}
    incompatible = {
        **version,
        "name": "v2",
        "storage": False,
        "schema": {"openAPIV3Schema": {}},
    }
    if not any(
        "v2.roles removed" in change
        for change in changes(base, {"example": {"versions": [version, incompatible]}})
    ):
        sys.exit("accepted an incompatible new version")
    def validation(rule, message="test"):
        return {"x-kubernetes-validations": [{"rule": rule, "message": message}]}

    for op in ("==", "<="):
        before = validation(f"[has(self.a),has(self.b)].filter(x,x==true).size() {op} 1")
        after = f"(has(self.a)?1:0)+(has(self.b)?1:0) {op} 1"
        if list(schema_changes(before, validation(after), "spec")):
            sys.exit("rejected equivalent presence checks")
        for changed in (
            validation(after.replace("self.b", "self.c")),
            validation(after.replace(op, "<=" if op == "==" else "==")),
            validation(after, "other"),
            validation(after + " || true"),
            {},
        ):
            if not list(schema_changes(before, changed, "spec")):
                sys.exit("accepted changed CEL validation")
    guard = "!has(self.disableLocalCAJWT) || !self.disableLocalCAJWT || has(self.kubernetesCACert)"
    existing = validation(guard)
    proposed = validation(guard + " || has(self.kubernetesCACertFrom)")
    proposed["properties"] = {"kubernetesCACertFrom": {"type": "object"}}
    if list(schema_changes(existing, proposed, "spec")):
        sys.exit("rejected optional CA source")
    proposed["properties"]["kubernetesCACertFrom"]["default"] = {}
    if not list(schema_changes(existing, proposed, "spec")):
        sys.exit("accepted defaulted CA source")
    print("CRD compatibility checks passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        self_test()
    elif len(sys.argv) == 3:
        baseline, proposed = map(load, sys.argv[1:])
        differences = list(changes(baseline, proposed))
        if differences:
            sys.exit("\n".join(differences))
        print(
            f"Checked {len(baseline)} existing CRDs against {len(proposed)} candidates"
        )
    else:
        sys.exit("usage: crd-compat.py BASE_DIR NEW_DIR | --self-test")
