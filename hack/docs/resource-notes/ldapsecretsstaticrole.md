LDAPSecretsStaticRole requires the separately installed LDAP secrets plugin and an existing
directory account. It configures password rotation; it is not an LDAP authentication role or an
account checkout pool. Review `skipImportRotation` and the mount's `skipStaticRoleImportRotation`
before adopting an account whose current password is still used by applications.

### Status and recovery

Ready and Synced must both describe the current generation. `path` identifies the plugin's
`static-role` configuration and `acquired` records creation or adoption; neither reports a password
or proves that the directory account can authenticate with a retrieved credential.

| Result | Meaning and next action |
| --- | --- |
| Current Ready and Synced are true | Verify credential retrieval and directory bind using an authorised consumer test. |
| `Unsupported` or `ReferenceNotReady` | Check the pinned plugin registration, mount and LDAP configuration. Enabling its controller does not install the plugin. |
| `ReconcileError` | Check directory connectivity, TLS trust, DN/username and bind-account rotation privileges. Do not recreate the role merely to retry a password-changing operation. |
| `PermissionDenied` | Review the OpenBao ACL for the selected connection identity. |

The current status does not acknowledge a directory password revision or guarantee subsequent
scheduled rotations. Monitor the plugin/backend and test consumer authentication separately.
