"""Route pull requests to affected integration labs and run all profiles nightly."""
from fnmatch import fnmatchcase
import json
import subprocess
import sys

SQL = ["db-postgresql", "db-mysql", "db-mariadb"]
DATABASES = SQL + ["db-cassandra", "db-influxdb", "db-valkey"]
IDENTITY = ["identity", "authentik", "zitadel", "ldap", "groups"]
DIRECTORIES = ["ldap", "freeipa"]
DEFAULT = ["applications"] + IDENTITY + ["freeipa", "ownership", "audit", "rabbitmq", "transit", "eso", "pki"] + DATABASES
DB_FILES = {
    "common.py": DATABASES,
    "provider_utils.py": ["applications"] + DATABASES,
    "sql_common.py": SQL,
    "postgresql_lifecycle.py": ["db-postgresql"],
    **{profile[3:] + ".py": [profile] for profile in DATABASES},
    **{profile[3:] + ".yaml": [profile] for profile in SQL},
}


def for_path(path):
    if path in ("hack/ci/lab-profiles-test.py", "hack/lab/test_kubectl.py"):
        return []
    if path.startswith("test/lab/"):
        suite = path.split("/", 3)[2]
        if suite in ("hsm", "nethsm", "saas"):
            return []  # Dedicated crypto and protected SaaS workflows.
        if suite == "database":
            return DATABASES
        if suite == "provider":
            return ["authentik", "zitadel"]
        return [suite] if suite in DEFAULT else DEFAULT
    if path.startswith(("gitops/scenarios/", "hack/lab/scenarios/", "test/chainsaw/")) or path in (
            "hack/ci/docker-mirror.sh", "hack/ci/kind-mirror.sh",
            "gitops/flux/flux-instance.yaml", "gitops/flux/bootstrap/source.yaml", "hack/lab/gitops/flux.py", "hack/lab/gitops/common.py"):
        return ["applications"]
    if path in ("Makefile", "hack/e2e/openbao.yaml", "hack/e2e/openbao-auth.yaml",
                "hack/e2e/check-kind.sh", "hack/e2e/check-report.py", "test/kind/.chainsaw.yaml"):
        return DEFAULT
    if path.startswith(("internal/engine/", "hack/lab/ownership/", "examples/kind/ownership/")):
        return ["ownership"]
    if path.startswith(("hack/lab/groups/", "examples/kind/groups/")):
        return ["groups"]
    if path in ("hack/lab/install-chart.sh", "hack/lab/charts.sha256", "hack/lab/test_chart_pins.py"):
        return ["authentik", "eso", "pki"]
    if path.startswith(("hack/lab/hsm/", "hack/lab/nethsm/", "hack/lab/gitops/")):
        return []
    if path.startswith("hack/lab/databases/"):
        return DB_FILES.get(path.removeprefix("hack/lab/databases/"), DEFAULT)
    if path.startswith(("api/", "internal/controller/", "config/crd/bases/")):
        name = path.rsplit("/", 1)[-1].split(".obco.dev_")[-1]
        # Exercise shared resources in the root and child credentials scenarios on PRs.
        if name.startswith(("authmount", "secretsmount", "baonamespace", "baoserver", "baoconnection")) or (
                path.startswith("internal/controller/core/") and name.startswith(("connection_", "server_"))):
            return ["applications"]
        if name.startswith(("approle", "certauth", "ssh", "totp", "mfa", "oidc", "radius", "userpass")):
            return ["applications"]
        if name.startswith("identityentit"):
            return ["applications"] + IDENTITY + ["freeipa"]
        for prefix, profiles in (("kubernetesauth", ["applications", "rabbitmq", "transit", "eso", "pki"]),
                                 ("rabbitmq", ["rabbitmq"]), ("jwt", IDENTITY), ("database", DATABASES), ("audit", ["audit"]),
                                 ("pki", DIRECTORIES + ["pki"]), ("ldap", DIRECTORIES),
                                 ("passwordpolic", ["ownership"]), ("aclpolic", DIRECTORIES + ["groups", "applications"]), ("transit", DIRECTORIES + ["transit"])):
            if name.startswith(prefix):
                return profiles
        return IDENTITY + ["freeipa"] if "/identity/" in path or "/identity.obco.dev_" in path else []
    for patterns, profiles in (
        (("hack/lab/authentik.py", "hack/lab/authentik/*", "hack/lab/test_authentik.py"), ["authentik"]),
        (("hack/lab/zitadel.py", "hack/lab/zitadel/*", "hack/lab/test_zitadel.py"), ["zitadel"]),
        (("hack/lab/saas/jwt_*.py",), ["authentik", "zitadel"]),
        (("hack/lab/saas/operator_lab.py",), ["applications"] + IDENTITY + ["eso"]),
        (("hack/lab/saas/browser.mjs",), ["authentik", "zitadel", "ldap", "groups"]),
        (("hack/lab/saas/*",), []),
        (("hack/lab/browser/*", ".github/actions/browser-deps/*"), IDENTITY),
        (("hack/lab/keycloak.yaml",), ["identity", "ldap", "groups"]),
        (("hack/lab/keycloak*", "hack/lab/test_keycloak*", "hack/lab/identity-*.sh"), ["identity"]),
        (("hack/lab/rabbitmq/*", "examples/kind/rabbitmq/*"), ["rabbitmq"]),
        (("hack/lab/audit/*", "examples/kind/audit/*"), ["audit"]),
        (("hack/lab/freeipa/*", "examples/kind/freeipa/*"), ["freeipa"]),
        (("hack/lab/plugins/build-image.sh", "hack/lab/plugins/rollout.py", "hack/lab/plugins/plugins.sha256"), DIRECTORIES + ["applications"]),
        (("hack/lab/combined/*", "examples/kind/combined/*", "examples/kind/ldap/simple/*",
          "hack/lab/plugins/*"), DIRECTORIES),
        (("hack/lab/*transit*", "examples/apps/transit/*"), ["transit"]),
        (("hack/lab/eso*", "hack/lab/test_eso.py", "examples/recipes/generated-credentials/*"), ["eso"]),
        (("hack/lab/*kind_coverage.py",), ["ldap", "groups", "pki"]),
        (("examples/kind/pki/*", "hack/lab/pki*", "hack/lab/test_pki.py"), ["pki"]),
        (("examples/kind/ldap/*", "hack/lab/federation/*"), ["ldap"]),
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
        paths = changed.decode(errors="surrogateescape").split("\0")[:-1]
        if "inventory/tools.mk" in paths:
            diff = subprocess.check_output(["git", "diff", "-U0", "HEAD^1", "HEAD", "--", "inventory/tools.mk"])
            if not diff or any(line.startswith((b"+KIND_", b"-KIND_", b"+CHAINSAW_", b"-CHAINSAW_"))
                               for line in diff.splitlines()):
                return DEFAULT
        if "Makefile" in paths:
            diff = subprocess.check_output(["git", "diff", "-U0", "HEAD^1", "HEAD", "--", "Makefile"])
            if not any(b"lab-" in line or b"hack/lab/" in line for line in diff.splitlines()):
                paths.remove("Makefile")
                if not paths:
                    return []
        return affected(paths)
    return DEFAULT


if __name__ == "__main__":
    selected = profiles(*sys.argv[1:])
    print("profiles=" + json.dumps(selected))
    print("browser=" + json.dumps(bool(set(IDENTITY).intersection(selected))))
