# Dedicated Ceph RGW storage adapter reference

`shared.contracts.cloud.onprem.storage` provides `RGWObjectStorage`, `RGWStorageConfig`, `RGWScopeBinding`, and `ALL_RGW_OPERATIONS` for [issue #3100](https://github.com/OpenRAE/bigrae/issues/3100).
Both `shifter_platform` (`shared.cloud.onprem.storage`) and `provisioner` (`cloud.onprem.storage`) re-export these types.
The dedicated backend remains closed in `ONPREM_BUNDLE` until P10, P11, and P18 complete.
The [architecture explanation](../../architecture/on-prem-rgw.md) describes the data flows, threats, and controls.

## Configuration

`RGWScopeBinding` declares one allowed `(bucket, operations, key_prefixes, exact_keys)` rule.
`operations` must be a non-empty subset of `ALL_RGW_OPERATIONS`.
`key_prefixes` must be relative prefixes ending with `"/"`; `exact_keys` match equality only.
Both reject leading `/`, backslashes, NUL bytes, and `..` segments.

`RGWStorageConfig` is a frozen dataclass that validates every binding before client creation:

| Field | Default | Rule |
| --- | --- | --- |
| `internal_endpoint` | required | HTTPS URL without userinfo, query, or fragment. |
| `signing_endpoint` | `internal_endpoint` | Separate HTTPS origin for presigned URLs; host is never rewritten. |
| `ca_bundle_path` | required | Readable file path to the PEM CA bundle. |
| `region` | `"us-east-1"` | Non-empty SigV4 signing region. |
| `access_key_id` | required | Explicit internal key (`repr=False`). |
| `secret_access_key` | required | Explicit internal secret (`repr=False`). |
| `session_token` | `None` | Optional internal session token (`repr=False`). |
| `signing_access_key_id` | `None` | Optional separate signing key (`repr=False`). |
| `signing_secret_access_key` | `None` | Optional separate signing secret (`repr=False`). |
| `signing_session_token` | `None` | Optional separate signing session token (`repr=False`). |
| `scopes` | required | Non-empty tuple of `RGWScopeBinding` entries checked before every call. |
| `max_copy_bytes` | `268435456` (256 MiB) | Positive byte ceiling for `copy_object_conditional` staging and declared presigned upload `content_length`. |
| `connect_timeout_seconds` | `10.0` | Positive connect timeout. |
| `read_timeout_seconds` | `30.0` | Positive read timeout. |
| `max_attempts` | `3` | Positive botocore retry limit for non-create operations. |
| `temp_dir` | `None` | Optional private directory for `copy_object_conditional` staging. |

All clients use path-style addressing, `signature_version="s3v4"`, and `proxies={}`.
Create-only `PutObject` calls and signing clients use `total_max_attempts=1` (zero automatic retries).

## Contract semantics

- **Identity**: `head_object` returns `{"content_length": int, "etag": str, "version_id": str}`. Missing or sentinel (`"0"`, `"null"`) versions fail closed with `CloudStorageError`.
- **Bounded reads**: `read_object_header` and `download_object` require positive `max_bytes`, bind `VersionId` and `IfMatch`, verify returned identity before writing, catch SDK errors through body consumption, and close response streams on every exit. Caller-owned binary sinks stay open.
- **Zero-length objects**: `read_object_header` returns `b""` without sending a `Range` header when `content_length == 0`.
- **Atomic creation**: `upload_new_object` sends `PutObject` with `IfNoneMatch="*"` on the non-retrying client.
- **Conditional copy**: `copy_object_conditional` checks scope on both keys, verifies `expected_identity` and `max_copy_bytes`, downloads the pinned version to a temporary directory, and writes via the non-retrying client with `IfNoneMatch="*"`. Temporary files are removed on every exit.
- **Signed URLs**: `expires_in` must be an integer between `1` and `604800`. `generate_presigned_download_url` always binds a non-sentinel `VersionId` (resolving via `head_object` when `object_version` is omitted) and formats `download_filename` via `attachment_disposition`.
- **Errors**: Definite non-retried HTTP 412 / `PreconditionFailed` raises `ObjectPreconditionError`. Post-retry 412, quota exhaustion, access denial, object absence, and ambiguous HTTP 409 / timeouts raise `CloudStorageError` with fixed value-free messages and `from None`.
- **Existence**: `object_exists` returns `False` only on definite HTTP 404 / `NoSuchKey` / `NotFound`.

## Native checks

Run targeted checks from the repository root:

```shell
cd shifter/shifter_platform && uv run pytest -n0 tests/shared/cloud/test_onprem_rgw_storage.py
cd shifter/engine/provisioner && uv run pytest tests/cloud/test_onprem_rgw_storage.py
cd shifter/shifter_platform && uv run ruff check . && uv run ruff format --check .
cd shifter/shifter_platform && uv run lint-imports --config ../../.importlinter
python3 scripts/adr_guard/adr_guard.py --all --level ci
```
