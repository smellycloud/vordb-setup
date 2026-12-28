# vordb-setup - operate the local VORDB stack

One job: manage the local ArcadeDB, RustFS, Spark Connect, and Infisical stack.

## Inputs

- Working (this run): `.env`
- Reference (every run): `.env.example`
- Reference (every run): `compose.yaml`
- Reference (first run): `FIRST_RUN.md`
- Reference (every run): `STACK.md`
- Reference (every run): `lib/common.sh`
- Reference (every run): `create_user.py`

Do NOT load `../vordb-docker/` or any generated database, object-store, Redis, or backup contents. They are runtime data.

## Process

1. Run `./vordb-setup/start.sh` and select Core, Compute, Secrets, or Full. Startup waits for
   ArcadeDB and ensures the configured empty database exists.
2. Use `./vordb-setup/stop.sh` for non-destructive lifecycle changes.
3. Use `./vordb-setup/destroy.sh` only for explicit container/data removal.
4. Keep all published endpoints localhost-only unless an approved security decision changes that.
5. Change credentials through the generated `.env`, not Compose defaults or tracked examples.
6. Create one e-mail/password account across services with `./vordb-setup/create_user.py <email>`.
   ArcadeDB and RustFS accept the e-mail as the user name. Infisical only documents the one-time
   first-admin bootstrap, so a later Infisical account needs an invite, LDAP/SCIM, or SSO.

## Outputs

- Running or stopped Docker services.
- Generated secrets in `.env`.
- ArcadeDB server users and RustFS IAM users.
- Optional Infisical bootstrap token in `~/vordb/infisical-bootstrap.token`.
- Runtime state in the APFS image `/Volumes/STORAGE/vordb-state.sparseimage` (mounted at `/Volumes/VORDB`) exposed through Docker named volumes; exports and logs in `../vordb-docker/`.

## Check

Run `bash -n vordb-setup/lib/common.sh vordb-setup/start.sh vordb-setup/stop.sh vordb-setup/destroy.sh`,
`python3 -m py_compile vordb-setup/create_user.py`, and `vordb-setup/create_user.py --help`, then validate the full Compose model with:

```bash
docker compose --project-name vordb-local --project-directory vordb-setup --env-file vordb-setup/.env.example --file vordb-setup/compose.yaml --profile '*' config --quiet
```

For behavior changes, start the affected profile and verify its documented endpoint.
