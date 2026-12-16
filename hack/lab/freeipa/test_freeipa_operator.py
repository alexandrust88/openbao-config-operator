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
                    if spec["name"] == "ldap-folders":
                        self.assertEqual(spec["accessorRefs"]["directory"]["authMountRef"]["name"],
                                         tenant + "-lab-ldap-auth")
            self.assertEqual({o["spec"]["name"] for o in objects if o["kind"] == "LDAPAuthGroup"},
                             {"personal"} | {"team-" + tenant + "-" + role for role in ipa.install.ROLES})

    def test_refuse_an_extra_role(self):
        with patch.object(ipa.verify, "login") as login:
            login.return_value.__enter__.return_value = (object(), {"ldap-admin", "ldap-developer"})
            with self.assertRaisesRegex(RuntimeError, "group mapping"):
                ipa.check_users(Mock(), {"root-admin": None})
