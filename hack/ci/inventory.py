"""List public pins and configuration references without evaluating or dumping the environment."""
import json
from pathlib import Path
import re
import subprocess


def inventory():
    data = {"release": json.loads(Path("inventory/releases.json").read_text()), "tools": {}}
    pins = {"inventory/tools.mk", "inventory/quality.pins"}
    for path in pins:
        for line in Path(path).read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            match = re.fullmatch(r"(\w+_(?:VERSION|IMAGE|SHA256(?:_\w+)?))(?: \?= |=)([\w./:@-]+)", line)
            if not match or match[1] in data["tools"]:
                raise ValueError(f"{path}: invalid or duplicate tool pin")
            data["tools"][match[1]] = match[2]

    patterns = {
        "actions": r"^\s*(?:- )?uses: ([\w./-]+@[0-9a-f]{40})",
        "images": r"([\w./-]+(?::[\w.-]+)?@sha256:[a-f0-9]{64})",
        "variables": r"^\s*(?:export |readonly )?([A-Z][A-Z_0-9]+)\s*(?:[?:]?=|: )",
        "environment": r"""\bos\.(?:Getenv\(|LookupEnv\(|getenv\(|environ(?:\.get\(|\[))["']([A-Za-z_]\w*)["']""",
        "github": r"\b((?:vars|secrets)\.[A-Za-z0-9_]+)\b",
    }
    refs = {name: {} for name in patterns}
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "Makefile", "*Dockerfile*",
                                     "*.sh", "*.mk", "*.yml", "*.yaml", "*.py", "*.go"], text=True)
    actions = {str(f) for f in Path(".github/actions").glob("*/action.yml")}
    for path in sorted(set(files.split("\0")) | pins | actions):
        source = Path(path)
        if not source.is_file() or source.is_symlink():
            continue
        if path.startswith(("config/crd/", "charts/openbao-config-operator/templates/crds/")):
            continue
        text = source.read_text()
        if source.suffix == ".sh":
            for key in set(re.findall(r"\$\{([A-Z][A-Z_0-9]*)(?=[:?+}-])", text)):
                refs["environment"].setdefault(key, []).append(path)
        for name, pattern in patterns.items():
            if name in {"actions", "github"} and not path.startswith(".github/"):
                continue
            if name == "variables" and source.suffix == ".go":
                continue
            for value in set(re.findall(pattern, text, re.M)):
                refs[name].setdefault(value, []).append(path)
    return {**data, **refs}


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2, sort_keys=True))
