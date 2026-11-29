KVSecretMetadata manages KV v2 metadata, not secret values. Create the KV v2 mount first.
The connection needs access to the metadata path and, when required to resolve metadata CAS,
the mount configuration. The operator preserves omitted custom metadata and writes ownership
markers; an explicitly set custom-metadata map replaces the managed map.

### Status and recovery

| Field | Meaning |
| --- | --- |
| `dataVersion` | Latest data version reported by the metadata read; zero can mean that no secret data has been written. |
| `metadataVersion` | Metadata revision used by OpenBao's metadata CAS mechanism, when the server reports it. |
| `remoteCreatedTime` | Creation time reported by OpenBao, normalised to UTC with microsecond precision. |
| `path`, `openbaoNamespace`, `serverID` | The acquired API path, namespace and OpenBao cluster. |

An omitted observed field means that the response did not supply a usable value. It does not mean
zero, false or an empty secret. Versions are public counters, not secret values or content hashes.
They describe the last successful observation, not a continuous guarantee that no other writer
has changed the secret since then.

Require Ready and Synced to be true for the current generation. With Observe, an existing object
may be Ready while Synced reports Drifted; choose whether to change the spec, the remote metadata,
or the management policy. A PermissionDenied result requires metadata/config ACL review. A CAS
failure should be investigated for competing metadata writers; disabling CAS is not a prerequisite
for this resource.

Deleting with `deletionPolicy: Delete` destroys all data versions and requires the destructive-delete
annotation. The default Orphan retains them. Status versions do not authorise a destructive delete.
