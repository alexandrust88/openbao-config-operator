The connection needs access to an existing Transit mount. The operator creates keys at
`<mount>/keys/<name>` and updates mutable settings at `<mount>/keys/<name>/config`.

- **Irreversible settings:** once enabled, `exportable` and `allowPlaintextBackup` cannot be disabled.
- **Rotation:** `autoRotatePeriod` schedules rotation in OpenBao; changing `rotateNonce` requests one
  rotation. Rotation creates a new version while preserving older key material. Raising
  `minDecryptionVersion` can make older ciphertext undecryptable until that limit is lowered.
- **Deletion:** `deletionAllowed` enables deletion in OpenBao; it does not request deletion by the
  operator. Operator deletion also needs `deletionPolicy: Delete` and
  `obco.dev/allow-destructive-delete: "true"`. The default `Orphan` retains the key.
  Deleting its parent mount or OpenBao namespace still destroys the contained key material.
- **Status:** Ready means the managed configuration matches the current spec. It does not prove an
  application's token can encrypt or decrypt; verify that with the application's identity.
- **Permissions:** grant read/create/update on the key paths, and delete only when deletion is
  intended. Explicit rotation also needs update on `<mount>/keys/<name>/rotate`.

### Status and recovery

`latestVersion` is OpenBao's current key version. `rotatedNonce` is the last acknowledged
`spec.rotateNonce`; the first nonce on creation or adoption establishes a baseline without
rotating. Neither field contains key material. A nonce acknowledgement is not an expected-version
precondition: server-scheduled rotations can also advance `latestVersion`.

These abbreviated examples show condition interpretation; timestamps and unrelated status fields
are omitted. The first is settled for generation 4:

```yaml title="Successful reconciliation (excerpt)"
metadata:
  generation: 4
status:
  latestVersion: 3
  rotatedNonce: release-2026-q4
  conditions:
    - type: Ready
      status: "True"
      observedGeneration: 4
      reason: Available
    - type: Synced
      status: "True"
      observedGeneration: 4
      reason: ReconcileSuccess
```

This second resource is **not** settled: its earlier Ready result does not approve generation 5.
The connection identity needs permission for the operation named in the error; retrying with a new
nonce is not a recovery procedure.

```yaml title="Failed update (excerpt)"
metadata:
  generation: 5
status:
  conditions:
    - type: Ready
      status: "True"
      observedGeneration: 4
      reason: Available
    - type: Synced
      status: "False"
      observedGeneration: 5
      reason: PermissionDenied
```

In Observe mode, `Synced=False` with `Drifted` means the key exists but differs from the desired
configuration; the operator will not repair it. Reconcile status records an observation, not an
application encryption/decryption test or a manager heartbeat.
