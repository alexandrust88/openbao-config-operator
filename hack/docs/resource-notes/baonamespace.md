BaoNamespace configures a child of the connection's target namespace. Its metadata is distinct
from the Kubernetes Namespace containing this resource. The default Orphan retains the remote
namespace; Delete requires the destructive-delete annotation and may wait for asynchronous cleanup.

### Status and recovery

| Field | Meaning |
| --- | --- |
| `id` | The namespace accessor returned by OpenBao; it is not the namespace UUID. |
| `namespaceUUID` | The remote namespace UUID, when returned. This is observed identity, not an independently trusted adoption pin. |
| `remotePath` | The server-reported namespace path. `status.path` instead identifies the API request path used to manage it. |
| `locked`, `tainted` | Optional server observations. Omitted means unknown; false means the server reported false. |

The supported response does not supply a separate parent UUID or namespace seal state, so these
are not inferred from the path or the server's health. Status is the last observation; it is not
an audit history or a reason to edit the recorded identity manually.

Require Ready and Synced to describe the current generation. `ReconcileInProgress` while deleting
means OpenBao is still removing the namespace. A child-namespace refusal requires deleting or
retaining those children deliberately before deleting their parent. `NamespaceChanged` or
`ServerChanged` means the connection no longer resolves to the acquired location: restore the
intended connection rather than clearing status to suppress the check.
