# VorDB Stack

This directory contains the local VorDB Compose deployment and its interactive lifecycle scripts. Prefer the scripts over calling Compose directly.

## Profiles

| Profile | Services | Intended use |
| --- | --- | --- |
| Core | ArcadeDB, RustFS | Smallest useful state layer |
| Compute | Core + Spark Connect | DataFrame, Sedona, and ingestion development |
| Secrets | Core + Infisical, PostgreSQL, Redis | Local secret-management work |
| Full | Core + Compute + Secrets | End-to-end development when enough memory is available |

The Compute Profile uses Spark/PySpark 4.1.4, Scala 2.13, Java 17, and Apache Sedona 1.9.1's Spark 4.1 shaded jar. This is the newest patch line Sedona 1.9.1 officially supports. Spark 4.3.0 is not used until Sedona publishes a matching 4.3 artifact.

The Spark Connect server also loads Apache Iceberg 1.12.0 (`iceberg-spark-runtime-4.1_2.13` and `iceberg-aws-bundle`) and `hadoop-aws` 3.4.2, which matches the image's Hadoop 3.4.2. Iceberg gives Spark read and write access to the RustFS S3 Tables catalog. `hadoop-aws` lets Spark read GeoParquet and shapefile assets from RustFS over `s3a://`.

The server runs a 4 GB driver heap inside a 6 GB container. A 2 GB heap exhausts on the H3 r05/r06 metadata builds: the full-domain join and the Antarctic fill both need more than that, and the driver restarts with `OutOfMemoryError`.

S3A settings and the Iceberg catalog are server startup configuration in Compose. Spark applies `spark.hadoop.*` keys only at server start, and a catalog is application-wide in a Spark Connect server, so a client session can register neither. Compose reads the RustFS keys from `.env` and registers the REST catalog under the name `vordb`, over the table bucket named by `RUSTFS_TABLE_BUCKET` (`vordb` by default). Create that bucket and enable it as a table bucket once; `vordb.adapters.iceberg.catalog.ensure_table_bucket` does both.

Two limits of the pinned versions are handled in Compose and in `vordb`:

- **Sedona's broadcast spatial join fails on the Spark 4.1.4 image.** Spark ships a stock JTS on its own classpath, and the index Sedona 1.9.1 serializes for a broadcast index join cannot read it (`IllegalAccessError` in `IndexSerde`). Giving user jars precedence (`spark.driver.userClassPathFirst`) is not a fix: it breaks Sedona's own catalog. `vordb` keeps every session it opens on Sedona's shuffled range join with `spark.sedona.join.autoBroadcastJoinThreshold=-1`, which is also the path large builds take. Leave `userClassPathFirst` off.
- **RustFS S3 Tables rejects staged table replacement and purge-on-drop.** Spark's `createOrReplace` and `DROP TABLE ... PURGE` fail against it. `vordb` replaces a table by dropping it and creating it again, which leaves the old table's data files to RustFS table maintenance.

The Secrets profile is optional because Infisical's official self-hosting documentation recommends 4-8 GiB of RAM for Infisical and its dependencies alone.

## Lifecycle

```bash
./vordb-setup/start.sh
./vordb-setup/stop.sh
./vordb-setup/destroy.sh
```

The first start generates `vordb-setup/.env` with random local credentials and requests mode `0600`. `start.sh` also waits for ArcadeDB and creates the configured empty database when it is missing; `create_user.py` ensures it again before granting a user. Do not commit or share that file. Some external-volume filesystems do not support POSIX permissions; when detected, `start.sh` prints a warning so access can be protected at the volume level.

Persistent service state lives in an APFS sparse image on the external drive,
presented to Docker as named volumes. `vordb-docker/` holds exports and logs.

- State image: `/Volumes/STORAGE/vordb-state.sparseimage`, attached at `/Volumes/VORDB`
- ArcadeDB: named volumes `vordb-local_arcadedb-config`, `vordb-local_arcadedb-databases`, `vordb-local_arcadedb-backups`, `vordb-local_arcadedb-log`, `vordb-local_arcadedb-replication`, bound to `/Volumes/VORDB/arcadedb/*`
- RustFS: `vordb-local_rustfs-data` and `vordb-local_rustfs-logs`, bound to `/Volumes/VORDB/rustfs/*`
- Infisical: `vordb-local_infisical-postgres-data` and `vordb-local_infisical-redis-data`, bound to `/Volumes/VORDB/infisical/*`
- Exports: RustFS snapshots under `vordb-docker/rustfs/backups/`, PostgreSQL dumps under `vordb-docker/infisical/postgres/`

The external drive is ExFAT. ArcadeDB and PostgreSQL need POSIX ownership,
`chmod`, `fsync` and atomic rename, and macOS creates AppleDouble `._*` files on
ExFAT shared mounts. Running the live databases directly on ExFAT already cost
the ArcadeDB schema once. The sparse image supplies an APFS filesystem while the
bytes stay on the external drive.

`start.sh` attaches the image at `/Volumes/VORDB` before Compose runs. Every
service uses `restart: "no"`, so Docker cannot start a service against a missing
volume after a reboot. Run `./vordb-setup/start.sh` after login. `stop.sh` stops
containers but leaves the image attached; `hdiutil detach /Volumes/VORDB`
unmounts it. Every normal stop writes a compressed RustFS snapshot under
`vordb-docker/rustfs/backups/` and a PostgreSQL `pg_dump` under
`vordb-docker/infisical/postgres/`. `destroy.sh` takes those exports first, then
removes the volumes, the image, and the data directory only after an explicit
`DELETE` confirmation.

