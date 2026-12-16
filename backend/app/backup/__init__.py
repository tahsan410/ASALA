"""Local-only backup tooling for ASALA.

**This package is LOCAL-ONLY.** It refuses every remote database, and there
is no Dropbox upload and no GitHub Actions workflow. A production backup is
NOT implemented.

What is here:

* `guard` - the fail-closed database target gate.
* `tools` - where `pg_dump`, `pg_restore` and `age` live.
* `crypto` - age encryption and decryption.
* `manifest` - the artifact name, the checksum file and the metadata.
* `pipeline` - create, verify and restore.
* `cli` - the command line entry point.
"""
