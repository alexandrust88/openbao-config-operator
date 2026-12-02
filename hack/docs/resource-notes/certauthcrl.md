CertAuthCRL configures a certificate-authentication CRL from either PEM or a URL. OpenBao does not
return the submitted PEM in its read response. The operator therefore cannot prove that a later
out-of-band replacement still matches that PEM by reading this endpoint.

### Status and recovery

| Field | Meaning |
| --- | --- |
| `appliedCRLSHA256` | SHA-256 of the parsed public DER CRL from the last acknowledged PEM write. It is not a secret-content hash or proof of current remote content. |
| `appliedCRLNumber` | Decimal CRL number when the acknowledged PEM contains a usable number. |
| `appliedCRLGeneration` | Resource generation acknowledged by that successful PEM write. It is not a polling timestamp. |

These fields acknowledge submitted public input. They do not claim independent issuer-signature
validation, freshness checks or agreement with a later server-side value. A successful URL write
clears PEM acknowledgement fields; fetching and checking that URL is OpenBao's responsibility.
Observe does not manufacture a successful-write acknowledgement.
An existing Ready object may have no acknowledgement if its last PEM write predates these fields;
the operator does not rewrite an unchanged CRL just to fill status.

Require Ready and Synced to describe the current generation. On a failed newer write, earlier
acknowledgement fields may still describe the earlier PEM: compare `appliedCRLGeneration` with the
resource generation and inspect the conditions. A URL fetch failure requires correcting the URL,
server egress or CRL source. Do not describe a previous PEM acknowledgement as verification of a
URL-fetched CRL.
