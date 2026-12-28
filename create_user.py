#!/usr/bin/env python3
"""Provision one email/password account across the local VorDB services.

ArcadeDB and RustFS both accept the e-mail address as the user name:

- ArcadeDB stores a normal server user and grants one group on one database.
- RustFS stores the e-mail as the access key and the password as the secret key,
  then attaches one built-in policy.

Infisical is different. Its documented API can bootstrap the very first server
admin once, but it has no endpoint that creates an arbitrary user. Later
accounts need an organization invite (which sends e-mail), LDAP/SCIM, or SSO.
Pass ``--infisical bootstrap`` on a fresh instance; otherwise the script prints
that limitation and leaves Infisical alone.
"""

# ruff: noqa: PLR0913, PLR0917, S310, T201 - local CLI, many explicit inputs, configured URLs.

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SETUP_DIR = Path(__file__).resolve().parent
ENV_PATH = SETUP_DIR / ".env"
SETTINGS_PATH = Path.home() / "vordb" / "config.toml"
TOKEN_PATH = Path.home() / "vordb" / "infisical-bootstrap.token"

DEFAULT_ARCADEDB = "http://127.0.0.1:2480"
DEFAULT_DATABASE = "vordb"
DEFAULT_S3 = "http://127.0.0.1:9000"
DEFAULT_INFISICAL = "http://127.0.0.1:8080"
DEFAULT_ORGANIZATION = "VorDB"
DEFAULT_REGION = "us-east-1"
PASSWORD_MIN = 8
PASSWORD_MAX = 256
HTTP_OK = 200
HTTP_CREATED = 201
HTTP_CONFLICT = 409

ROLE_PRESETS: dict[str, dict[str, str]] = {
    "admin": {"arcadedb": "admin", "rustfs": "consoleAdmin"},
    "readwrite": {"arcadedb": "crud", "rustfs": "readwrite"},
    "readonly": {"arcadedb": "readonly", "rustfs": "readonly"},
}
ARCADEDB_GROUPS = ("admin", "crud", "readonly")
RUSTFS_POLICIES = ("consoleAdmin", "readwrite", "readonly", "writeonly")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ServiceError(RuntimeError):
    """One service refused the change or could not be reached."""


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, str]:
    """Return endpoint settings, falling back to the local defaults."""
    values = {
        "url": DEFAULT_ARCADEDB,
        "database": DEFAULT_DATABASE,
        "s3_endpoint": DEFAULT_S3,
    }
    if not path.is_file():
        return values
    try:
        with path.open("rb") as handle:
            parsed = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return values
    for key in values:
        value = parsed.get(key)
        if isinstance(value, str) and value:
            values[key] = value
    return values


