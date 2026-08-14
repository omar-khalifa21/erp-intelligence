# Encrypted backup and restoration

SugarMesh encrypts SQLite backup images using Fernet with a key supplied by the
operator. The key is never written beside the backup. A sidecar manifest stores
the ciphertext checksum, creation time, source label, and byte length.

For a real deployment, obtain the key from the platform secret facility, write
backups to access-controlled storage, test restore on a schedule, rotate keys,
and alert on backup age. The local tests create ephemeral keys and synthetic
databases only.

Restoration verifies the ciphertext checksum, authenticates/decrypts the image,
and uses SQLite's backup API to create the target. Always restore to a new
isolated path, run integrity checks and projection rebuild comparison, then
request explicit approval before any authority change.

