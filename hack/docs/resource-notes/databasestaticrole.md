DatabaseStaticRole configures rotation for an existing database account. OpenBao rotates that
account's password when creating the role and subsequently according to `rotationPeriod`.
The DatabaseConnection must permit the role in `allowedRoles`, and its database identity must have
the privileges required by the rotation statements.

### Status and recovery

Current-generation Ready and Synced confirm that the role configuration reconciled. They do not
prove that an application fetched the current credential or can connect to the database.
`path` identifies the static-role configuration; the password is never copied into status.

| Result | Meaning and next action |
| --- | --- |
| Current Ready and Synced are true | Verify credential retrieval and a database connection using the intended application's identity. |
| `ReferenceNotReady` | Check that the database mount and named connection exist and are Ready. |
| `ReconcileError` | Inspect the sanitised message, account existence, allowedRoles and rotation privileges. Creating the role has password-changing side effects; do not delete/recreate it as a generic retry. |
| `PermissionDenied` | Check the connection identity's OpenBao ACL separately from its database privileges. |

The resource has no acknowledged password-version field. Its observed generation acknowledges
configuration processing, not a successful later scheduled rotation. Use OpenBao/backend monitoring
for rotation failures and the application integration test for consumer readiness.
