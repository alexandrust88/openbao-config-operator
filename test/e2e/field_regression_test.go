//go:build e2e

package e2e

import (
	"encoding/json"
	"fmt"
	"maps"
	"strings"

	. "github.com/onsi/ginkgo/v2"
	. "github.com/onsi/gomega"
)

const (
	fieldNamespace = "e2e-fields"
	fieldChild     = "e2e-field-tenant"
	fieldAuthMount = "e2e-field-auth"
)

type fieldScope struct {
	name, namespace                           string
	entityID, alternateEntityID               string
	groupID, subgroupID, externalGroupID      string
	alternateExternalGroupID, accessor, mfaID string
}

var _ = Describe("runtime field regression", Ordered, func() {
	var scopes []fieldScope
	AfterEach(dumpDiagnosticsOnFailure)
	BeforeAll(func() {
		mustRunStdin(`{"apiVersion":"v1","kind":"Namespace","metadata":{"name":"`+fieldNamespace+`","labels":{"e2e.obco.dev/fields":"true"}}}`, "apply", "-f", "-")
		lifecycleApply("core.obco.dev/v1alpha1", "BaoServer", "", fieldNamespace, map[string]any{
			"address":           baoActiveAddress,
			"caBundle":          map[string]any{"configMapRef": map[string]any{"name": "openbao-ca", "namespace": openbaoNamespace, "key": "ca.crt"}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"e2e.obco.dev/fields": "true"}},
		}, false)
		lifecycleApply("core.obco.dev/v1alpha1", "ClusterBaoConnection", "", fieldNamespace, map[string]any{
			"serverRef":         map[string]string{"name": fieldNamespace},
			"auth":              map[string]any{"kubernetes": map[string]any{"role": "openbao-config-operator", "injectedIdentity": map[string]any{}}},
			"allowedNamespaces": map[string]any{"matchLabels": map[string]string{"e2e.obco.dev/fields": "true"}},
		}, false)
		mustRun("kubectl", "wait", "--for=condition=Ready", "--timeout=3m", "clusterbaoconnections.core.obco.dev/"+fieldNamespace)
		fieldManaged("sys.obco.dev/v1alpha1", "BaoNamespace", fieldChild, "", nil)
		fieldReady(openbaoNamespaceResource, fieldChild)
		lifecycleApply("access.obco.dev/v1alpha1", "AccessLevel", fieldNamespace, "field-reader", map[string]any{"data": []string{"read"}, "metadata": []string{"list"}}, false)
		scopes = []fieldScope{{name: "root"}, {name: "child", namespace: fieldChild}}
		for i := range scopes {
			scope := &scopes[i]
			fieldManaged("sys.obco.dev/v1alpha1", "AuthMount", "field-auth-"+scope.name, scope.namespace, map[string]any{"path": fieldAuthMount, "type": "kubernetes"})
			fieldReady("authmounts.sys.obco.dev", "field-auth-"+scope.name)
			var mounts map[string]struct {
				Accessor string `json:"accessor"`
			}
			Expect(json.Unmarshal([]byte(bao("auth", "list", "-namespace="+scope.namespace, "-format=json")), &mounts)).To(Succeed())
			scope.accessor = mounts[fieldAuthMount+"/"].Accessor
			Expect(scope.accessor).NotTo(BeEmpty())
			for _, suffix := range []string{"entity", "alternate-entity"} {
				name := "field-" + scope.name + "-" + suffix
				fieldManaged("identity.obco.dev/v1alpha1", "IdentityEntity", name, scope.namespace, nil)
				fieldReady("identityentities.identity.obco.dev", name)
				id := bao("read", "-namespace="+scope.namespace, "-field=id", "identity/entity/name/"+name)
				if suffix == "entity" {
					scope.entityID = id
				} else {
					scope.alternateEntityID = id
				}
			}
			for _, suffix := range []string{"group", "subgroup", "external", "alternate-external"} {
				name := "field-" + scope.name + "-" + suffix
				kind := "internal"
				if strings.Contains(suffix, "external") {
					kind = "external"
				}
				fieldManaged("identity.obco.dev/v1alpha1", "IdentityGroup", name, scope.namespace, map[string]any{"type": kind})
				fieldReady("identitygroups.identity.obco.dev", name)
				id := bao("read", "-namespace="+scope.namespace, "-field=id", "identity/group/name/"+name)
				switch suffix {
				case "group":
					scope.groupID = id
				case "subgroup":
					scope.subgroupID = id
				case "external":
					scope.externalGroupID = id
				case "alternate-external":
					scope.alternateExternalGroupID = id
				}
			}
			name := "field-totp-" + scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "MFAMethod", name, scope.namespace, map[string]any{"totp": map[string]any{"issuer": "E2E Fields"}})
			fieldReady("mfamethods.identity.obco.dev", name)
			scope.mfaID = fieldStatusID("mfamethods.identity.obco.dev", name)
			Expect(bao("read", "-namespace="+scope.namespace, "-field=name", "identity/mfa/method/totp/"+scope.mfaID)).To(Equal(name))
		}
	})
	AfterAll(func() {
		for _, resource := range []string{
			"ratelimitquotas.sys.obco.dev", "accessgrants.access.obco.dev", "accesslevels.access.obco.dev",
			"mfaloginenforcements.identity.obco.dev", "oidcassignments.identity.obco.dev", "identitygroupmemberships.identity.obco.dev",
			"identityentityaliases.identity.obco.dev", "identitygroupaliases.identity.obco.dev", "mfamethods.identity.obco.dev",
			"identitygroups.identity.obco.dev", "identityentities.identity.obco.dev", "authmounts.sys.obco.dev", openbaoNamespaceResource,
		} {
			runBestEffort("kubectl", "-n", fieldNamespace, "delete", resource, "--all", "--ignore-not-found", "--wait", "--timeout=3m")
		}
		runBestEffort("kubectl", "delete", "namespace", fieldNamespace, "--ignore-not-found", "--wait", "--timeout=3m")
		runBestEffort("kubectl", "delete", "clusterbaoconnections.core.obco.dev", fieldNamespace, "--ignore-not-found")
		runBestEffort("kubectl", "delete", serverResource, fieldNamespace, "--ignore-not-found")
	})

	It("rejects unsupported namespace selector expressions before any OpenBao write", func() {
		for _, scope := range scopes {
			name := "field-invalid-selector-" + scope.name
			spec := map[string]any{
				"connectionRef": map[string]string{"kind": "ClusterBaoConnection", "name": fieldNamespace},
				"mountPath":     fieldAuthMount, "boundServiceAccountNames": []string{"app"},
				"boundServiceAccountNamespaceSelector": map[string]any{
					"matchLabels":      map[string]string{"team": "a"},
					"matchExpressions": []any{map[string]any{"key": "team", "operator": "In", "values": []string{"a"}}},
				},
			}
			if scope.namespace != "" {
				spec["openbaoNamespace"] = scope.namespace
			}
			manifest, err := json.Marshal(map[string]any{
				"apiVersion": "auth.obco.dev/v1alpha1", "kind": "KubernetesAuthRole",
				"metadata": map[string]string{"name": name, "namespace": fieldNamespace}, "spec": spec,
			})
			Expect(err).NotTo(HaveOccurred())
			for _, validation := range []string{"strict", "false"} {
				output, err := runStdin(string(manifest), "kubectl", "create", "--validate="+validation, "-f", "-")
				Expect(err).To(HaveOccurred())
				Expect(output).To(ContainSubstring("matchExpressions is not supported by OpenBao; use matchLabels"))
			}
			Expect(mustRun("kubectl", "-n", fieldNamespace, "get", "kubernetesauthroles.auth.obco.dev", name, "--ignore-not-found", "-o", "name")).To(BeEmpty())
			Expect(baoAbsent(scope.namespace, "auth/"+fieldAuthMount+"/role/"+name)).To(Succeed())
		}
	})

	It("writes raw identity IDs and auth accessors, updates aliases and removes only selected memberships", func() {
		for _, scope := range scopes {
			entityAlias := "field-entity-alias-" + scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "IdentityEntityAlias", entityAlias, scope.namespace, map[string]any{"aliasName": entityAlias, "entityID": scope.entityID, "mountAccessor": scope.accessor})
			fieldReady("identityentityaliases.identity.obco.dev", entityAlias)
			entityPath := "identity/entity-alias/id/" + fieldStatusID("identityentityaliases.identity.obco.dev", entityAlias)
			Eventually(fieldRead).WithArguments(scope.namespace, entityPath).Should(SatisfyAll(HaveKeyWithValue("canonical_id", scope.entityID), HaveKeyWithValue("mount_accessor", scope.accessor)))
			fieldPatch("identityentityaliases.identity.obco.dev", entityAlias, map[string]any{"entityID": scope.alternateEntityID})
			Eventually(fieldRead).WithArguments(scope.namespace, entityPath).Should(HaveKeyWithValue("canonical_id", scope.alternateEntityID))

			groupAlias := "field-group-alias-" + scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "IdentityGroupAlias", groupAlias, scope.namespace, map[string]any{"aliasName": groupAlias, "groupID": scope.externalGroupID, "mountAccessor": scope.accessor})
			fieldReady("identitygroupaliases.identity.obco.dev", groupAlias)
			groupPath := "identity/group-alias/id/" + fieldStatusID("identitygroupaliases.identity.obco.dev", groupAlias)
			Eventually(fieldRead).WithArguments(scope.namespace, groupPath).Should(SatisfyAll(HaveKeyWithValue("canonical_id", scope.externalGroupID), HaveKeyWithValue("mount_accessor", scope.accessor)))
			fieldPatch("identitygroupaliases.identity.obco.dev", groupAlias, map[string]any{"groupID": scope.alternateExternalGroupID})
			Eventually(fieldRead).WithArguments(scope.namespace, groupPath).Should(HaveKeyWithValue("canonical_id", scope.alternateExternalGroupID))

			entityMember, groupMember := "field-entity-member-"+scope.name, "field-group-member-"+scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "IdentityGroupMembership", entityMember, scope.namespace, map[string]any{"groupID": scope.groupID, "entityID": scope.entityID})
			fieldManaged("identity.obco.dev/v1alpha1", "IdentityGroupMembership", groupMember, scope.namespace, map[string]any{"groupID": scope.groupID, "memberGroupID": scope.subgroupID})
			path := "identity/group/id/" + scope.groupID
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(HaveKeyWithValue("member_entity_ids", ConsistOf(scope.entityID)), HaveKeyWithValue("member_group_ids", ConsistOf(scope.subgroupID))))
			mustRun("kubectl", "-n", fieldNamespace, "delete", "identitygroupmemberships.identity.obco.dev", entityMember, "--wait", "--timeout=3m")
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(HaveKeyWithValue("member_entity_ids", SatisfyAny(BeNil(), BeEmpty())), HaveKeyWithValue("member_group_ids", ConsistOf(scope.subgroupID))))
			mustRun("kubectl", "-n", fieldNamespace, "delete", "identitygroupmemberships.identity.obco.dev", groupMember, "--wait", "--timeout=3m")
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(HaveKeyWithValue("member_group_ids", SatisfyAny(BeNil(), BeEmpty())))
		}
	})

	It("writes and clears raw ID selections in OIDC assignments and MFA enforcement", func() {
		for _, scope := range scopes {
			assignment := "field-assignment-" + scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "OIDCAssignment", assignment, scope.namespace, map[string]any{"entities": []any{map[string]string{"entityID": scope.entityID}}, "groups": []any{map[string]string{"groupID": scope.groupID}}})
			path := "identity/oidc/assignment/" + assignment
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(HaveKeyWithValue("entity_ids", ConsistOf(scope.entityID)), HaveKeyWithValue("group_ids", ConsistOf(scope.groupID))))
			fieldPatch("oidcassignments.identity.obco.dev", assignment, map[string]any{"entities": []any{}, "groups": []any{map[string]string{"groupID": scope.subgroupID}}})
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(HaveKeyWithValue("entity_ids", SatisfyAny(BeNil(), BeEmpty())), HaveKeyWithValue("group_ids", ConsistOf(scope.subgroupID))))

			enforcement := "field-enforcement-" + scope.name
			fieldManaged("identity.obco.dev/v1alpha1", "MFALoginEnforcement", enforcement, scope.namespace, map[string]any{
				"mfaMethods": []any{map[string]string{"methodID": scope.mfaID}}, "authMounts": []any{map[string]string{"mountAccessor": scope.accessor}},
				"entities": []any{map[string]string{"entityID": scope.entityID}}, "groups": []any{map[string]string{"groupID": scope.groupID}},
			})
			path = "identity/mfa/login-enforcement/" + enforcement
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(
				HaveKeyWithValue("mfa_method_ids", ConsistOf(scope.mfaID)), HaveKeyWithValue("auth_method_accessors", ConsistOf(scope.accessor)),
				HaveKeyWithValue("identity_entity_ids", ConsistOf(scope.entityID)), HaveKeyWithValue("identity_group_ids", ConsistOf(scope.groupID))))
			fieldPatch("mfaloginenforcements.identity.obco.dev", enforcement, map[string]any{"entities": []any{}, "groups": []any{}})
			Eventually(fieldRead).WithArguments(scope.namespace, path).Should(SatisfyAll(HaveKeyWithValue("identity_entity_ids", SatisfyAny(BeNil(), BeEmpty())), HaveKeyWithValue("identity_group_ids", SatisfyAny(BeNil(), BeEmpty())), HaveKeyWithValue("auth_method_accessors", ConsistOf(scope.accessor))))
		}
	})

	It("uses raw auth accessors in grants and retains role-scoped quotas through update and drift repair", func() {
		for _, scope := range scopes {
			grant := "field-grant-" + scope.name
			fieldManaged("access.obco.dev/v1alpha1", "AccessGrant", grant, scope.namespace, map[string]any{
				"mountAccessor": scope.accessor, "subjects": []any{map[string]string{"name": "app", "namespace": fieldNamespace}},
				"rules": []any{map[string]string{"mount": "secret", "path": "apps/{sa.name}/*", "level": "field-reader"}}, "tokenTTL": "7m",
			})
			fieldReady("accessgrants.access.obco.dev", grant)
			policy := "grant_" + fieldNamespace + "_" + grant
			role := policy + "_0"
			Eventually(fieldRead).WithArguments(scope.namespace, "auth/"+fieldAuthMount+"/role/"+role).Should(SatisfyAll(
				HaveKeyWithValue("bound_service_account_names", ConsistOf("app")), HaveKeyWithValue("bound_service_account_namespaces", ConsistOf(fieldNamespace)),
				HaveKeyWithValue("token_policies", ConsistOf(policy)), HaveKeyWithValue("token_ttl", float64(420))))
			Expect(bao("read", "-namespace="+scope.namespace, "-field=policy", "sys/policies/acl/"+policy)).To(ContainSubstring("identity.entity.aliases." + scope.accessor + ".metadata.service_account_name"))

			quota, target := "field-quota-"+scope.name, "auth/"+fieldAuthMount
			if scope.namespace != "" {
				target = scope.namespace + "/" + target
			}
			fieldManaged("sys.obco.dev/v1alpha1", "RateLimitQuota", quota, "", map[string]any{"path": target, "role": role, "rate": "7.5", "interval": "9s", "blockInterval": "2s", "inheritable": false})
			path := "sys/quotas/rate-limit/" + quota
			Eventually(fieldRead).WithArguments("", path).Should(SatisfyAll(HaveKeyWithValue("path", target+"/"), HaveKeyWithValue("role", role), HaveKeyWithValue("rate", float64(7.5)), HaveKeyWithValue("interval", float64(9)), HaveKeyWithValue("block_interval", float64(2))))
			fieldPatch("ratelimitquotas.sys.obco.dev", quota, map[string]any{"rate": "13", "interval": "12s", "blockInterval": nil})
			Eventually(fieldRead).WithArguments("", path).Should(SatisfyAll(HaveKeyWithValue("path", target+"/"), HaveKeyWithValue("role", role), HaveKeyWithValue("rate", float64(13)), HaveKeyWithValue("interval", float64(12)), HaveKeyWithValue("block_interval", float64(0))))
			bao("write", path, "path="+target, "role="+role, "rate=99", "interval=17")
			Eventually(fieldRead).WithArguments("", path).Should(SatisfyAll(HaveKeyWithValue("path", target+"/"), HaveKeyWithValue("role", role), HaveKeyWithValue("rate", float64(13)), HaveKeyWithValue("interval", float64(12))))
		}
	})
})

