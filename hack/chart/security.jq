def resources($kind): .[] | select(.kind == $kind);
def manager: "operator-openbao-config-operator-manager";
def secrets:
  [.[] | select(.kind == "Role" or .kind == "ClusterRole") as $role |
    $role.rules[] | select(.resources | index("secrets")) |
    [$role.kind, $role.metadata.namespace, $role.metadata.name, .apiGroups, .resources, (.verbs | sort), .resourceNames]] | sort;
def expected:
  ["create","get","list","update","watch"] as $verbs |
  if $profile == "default" then
    [["ClusterRole",null,manager,[""],["secrets"],$verbs,null]]
  else
    [["Role","team-a",manager,[""],["secrets"],$verbs,null],
     ["Role","openbao-system",manager,[""],["secrets"],["get"],["openbao-config-operator-hash-key"]],
     ["Role","openbao-system",manager,[""],["secrets"],["create"],null]] | sort
  end;

def bindings:
  [.[] | select(.kind == "RoleBinding" or .kind == "ClusterRoleBinding") |
    [.roleRef.kind, .metadata.namespace, .roleRef.name, .subjects]] | sort;
def expectedBindings:
  [{kind:"ServiceAccount", name:"operator-openbao-config-operator", namespace:"openbao-system"}] as $sa |
  [["ClusterRole",null,manager,$sa],
   ["ClusterRole",null,"operator-openbao-config-operator-metrics-auth",$sa],
   ["Role","openbao-system","operator-openbao-config-operator-leader-election",$sa]] +
  (if $profile == "scoped" then [["Role","openbao-system",manager,$sa],["Role","team-a",manager,$sa]] else [] end) | sort;

(bindings == expectedBindings) and
(secrets == expected) and
(all(.[] | .rules[]?; ([.verbs[], .resources[]?, .apiGroups[]?] | index("*")) == null)) and
([resources("ServiceAccount") | .automountServiceAccountToken] == [false]) and
([resources("NetworkPolicy") | .spec.policyTypes | sort] == [["Egress","Ingress"]]) and
([resources("Deployment")] | length == 1) and
(resources("Deployment").spec.template |
  .metadata.labels as $labels | .spec |
  .automountServiceAccountToken == true and
  (.hostPID != true and .hostIPC != true and .hostNetwork != true) and
  all(.volumes[]?; has("hostPath") | not) and
  any(.topologySpreadConstraints[]; .topologyKey == "kubernetes.io/hostname" and .maxSkew == 1 and
      (.labelSelector.matchLabels as $selector | ($selector | length > 0) and ($labels | contains($selector)))) and
  .securityContext.runAsNonRoot == true and
  .securityContext.runAsUser == 65532 and .securityContext.runAsGroup == 65532 and
  .securityContext.seccompProfile.type == "RuntimeDefault" and
  (.containers | length > 0) and
  all((.containers[], .initContainers[]?); .securityContext |
    .runAsNonRoot == true and .privileged == false and .allowPrivilegeEscalation == false and
    .readOnlyRootFilesystem == true and .seccompProfile.type == "RuntimeDefault" and
    .capabilities.drop == ["ALL"] and (.capabilities.add | length == 0)))
