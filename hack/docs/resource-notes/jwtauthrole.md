JWTAuthRole configures a JWT or browser OIDC login role beneath an existing auth mount. Its
JWTAuthConfig must use the matching verifier/provider configuration. Token policies and claim
constraints control what the resulting login may access; configuration readiness alone is not a
successful user or machine login.

### Status and recovery

`path` identifies the auth role. Require current-generation Ready and Synced; an earlier Ready
condition can remain when a changed role fails to reconcile. In Observe mode, Drifted names the
configuration fields that differ without changing them.

| Result | Meaning and next action |
| --- | --- |
| Current Ready and Synced are true | Test the intended JWT audience/issuer or browser redirect flow, group mappings and effective ACLs. Also test a denied login. |
| `ReferenceNotReady` | Check the auth mount and verifier configuration named in the message. |
| `ReconcileError` | Check the configured role type, claims, audiences and redirect parameters against OpenBao's reported validation failure. |
| `PermissionDenied` | Grant the connection identity the role-configuration ACL; this is separate from policies issued to users. |

A failed user login after a successful reconcile is an authentication/integration problem to
investigate with that provider's test flow. Do not put JWTs, client secrets or token response bodies
in status examples or diagnostic reports.
