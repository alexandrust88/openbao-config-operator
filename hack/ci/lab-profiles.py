"""Route pull requests to affected integration labs and run all profiles nightly."""
from fnmatch import fnmatchcase
import json
import subprocess
import sys

SQL = ["db-postgresql", "db-mysql", "db-mariadb"]
DATABASES = SQL + ["db-cassandra", "db-influxdb", "db-valkey"]
IDENTITY = ["identity", "authentik", "zitadel"]
DEFAULT = IDENTITY + ["transit", "eso", "pki", "ldap"] + DATABASES
DB_FILES = {
    "common.py": DATABASES,
    "provider_utils.py": DATABASES,
    "sql_common.py": SQL,
    "postgresql_lifecycle.py": ["db-postgresql"],
    **{profile[3:] + ".py": [profile] for profile in DATABASES},
    **{profile[3:] + ".yaml": [profile] for profile in SQL},
}


def for_path(path):
    if path in ("hack/lab/install-chart.sh", "hack/lab/charts.sha256", "hack/lab/test_chart_pins.py"):
        return ["authentik", "eso", "pki"]
    if path.startswith(("hack/lab/hsm/", "hack/lab/nethsm/", "hack/lab/gitops/")):
        return []
    if path.startswith("hack/lab/databases/"):
        return DB_FILES.get(path.removeprefix("hack/lab/databases/"), DEFAULT)
    if path.startswith(("api/", "internal/controller/")):
        name = path.rsplit("/", 1)[-1]
        for prefix, profiles in (("jwt", IDENTITY), ("database", DATABASES), ("pki", ["pki"]),
                                 ("ldap", ["ldap"]), ("transit", ["transit"])):
            if name.startswith(prefix):
                return profiles
        return IDENTITY if "/identity/" in path else []
    for patterns, profiles in (
        (("hack/lab/authentik.py", "hack/lab/authentik/*", "hack/lab/test_authentik.py"), ["authentik"]),
        (("hack/lab/zitadel.py", "hack/lab/zitadel/*", "hack/lab/test_zitadel.py"), ["zitadel"]),
        (("hack/lab/provider-test.sh", "hack/lab/saas/operator_lab.py", "hack/lab/saas/jwt_*.py",
          "hack/lab/saas/browser.mjs"), ["authentik", "zitadel"]),
        (("hack/lab/saas/*",), []),
        (("hack/lab/browser/*", ".github/actions/browser-deps/*"), IDENTITY),
        (("hack/lab/identity-up.sh", "hack/lab/keycloak.yaml"), ["identity", "eso"]),
        (("hack/lab/keycloak*", "hack/lab/test_keycloak*", "hack/lab/identity-*.sh"), ["identity"]),
        (("hack/lab/*transit*", "examples/apps/transit/*"), ["transit"]),
        (("hack/lab/eso*", "hack/lab/test_eso.py", "examples/recipes/generated-credentials/*"), ["eso"]),
        (("hack/lab/pki*", "hack/lab/test_pki.py"), ["pki"]),
        (("hack/lab/plugins/*",), ["ldap"]),
        (("hack/lab/*database*", "hack/lab/test_postgresql*", "gitops/databases/chart/*"), DATABASES),
    ):
        if any(fnmatchcase(path, pattern) for pattern in patterns):
            return profiles
    if path.startswith(("hack/lab/", "hack/ci/lab-profiles", ".github/workflows/lab.yml")):
        return DEFAULT
    return []


def affected(paths):
    selected = {profile for path in paths for profile in for_path(path)}
    return [profile for profile in DEFAULT if profile in selected] if paths else DEFAULT


def profiles(event, requested):
    if event == "workflow_dispatch":
        if requested == "all":
            return DEFAULT
        if requested not in DEFAULT:
            raise ValueError("unknown lab profile")
        return [requested]
    if event == "pull_request":
        changed = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", "HEAD^1", "HEAD"])
        return affected(changed.decode(errors="surrogateescape").split("\0")[:-1])
    return DEFAULT


if __name__ == "__main__":
    print("profiles=" + json.dumps(profiles(*sys.argv[1:])))