func fieldManaged(apiVersion, kind, name, namespace string, fields map[string]any) {
	spec := map[string]any{"connectionRef": map[string]string{"kind": "ClusterBaoConnection", "name": fieldNamespace}, "deletionPolicy": "Delete"}
	if namespace != "" {
		spec["openbaoNamespace"] = namespace
	}
	maps.Copy(spec, fields)
	lifecycleApply(apiVersion, kind, fieldNamespace, name, spec, true)
}

func fieldReady(resource, name string) { lifecycleReady(fieldNamespace, resource, name) }

func fieldStatusID(resource, name string) string {
	id := mustRun("kubectl", "-n", fieldNamespace, "get", resource, name, "-o", "jsonpath={.status.id}")
	Expect(id).NotTo(BeEmpty())
	return id
}

func fieldPatch(resource, name string, spec map[string]any) {
	raw, err := json.Marshal(map[string]any{"spec": spec})
	Expect(err).NotTo(HaveOccurred())
	mustRun("kubectl", "-n", fieldNamespace, "patch", resource, name, "--type=merge", "-p", string(raw))
}

func fieldRead(namespace, path string) (map[string]any, error) {
	raw, err := baoRun("read", "-namespace="+namespace, "-format=json", path)
	if err != nil {
		return nil, err
	}
	var response struct {
		Data map[string]any `json:"data"`
	}
	if err := json.Unmarshal([]byte(raw), &response); err != nil {
		return nil, fmt.Errorf("decode %s: %w", path, err)
	}
	return response.Data, nil
}