def load_env(path: Path = ENV_PATH) -> dict[str, str]:
    """Read the setup secrets without exporting them."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        print(
            f"Warning: {path} is readable by group or others (mode {mode:03o}).",
            file=sys.stderr,
        )
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        key, separator, value = text.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    return values


def validate_email(value: str) -> str:
    """Return the trimmed address or raise ``ServiceError``."""
    email = value.strip()
    if not _EMAIL.match(email):
        raise ServiceError(f"Not an e-mail address: {value!r}")
    if email.lower() == "root":
        raise ServiceError("The e-mail address must not be 'root'")
    return email


def read_password(email: str, *, from_stdin: bool) -> str:
    """Read the password once and validate the shared service limits."""
    if from_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass(f"Password for {email}: ")
        confirmation = getpass.getpass("Repeat password: ")
        if password != confirmation:
            raise ServiceError("Passwords do not match")
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise ServiceError(f"The password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters")
    return password


def http_json(
    method: str,
    url: str,
    body: Mapping[str, Any] | bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Send one JSON request and return the status and parsed body."""
    if isinstance(body, bytes):
        data = body
    elif body is None:
        data = None
    else:
        data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, _decode(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _decode(exc.read())
    except urllib.error.URLError as exc:
        raise ServiceError(f"{url}: {exc.reason}") from exc


def _decode(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw.decode("utf-8", errors="replace")[:500]}
    return parsed if isinstance(parsed, dict) else {"result": parsed}


def _detail(body: Mapping[str, Any], status: int) -> str:
    for key in ("error", "message", "result", "raw"):
        value = body.get(key)
        if value:
            return f"{status}: {value}"
    return f"{status}: {body}"


_DATABASE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def ensure_database(
    base: str,
    root_password: str,
    database: str,
    *,
    dry_run: bool = False,
) -> str:
    """Create the ArcadeDB database when it is missing, idempotently."""
    if not _DATABASE_NAME.match(database):
        raise ServiceError(f"Invalid ArcadeDB database name: {database!r}")
    if dry_run:
        return f"would ensure database {database!r}"
    if not root_password:
        raise ServiceError("ARCADEDB_ROOT_PASSWORD is missing from vordb-setup/.env")
    auth = base64.b64encode(f"root:{root_password}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}
    status, body = http_json("GET", f"{base}/api/v1/databases", headers=headers)
    if status != HTTP_OK:
        raise ServiceError(f"ArcadeDB database list: {_detail(body, status)}")
    databases = body.get("result") or []
    if database in databases:
        return f"database {database!r} already exists"
    status, body = http_json(
        "POST",
        f"{base}/api/v1/server",
        {"command": f"create database {database}"},
        headers,
    )
    if status != HTTP_OK:
        raise ServiceError(f"ArcadeDB create database: {_detail(body, status)}")
    return f"created database {database!r}"


def provision_arcadedb(
    base: str,
    root_password: str,
    email: str,
    password: str,
    group: str,
    database: str,
    *,
    all_databases: bool,
    dry_run: bool,
) -> str:
    """Create or update one ArcadeDB user and return the action."""
    grant = {"*" if all_databases else database: [group]}
    if dry_run:
        return f"would create or update {email} with group {group!r} on {grant}"
    auth = base64.b64encode(f"root:{root_password}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}
    payload = {"name": email, "password": password, "databases": grant}
    status, body = http_json("POST", f"{base}/api/v1/server/users", payload, headers)
    if status == HTTP_CREATED:
        return f"created {email} with group {group!r}"
    if status == HTTP_CONFLICT:
        target = f"{base}/api/v1/server/users?name={urllib.parse.quote(email, safe='')}"
        status, body = http_json("PUT", target, {"password": password, "databases": grant}, headers)
        if status == HTTP_OK:
            return f"updated {email} with group {group!r}"
    raise ServiceError(f"ArcadeDB {_detail(body, status)}")


def _aws_headers(
    method: str,
    url: str,
    access_key: str,
    secret_key: str,
    body: bytes,
    *,
    region: str = DEFAULT_REGION,
    service: str = "s3",
) -> dict[str, str]:
    """Return AWS Signature V4 headers for one RustFS admin request."""
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc
    canonical_uri = urllib.parse.quote(parts.path or "/", safe="/-_.~")
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    canonical_query = "&".join(
        f"{urllib.parse.quote(key, safe='-_.~')}={urllib.parse.quote(value, safe='-_.~')}"
        for key, value in sorted(pairs)
    )
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%d")
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    payload_hash = hashlib.sha256(body).hexdigest()
    signed = "host;x-amz-content-sha256;x-amz-date"
    canonical_headers = f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
    canonical_request = "\n".join(
        [method, canonical_uri, canonical_query, canonical_headers, signed, payload_hash]
    )
    scope = f"{stamp}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ]
    )

    def sign(key: bytes, message: str) -> bytes:
        return hmac.new(key, message.encode(), hashlib.sha256).digest()

    key = sign(("AWS4" + secret_key).encode(), stamp)
    key = sign(key, region)
    key = sign(key, service)
    key = sign(key, "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return {
        "Host": host,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed}, Signature={signature}"
        ),
    }


def provision_rustfs(
    base: str,
    access_key: str,
    secret_key: str,
    email: str,
    password: str,
    policy: str,
    *,
    dry_run: bool,
) -> str:
    """Create or update one RustFS IAM user and attach a policy."""
    if dry_run:
        return f"would create or update {email} with policy {policy!r}"
    user = urllib.parse.quote(email, safe="")
    add_url = f"{base}/rustfs/admin/v3/add-user?accessKey={user}"
    add_body = json.dumps({"secretKey": password, "status": "enabled"}).encode()
    status, body = http_json(
        "PUT",
        add_url,
        add_body,
        headers=_aws_headers("PUT", add_url, access_key, secret_key, add_body),
    )
    if status != HTTP_OK:
        raise ServiceError(f"RustFS add-user {_detail(body, status)}")
    policy_url = (
        f"{base}/rustfs/admin/v3/set-user-or-group-policy"
        f"?policyName={urllib.parse.quote(policy, safe='')}"
        f"&userOrGroup={user}&isGroup=false"
    )
    status, body = http_json(
        "PUT",
        policy_url,
        headers=_aws_headers("PUT", policy_url, access_key, secret_key, b""),
    )
    if status != HTTP_OK:
        raise ServiceError(f"RustFS set-policy {_detail(body, status)}")
    return f"created or updated {email} with policy {policy!r}"


