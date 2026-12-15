A BaoConnection selects a platform-managed BaoServer and an authentication method.
The server must admit the Kubernetes namespace of this connection. Credential and CA references
must satisfy the reference rules described in the fields below.

Namespaced connections use their configured identity, never the operator's own ServiceAccount.
Use a ClusterBaoConnection when platform administrators deliberately need injected identity.
The authentication namespace identifies where login happens; the target namespace identifies where
configuration requests run. They need not be the same.

Ready/authenticated status proves the connection checks succeeded. It does not grant access to
every OpenBao endpoint: each managed resource can still report PermissionDenied. The OpenBao
policy attached to the identity is the effective capability boundary.

Delete dependent managed resources while the operator runs before deleting their connection and
server. In-use finalizers preserve those dependencies for cleanup; uninstalling the operator first
prevents it from completing that cleanup.

### Status and recovery

`Ready=True` must describe the current `metadata.generation`. Connections have no `Synced`
condition. `authenticated` records a successful login and token lookup; `version`, `sealed` and
`standby` describe the last server state used by the connection check. `lastProbeTime` changes
when that status changes, so it is not a heartbeat or a promise that the manager is still running.

| Result | Meaning and next action |
| --- | --- |
| Current `Ready=True`, `authenticated=true` | The configured identity authenticated. Verify the managed resource's conditions for endpoint permissions. |
| `Ready=False` | Follow the condition reason and message: check server admission, the credential reference and the authentication role. Do not replace a tenant identity with the operator's identity to bypass denial. |
| Ready refers to an older generation | The new connection configuration has not passed its check. Wait for the current generation or investigate the latest failure. |