## Endpoints

- ArcadeDB Studio and HTTP API: `http://127.0.0.1:2480`
- RustFS S3 API: `http://127.0.0.1:9000`
- RustFS Console: `http://127.0.0.1:9001/rustfs/console/`
- Spark/PySpark Connect: `sc://127.0.0.1:15002`

Install the matching client with `python -m pip install -e "./vordb[spark]"`. The `pyspark[connect]` extra supplies the pandas, Arrow, gRPC, and protocol dependencies needed by a remote Spark Connect client.
- Infisical: `http://127.0.0.1:8080`

All published ports bind to localhost. Change exposure only in a deliberate security review.

## Memory

The Compose limits are worst-case caps for a 16 GiB Apple Silicon development
machine:

- Core: 4 GiB ArcadeDB + 1 GiB RustFS = 5 GiB
- Core + Compute: Core + 4.5 GiB Spark Connect = 9.5 GiB
- Core + Secrets: Core + about 3 GiB Infisical/Postgres/Redis = 8 GiB
- Full: all of the above = 12.5 GiB

Do not run the Full profile while using Spark on a 16 GiB host. Even the
Compute profile plus macOS apps and Docker Desktop's guest page cache can
exhaust host RAM. Under swap pressure the Spark Connect local executor stopped
heartbeating for about 8 minutes and Spark removed it as dead, and ArcadeDB
HTTP reads exceeded client timeouts. Run the `spark` profile (Core + Compute)
and leave Infisical stopped while ingesting. For a permanent host-level fix,
set Docker Desktop → Settings → Resources → Memory to 10–12 GiB so guest page
cache cannot consume all host RAM, and close memory-heavy apps.

Spark Connect sets `spark.executor.heartbeatInterval=30s` and
`spark.network.timeout=900s` so a host/VM stall of up to 15 minutes does not
expire the local driver executor. Its driver heap and container defaults are
3 GiB / 4.5 GiB; override them for metadata builds that need more headroom:
`SPARK_DRIVER_MEMORY=4g SPARK_MEM_LIMIT=6g ./vordb-setup/start.sh spark`.
Recreating the Spark Connect container redownloads the Ivy jars under
`/tmp/.ivy2`; that is slow but rebuildable.

ArcadeDB runs in a 4 GiB container; its image sizes the JVM heap at 75% of the
container limit (3 GiB). During the 417,968-row UCDP GED ingest, 500-row write
batches exhausted the heap while LSM indexes compacted. The working settings
are 50-row graph writes in `vordb-io ingest`, `arcadedb.indexCompactionRAM=128`,
and `arcadedb.maxPageRAM=512` so page cache leaves heap for writes and commit
buffers. A 6 GiB ArcadeDB container remains the fallback if a future bulk load
needs a larger heap; lower the Docker Desktop VM memory cap accordingly.

Restarting Docker Desktop reclaims guest page cache and swap if the host is
already thrashing.

## Official references

- [ArcadeDB Docker](https://docs.arcadedb.com/arcadedb/how-to/operations/docker)
- [RustFS Docker](https://docs.rustfs.com/en/installation/container/docker)
- [Spark Connect](https://spark.apache.org/docs/latest/spark-connect-overview.html)
- [Apache Sedona Maven coordinates](https://sedona.apache.org/latest/setup/maven-coordinates/)
- [Apache Iceberg in Spark](https://iceberg.apache.org/docs/latest/spark-getting-started/)
- [Apache Iceberg S3FileIO](https://iceberg.apache.org/docs/latest/aws/)
- [RustFS S3 Tables](https://docs.rustfs.com/en/administration/data/s3-tables)
- [Hadoop 3.4.2 S3A connector](https://hadoop.apache.org/docs/r3.4.2/hadoop-aws/tools/hadoop-aws/index.html)
- [obstore stores and URLs](https://developmentseed.org/obstore/latest/api/store/)
- [obstore S3 configuration](https://developmentseed.org/obstore/latest/api/store/aws/)
- [obstore tqdm progress bars](https://developmentseed.org/obstore/latest/examples/tqdm/)
- [tqdm API](https://tqdm.github.io/docs/tqdm/)
- [UN M49 overview](https://unstats.un.org/unsd/methodology/m49/overview/)
- [ArcadeDB users](https://docs.arcadedb.com/arcadedb/how-to/operations/users)
- [ArcadeDB groups](https://docs.arcadedb.com/arcadedb/how-to/operations/groups)
- [RustFS IAM](https://docs.rustfs.com/en/security-compliance/iam)
- [RustFS users, groups and policies](https://docs.rustfs.com/en/security-compliance/iam/policies)
- [Infisical programmatic provisioning](https://infisical.com/docs/self-hosting/guides/automated-bootstrapping)
- [Infisical Docker Compose](https://infisical.com/docs/self-hosting/deployment-options/docker-compose.md)
- [Infisical self-hosted environment variables](https://infisical.com/docs/self-hosting/configuration/envars.md)
