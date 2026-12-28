# VorDB Setup

Interactive lifecycle scripts for the local VorDB development stack.

```bash
./vordb-setup/start.sh
./vordb-setup/stop.sh
./vordb-setup/destroy.sh
./vordb-setup/create_user.py you@example.com
```

`start.sh` offers Core, Compute, Secrets, and Full profiles. `stop.sh` can stop the full stack or one service group without deleting data. `destroy.sh` distinguishes removing containers from deleting all persistent state and requires an explicit `DELETE` confirmation before erasing data.

See [FIRST_RUN.md](./FIRST_RUN.md) for the first admin user, RustFS bucket, Iceberg table builds and spatial graph ingest. See [STACK.md](./STACK.md) for profiles, resource limits, endpoints, and official deployment references. The Compose definition and generated `.env` stay in this directory with the lifecycle scripts. Persistent service data lives in the APFS image `/Volumes/STORAGE/vordb-state.sparseimage`, attached at `/Volumes/VORDB` and exposed through Docker named volumes; exports and logs stay in `vordb-docker/`.

## Create a user

`create_user.py` needs Python 3.11 or newer. It prompts once for a password, then creates the same e-mail/password account in every service that supports it:

```bash
./vordb-setup/create_user.py you@example.com
./vordb-setup/create_user.py you@example.com --role readonly
./vordb-setup/create_user.py you@example.com --role readwrite --database vordb
```

| `--role` | ArcadeDB group | RustFS policy |
| --- | --- | --- |
| `admin` | `admin` | `consoleAdmin` |
| `readwrite` | `crud` | `readwrite` |
| `readonly` | `readonly` | `readonly` |

- ArcadeDB grants the group on the configured database by default. `--all-databases` grants it on `*`.
- RustFS uses the e-mail address as the access key and the password as the secret key. `--rustfs-policy` selects `consoleAdmin`, `readwrite`, `readonly`, or `writeonly`.
- `--arcadedb-role` overrides just the ArcadeDB group.
- `--dry-run` prints the planned changes.
- `--password-stdin` reads one line instead of prompting, for automation.

### Infisical

Infisical is not the same shape as the other two. Its documented API can bootstrap the **first** server admin once:

```bash
./vordb-setup/create_user.py admin@example.com --infisical bootstrap --infisical-organization VorDB
```

The returned instance-admin identity token is written to `~/vordb/infisical-bootstrap.token` with mode `0600`; the token itself is never printed.

There is no documented API to create an arbitrary Infisical user in v0.167.23. Later accounts require an organization invite (which sends e-mail), LDAP/SCIM, or SSO. For that reason the script skips Infisical unless `--infisical bootstrap` is given on a fresh instance.

This is credential parity, not single sign-on. ArcadeDB 26.11.1 has no OIDC/LDAP login, RustFS OIDC covers Console SSO only, and Infisical SSO/LDAP/SCIM needs an external identity provider.

