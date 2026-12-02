Create the PKI mount before the issuer. Root generation, intermediate signing and importing an
existing certificate are different workflows; choose the issuer type and key source explicitly.

An internally generated private key stays in OpenBao. With an exported key, configure the output
Secret before creation: private-key delivery is part of successful reconciliation. Losing a CR's
status must not be treated as permission to generate a replacement CA.

The default `Orphan` keeps the issuer when its CR is deleted. `Delete` also requires the
destructive-delete annotation. Deleting a parent mount or OpenBao namespace destroys its CA
material regardless of the issuer's retention policy.

Ready confirms the issuer workflow and managed configuration; it does not prove an application
trusts the chain. Verify certificate issuance and trust separately. Grant permissions only for the
chosen generation/import, issuer configuration and signing paths; a signer may need a separate
connection. See the PKI guide and the operator policy reference for the full workflow.

### Status and recovery

`status.id` identifies the OpenBao issuer; `keyID` identifies its key. `csr` is public material from
an intermediate-issuer workflow, not a private key. These identifiers describe the remote objects;
they do not independently prove that the issuer is the CA your organisation trusts.

Require current-generation `Ready=True` **and** `Synced=True`. A previous Ready condition can
remain after a new generation fails. In Observe mode, inspect Synced: an existing issuer can be
Ready while its managed configuration is drifted.

| Result | Meaning and next action |
| --- | --- |
| Current Ready and Synced are true | The issuer's managed configuration was verified. Test a leaf certificate and its trust chain separately. |
| `ReferenceNotReady` | Check the referenced key, signer or mount named in the message; do not generate another CA to bypass the dependency. |
| `OutputNotDelivered` | A one-time output did not reach its configured Secret. Follow the reported recovery instructions; do not clear status or ownership to retry generation. |
| `DeleteGuarded` | Retain the issuer with Orphan, or deliberately approve the destructive operation after assessing its consumers. |
