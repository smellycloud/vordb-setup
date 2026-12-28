# First run

This is the shortest path from a fresh checkout to a working local VorDB stack.

## 1. Start the stack

```bash
./vordb-setup/start.sh
```

Choose **Full** for ArcadeDB, RustFS, Spark Connect and Infisical, or **Compute** for the
ArcadeDB/RustFS/Spark subset. Wait until the health checks are green.

`start.sh` attaches the state image `/Volumes/STORAGE/vordb-state.sparseimage`
at `/Volumes/VORDB`, waits for ArcadeDB, and creates the empty `vordb` database
when it is missing. Creating a database is separate from creating a user.
Services use `restart: "no"`, so run `start.sh` after every reboot.

Endpoints:

| service | endpoint |
| --- | --- |
| ArcadeDB | `http://127.0.0.1:2480` |
| RustFS S3 | `http://127.0.0.1:9000` |
| RustFS console | `http://127.0.0.1:9001/rustfs/console/` |
| Spark Connect | `sc://127.0.0.1:15002` |
| Infisical | `http://127.0.0.1:8080` |

## 2. Create the first admin user

`create_user.py` ensures the configured ArcadeDB database exists, then creates the same
e-mail/password account in ArcadeDB and RustFS:

```bash
./vordb-setup/create_user.py admin@example.com --role admin
```

- ArcadeDB gets an `admin` group user on `vordb`.
- RustFS uses the e-mail as the access key and the password as the secret key, with the
  `consoleAdmin` policy.
- `--role readwrite` or `--role readonly` creates a narrower account.
- `--dry-run` prints the planned changes.

Store the credentials for every configured endpoint:

```bash
vordb login admin@example.com
```

This writes one `~/.netrc` entry for `Settings.url` (ArcadeDB) and one for
`Settings.s3_endpoint` (RustFS). Endpoints stay in `~/vordb/config.toml`; credentials stay
in `~/.netrc`. Nothing secret is written to `config.toml`.

### Add more users

```bash
./vordb-setup/create_user.py analyst@example.com --role readwrite --database vordb
./vordb-setup/create_user.py viewer@example.com --role readonly
```

Infisical is different: its API can bootstrap only the first server admin:

```bash
./vordb-setup/create_user.py admin@example.com --infisical bootstrap --infisical-organization VorDB
```

Later Infisical accounts need an organization invite, LDAP/SCIM or SSO. See
[README.md](./README.md#infisical).

## 3. Create the RustFS bucket

In the RustFS console (`http://127.0.0.1:9001/rustfs/console/`), sign in as the admin and:

1. Create the bucket named by `Settings.bucket` (default `vordb`).
2. Enable that bucket as the S3 table bucket used by the Iceberg catalog
   (`RUSTFS_TABLE_BUCKET`, default `vordb`).

Spark Connect's Iceberg catalog is already configured in Compose; it needs this bucket.

## 4. Create the Iceberg metadata tables

Natural Earth polities:

```bash
vordb metadata download
vordb metadata upload ~/vordb/naturalearth/ne_10m_admin_0_countries \
  --key naturalearth/ne_10m_admin_0_countries
vordb metadata build polities \
  --manifest ~/vordb/naturalearth/provenance.json \
  --source s3a://vordb/naturalearth/ne_10m_admin_0_countries/ne_10m_admin_0_countries.shp
```

UN M49 codes:

```bash
vordb metadata download-m49
vordb metadata build m49
```

PRIO-GRID assignments and H3 domains:

```bash
vordb metadata build priogrid
vordb metadata build h3 --resolution 0..6
```

The H3 build is large. Build only the resolutions you need for a first run, for example
`--resolution 0..4`, then add higher levels later.

Resulting tables: `metadata.polities`, `metadata.polity_neighbours`, `metadata.un_m49`,
`metadata.polity_priogrid`, `metadata.h3_cells_rXX`, `metadata.polity_h3_rXX`.

## 5. Ingest the spatial graph

```bash
vordb schema ensure
vordb graph ingest polities
vordb graph ingest priogrid
vordb graph ingest h3 --resolution 0..6
```

Or run the whole spatial layer at once:

```bash
vordb graph ingest all --resolution 0..6
```

`polities` must run before either grid. The grid commands also create the dominant
`Polity -[:located_in]-> cell` edges.

## 6. Ingest a data source

```bash
vordb-io schema ucdp
vordb-io ingest ucdp --version 26.1 --limit 2000
vordb-io verify ucdp --limit 2000
```

If UCDP is unreachable, download the CSV in a browser and use the local file:

```bash
vordb-io ingest ucdp --data /path/to/GEDEvent_v26_1.csv --limit 2000
```

The local file is uploaded to the `vordb` bucket first; Spark Connect reads the `s3a://`
copy and performs the CSV/DataFrame work. The driver writes verified records to ArcadeDB.

## 7. Next steps

- `vordb/CONTEXT.md` and `vordb/README.md` for the client, graph schema, metadata and
  retrieval API.
- `vordb-io/README.md` for source ingest, identity/hash skip and CLI commands.
- `vordb-io/src/vordb_io/sources/ucdp/README.md` for the UCDP codebook, all columns,
  command reference and retrieval examples.
- `vordb-io/src/vordb_io/sources/ucdp/notebooks/reference.ipynb` for the three
  SedonaPyDeck maps (polity, H3 r06, PRIO-GRID).
- `vordb-io/.agents/skills/vordb-io-create-source/SKILL.md` before adding a source.
