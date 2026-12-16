import os
import unittest
from unittest.mock import Mock, patch

import freeipa_operator as ipa


class FreeIPATests(unittest.TestCase):
    def test_scoped_bind_and_acl_references(self):
        for tenant in ipa.identity.TENANTS:
            objects = ipa.resources(tenant, "public-ca")
            self.assertFalse(any(item["kind"].startswith("LDAPSecrets") for item in objects))
            for item in objects:
                spec = item["spec"]
                self.assertEqual(spec.get("openbaoNamespace"), None if tenant == "root" else "lab-" + tenant)
                if item["kind"] == "LDAPAuthConfig":
                    self.assertEqual(spec["certificate"], "public-ca")
                    self.assertEqual(spec["bindPassSecretRef"]["name"], "lab-freeipa-reader")
                    self.assertEqual(spec["policyRefs"][0]["name"], tenant + "-lab-ldap-inspect")
                if item["kind"] == "ACLPolicy":
                    self.assertNotIn("lab-ldap-secrets", spec["policy"])
                    if spec["name"] == "freeipa-folders":
                        self.assertEqual(spec["accessorRefs"]["directory"]["authMountRef"]["name"],
                                         tenant + "-lab-freeipa-auth")
            self.assertEqual({o["spec"]["name"] for o in objects if o["kind"] == "LDAPAuthGroup"},
                             {"personal"} | {"team-" + tenant + "-" + role for role in ipa.install.ROLES})

    def test_shared_cluster_only_reapplies_identical_resources(self):
        for tenant in ipa.identity.TENANTS:
            ldap = {(item["kind"], item["metadata"]["name"]): item
                    for item in ipa.install.resources(tenant, "public-ca", "client")}
            objects = ipa.resources(tenant, "public-ca")
            for item in objects:
                key = item["kind"], item["metadata"]["name"]
                if key in ldap:
                    self.assertEqual(ldap[key], item)
                spec = item["spec"]
                if item["kind"].startswith("LDAPAuth") or (item["kind"] == "IdentityEntityAlias" and "mountPath" in spec):
                    self.assertEqual(spec["mountPath"], "lab-freeipa")
                if "mountRef" in spec:
                    self.assertEqual(spec["mountRef"]["name"], tenant + "-lab-freeipa-auth")
            policies = {o["spec"]["name"] for o in objects if o["kind"] == "ACLPolicy"}
            for item in objects:
                self.assertTrue(set(item["spec"].get("policies", [])) <= policies)

    def test_plugin_reuse_does_not_replace_helm_owned_plugin(self):
        for shared in ("true", "false"):
            with patch.dict(os.environ, {"LAB_LDAP_INSTALLED": shared}), \
                    patch.object(ipa.identity, "kube", return_value="-----BEGIN CERTIFICATE-----"), \
                    patch.object(ipa, "auth_plugin") as plugin, patch.object(ipa, "resources", return_value=[]), \
                    patch.object(ipa.install, "apply_tenants") as tenants, patch.object(ipa.install, "apply_resources"):
                ipa.deploy()
                tenants.assert_called_once_with([] if shared == "true" else [plugin.return_value])
                self.assertEqual(plugin.call_count, int(shared == "false"))

    def test_freeipa_login_uses_its_own_mount(self):
        bao = Mock()
        auth = {"client_token": object(), "policies": ["ldap-session", "ldap-inspect", "freeipa-admin"],
                "identity_policies": ["freeipa-folders"]}
        bao.request.side_effect = [(200, {"auth": auth}), (204, {})]
        with ipa.verify.login(bao, "alpha", "alpha-admin", None, mount=ipa.MOUNT):
            self.assertEqual(bao.request.call_args.args[2], "auth/lab-freeipa/login/alpha-admin")

    def test_refuse_an_extra_role(self):
        with patch.object(ipa.verify, "login") as login:
            login.return_value.__enter__.return_value = (object(), {"freeipa-admin", "ldap-developer"})
            with self.assertRaisesRegex(RuntimeError, "group mapping"):
                ipa.check_users(Mock(), {"root-admin": None})
