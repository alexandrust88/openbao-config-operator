"""Offline checks for the same manifests and browser paths used in kind."""
import json
import unittest
from unittest.mock import Mock, patch

import federate as f


class Federation(unittest.TestCase):
    def test_only_directory_users_and_read_only_bind(self):
        realm_secret, deployment, _ = f.keycloak()
        realm = json.loads(realm_secret["stringData"]["obco-lab-realm.json"])
        self.assertNotIn("users", realm)
        self.assertNotIn("groups", realm)
        self.assertFalse(realm["registrationAllowed"])
        client, = realm["clients"]
        self.assertFalse(client["directAccessGrantsEnabled"])
        self.assertEqual(client["redirectUris"], [f.oidc.CALLBACK])
        provider, = realm["components"]["org.keycloak.storage.UserStorageProvider"]
        settings = provider["config"]
        self.assertEqual(settings["editMode"], ["READ_ONLY"])
        self.assertEqual(settings["connectionUrl"], ["ldaps://lab-ldap.obco-lab-identity.svc:6360"])
        self.assertEqual(settings["bindDn"], ["uid=federation,ou=services,dc=example,dc=org"])
        mappers = provider["subComponents"]["org.keycloak.storage.ldap.mappers.LDAPStorageMapper"]
        groups, = [item["config"] for item in mappers if item["providerId"] == "group-ldap-mapper"]
        self.assertEqual(groups["membership.ldap.attribute"], ["member"])
        self.assertEqual(groups["membership.attribute.type"], ["DN"])
        pod = deployment["spec"]["template"]["spec"]
        env = {v["name"]: v["valueFrom"]["secretKeyRef"] for v in pod["containers"][0]["env"] if "valueFrom" in v}
        self.assertEqual(env["LDAP_BIND_CREDENTIAL"], {"name": "lab-ldap-reader", "key": "password"})
        tls, = [v["secret"] for v in pod["volumes"] if v["name"] == "ldap-ca"]
        self.assertEqual(tls["items"], [{"key": "tls.crt", "path": "ca.pem"}])

    def test_namespace_and_role_aliases(self):
        templates = f.manifests(*sorted(f.EXAMPLES.glob("*.yaml")))
        seen = set()
        for tenant in f.identity.TENANTS:
            objects = f.resources(templates, tenant)
            by_id = {}
            for obj in objects:
                name, spec = obj["metadata"]["name"], obj["spec"]
                key = (obj["kind"], name)
                self.assertNotIn(key, seen)
                seen.add(key)
                by_id[key] = spec
                self.assertEqual(spec.get("openbaoNamespace"), None if tenant == "root" else "lab-" + tenant)
            base = "ldap-oidc-" + tenant
            self.assertEqual(by_id["JWTAuthConfig", base]["boundIssuer"], f.identity.ISSUER)
            self.assertEqual(by_id["KVSecret", base]["dataFrom"][0]["secretRef"]["name"], base)
            session = by_id["ACLPolicy", base + "-session"]
            self.assertEqual(session["accessorRefs"]["keycloak"]["authMountRef"]["name"], base)
            self.assertIn("${accessor:keycloak}.metadata.ldap_uid", session["policy"])
            for role, areas in f.ROLES.items():
                name, group = base + "-" + role, tenant + "-" + role
                binding = by_id["JWTAuthRole", name]
                self.assertEqual(binding["boundClaims"], {"groups": [group]})
                self.assertNotIn("tokenPolicies", binding)
                self.assertTrue(binding["tokenNoDefaultPolicy"])
                alias = by_id["IdentityGroupAlias", name]
                self.assertEqual(alias["aliasName"], group)
                self.assertEqual(alias["groupRef"]["name"], name)
                membership = by_id["IdentityGroupMembership", name]
                self.assertEqual(membership["memberGroupRef"]["name"], name)
                self.assertEqual(membership["groupRef"]["name"], base + "-session")
                policy = by_id["ACLPolicy", name]["policy"]
                writes = {line.split("/")[2] for line in policy.splitlines() if '"update"' in line}
                self.assertEqual(writes, areas)

    def test_wrong_role_requires_claim_rejection(self):
        bao = Mock()
        credentials = {"alpha-developer": "fixture"}
        for error, rejected in (("claim does not match any associated bound claim values", True),
                                ("invalid_grant", False)):
            with patch.object(f.oidc, "browser_auth", return_value=(400, {"errors": [error]})):
                args = (bao, {}, credentials, "alpha", "beta", "admin", "alpha-developer")
                if rejected:
                    f.login(*args, deny=True)
                else:
                    with self.assertRaisesRegex(RuntimeError, "binding denial"):
                        f.login(*args, deny=True)

    def test_incorrect_access_still_revokes_session(self):
        bao = Mock()
        bao.request.side_effect = [(200, {"data": {"data": {"value": "alpha"}}}), (200, {}), (204, {})]
        auth = {"client_token": "fixture", "entity_id": "entity",
                "metadata": {"role": "developer", "ldap_uid": "alpha-developer", "oidc_issuer": f.identity.ISSUER},
                "identity_policies": ["ldap-oidc-session", "ldap-oidc-developer"]}
        with self.assertRaisesRegex(RuntimeError, "write platform"):
            f.check_access(bao, "alpha", "beta", "developer", auth)
        self.assertEqual(bao.request.call_args.args[1:3], ("POST", "auth/token/revoke-self"))

    def test_default_role_checks_claims_and_revokes_wrong_identity(self):
        bao = Mock()
        bao.request.return_value = (204, {})
        auth = {"client_token": "fixture",
                "metadata": {"role": "developer", "ldap_uid": "beta-developer", "oidc_issuer": f.identity.ISSUER}}
        with patch.object(f.oidc, "browser_auth", return_value=(200, {"auth": auth})) as browser:
            with self.assertRaisesRegex(RuntimeError, "directory claims"):
                f.login(bao, {}, {"alpha-developer": "fixture"}, "alpha", "beta", "developer", "alpha-developer")
        self.assertEqual(browser.call_args.args[3], "")
        self.assertEqual(bao.request.call_args.args[1:3], ("POST", "auth/token/revoke-self"))

    def test_each_referenced_secret_triggers_rollout(self):
        kube = Mock()
        versions = dict.fromkeys(("ldap-oidc-realm", "ldap-oidc-client", "lab-ldap-reader", "lab-ldap-tls"), "1")
        kube.run.side_effect = lambda *args: versions[args[4]]
        _, deployment, _ = f.keycloak()
        template = deployment["spec"]["template"]
        f.stamp_versions(kube, deployment)
        self.assertEqual(len(template["metadata"]["annotations"]), len(versions))
        for name in versions:
            before = dict(template["metadata"]["annotations"])
            versions[name] = "2"
            f.stamp_versions(kube, deployment)
            self.assertEqual(template["metadata"]["annotations"], {**before, "obco.dev/version-" + name: "2"})
        self.assertTrue(all(call.args[-1] == "jsonpath={.metadata.resourceVersion}" for call in kube.run.call_args_list))
        versions["lab-ldap-reader"] = ""
        with self.assertRaisesRegex(RuntimeError, "resourceVersion"):
            f.stamp_versions(kube, deployment)

    def test_existing_unrelated_keycloak_is_preserved(self):
        with patch.object(f.oidc, "Kube") as kube:
            kube.return_value.run.return_value = '{"metadata":{}}'
            with self.assertRaisesRegex(RuntimeError, "fresh kind"):
                f.deploy()
            kube.return_value.apply.assert_not_called()
