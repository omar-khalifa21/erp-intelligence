# Sync threat model

## Assets

Immutable event history, branch inventory ownership, sale/payment integrity,
device credentials, actor/shift attribution, and operator-visible conflicts.

## Addressed locally

- Cross-branch and revoked-device submissions are rejected.
- Event types are authorized by device role.
- Payload tampering is detected by a SHA-256 checksum.
- Batch size, schema version, and device sequence are bounded and validated.
- Stable database constraints prevent duplicate logical application.
- Fixtures and logs contain only synthetic identifiers.

## Not yet addressed

A checksum is not an authenticity proof. The local simulator does not implement
TLS termination, credential storage, key rotation, message signatures, rate
limits across processes, or platform secure storage. Those require the real
authentication/deployment boundary. If signatures are added, use per-device
keys held by platform facilities and sign a canonical versioned envelope;
never commit keys or invent a production identity system here.