def provision_infisical(
    base: str,
    email: str,
    password: str,
    organization: str,
    setup_token: str | None,
    *,
    dry_run: bool,
) -> str:
    """Bootstrap the first Infisical server admin and keep its identity token."""
    if dry_run:
        return f"would bootstrap the first Infisical admin {email} in {organization!r}"
    payload: dict[str, str] = {
        "email": email,
        "password": password,
        "organization": organization,
    }
    if setup_token:
        payload["setupToken"] = setup_token
    status, body = http_json("POST", f"{base}/api/v1/admin/bootstrap", payload)
    if status != HTTP_OK:
        raise ServiceError(f"Infisical {_detail(body, status)}")
    token = body.get("identity", {}).get("credentials", {}).get("token")
    if not token:
        raise ServiceError("Infisical bootstrap returned no identity token")
    TOKEN_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return f"bootstrapped the first admin {email}; token saved to {TOKEN_PATH}"


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(
        description=(
            "Create one e-mail/password account in ArcadeDB and RustFS, "
            "and optionally bootstrap the first Infisical admin."
        )
    )
    parser.add_argument("email", help="e-mail address used as the user name")
    parser.add_argument(
        "--role",
        choices=tuple(ROLE_PRESETS),
        default="readwrite",
        help="shared permission preset (default: readwrite)",
    )
    parser.add_argument(
        "--arcadedb-role",
        choices=ARCADEDB_GROUPS,
        default=None,
        help="override the ArcadeDB group",
    )
    parser.add_argument(
        "--rustfs-policy",
        choices=RUSTFS_POLICIES,
        default=None,
        help="override the RustFS policy",
    )
    parser.add_argument(
        "--database",
        default=None,
        help="ArcadeDB database to grant (default: the configured database)",
    )
    parser.add_argument(
        "--all-databases",
        action="store_true",
        help="grant the ArcadeDB group on '*' instead of one database",
    )
    parser.add_argument(
        "--infisical",
        choices=("skip", "bootstrap"),
        default="skip",
        help="skip Infisical, or bootstrap the first admin on a fresh instance",
    )
    parser.add_argument(
        "--infisical-organization",
        default=DEFAULT_ORGANIZATION,
        help=f"organization for --infisical bootstrap (default: {DEFAULT_ORGANIZATION})",
    )
    parser.add_argument("--arcadedb-url", default=None, help="override the ArcadeDB URL")
    parser.add_argument("--s3-endpoint", default=None, help="override the RustFS endpoint")
    parser.add_argument("--infisical-url", default=None, help="override the Infisical URL")
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from one stdin line instead of prompting",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the planned changes without calling a service",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Provision the account and return a process exit status."""
    args = build_parser().parse_args(argv)
    try:
        email = validate_email(args.email)
        password = "" if args.dry_run else read_password(email, from_stdin=args.password_stdin)
    except ServiceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not args.dry_run and not ENV_PATH.is_file():
        print(f"Error: {ENV_PATH} is missing; run start.sh first.", file=sys.stderr)
        return 2
    settings = load_settings()
    env = load_env()
    base = (args.arcadedb_url or settings["url"]).rstrip("/")
    s3 = (args.s3_endpoint or settings["s3_endpoint"]).rstrip("/")
    infisical = (args.infisical_url or DEFAULT_INFISICAL).rstrip("/")
    database = args.database or settings["database"]
    preset = ROLE_PRESETS[args.role]
    arcadedb_group = args.arcadedb_role or preset["arcadedb"]
    rustfs_policy = args.rustfs_policy or preset["rustfs"]

    failures = 0
    if not args.all_databases:
        try:
            result = ensure_database(
                base,
                env.get("ARCADEDB_ROOT_PASSWORD", ""),
                database,
                dry_run=args.dry_run,
            )
        except ServiceError as exc:
            print(f"ArcadeDB database: failed - {exc}", file=sys.stderr)
            return 1
        print(f"ArcadeDB database: {result}")

    try:
        result = provision_arcadedb(
            base,
            env.get("ARCADEDB_ROOT_PASSWORD", ""),
            email,
            password,
            arcadedb_group,
            database,
            all_databases=args.all_databases,
            dry_run=args.dry_run,
        )
    except ServiceError as exc:
        failures += 1
        print(f"ArcadeDB: failed - {exc}", file=sys.stderr)
    else:
        print(f"ArcadeDB: {result}")

    try:
        result = provision_rustfs(
            s3,
            env.get("RUSTFS_ACCESS_KEY", ""),
            env.get("RUSTFS_SECRET_KEY", ""),
            email,
            password,
            rustfs_policy,
            dry_run=args.dry_run,
        )
    except ServiceError as exc:
        failures += 1
        print(f"RustFS: failed - {exc}", file=sys.stderr)
    else:
        print(f"RustFS: {result}")

    if args.infisical == "bootstrap":
        try:
            result = provision_infisical(
                infisical,
                email,
                password,
                args.infisical_organization,
                env.get("INSTANCE_SETUP_TOKEN"),
                dry_run=args.dry_run,
            )
        except ServiceError as exc:
            failures += 1
            print(f"Infisical: failed - {exc}", file=sys.stderr)
            print(
                "Infisical only documents user creation for the first server admin. "
                "An existing instance needs an organization invite (SMTP), LDAP/SCIM, or SSO.",
                file=sys.stderr,
            )
        else:
            print(f"Infisical: {result}")
    else:
        print(
            "Infisical: skipped. The documented API only bootstraps the first admin; "
            "later users need an organization invite, LDAP/SCIM, or SSO.",
        )

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
