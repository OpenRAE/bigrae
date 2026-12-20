# Dedicated Ceph RGW storage adapters

This explanation defines the P08 storage adapter for [issue #3100](https://github.com/OpenRAE/bigrae/issues/3100).
It applies the [accepted design](on-prem-deployment-design-3083.md), [ADR-075](../adr/075-dedicated-on-premises-deployment.md), and the [RGW preflight](on-prem-rgw-preflight-3100.md).
It builds on the [dedicated Ceph storage](on-prem-storage.md) service.
Runtime activation belongs to P10 and P11; P18 owns live qualification.

## Components and boundary

One Django-free adapter in `shared.contracts.cloud.onprem.storage` implements `ObjectStorage`.
The application (`shared.cloud.onprem.storage`) and provisioner (`cloud.onprem.storage`) re-export that class.
The provisioner image already copies `shared/contracts` from the platform package.
No parallel storage interface, exception hierarchy, or cloud fallback exists.

`RGWStorageConfig` binds each instance to explicit transport, trust, credential, and `RGWScopeBinding` rules.
It separates `internal_endpoint` from `signing_endpoint`, supports separate signing credentials, and disables proxies and ambient credential lookup.
Internal, non-retrying create-only, and signing clients all require HTTPS, path-style SigV4, and a readable CA bundle file.

`ONPREM_BUNDLE` retains empty runtime capabilities in P08.
Both `get_object_storage()` and `resolve_cloud_provider()` remain closed until P10 and P11 wire runtime configuration.

## Data flows

```mermaid
flowchart LR
    Caller[Application or provisioner caller]
    Adapter[RGWObjectStorage]
    Scope[Bucket, operation, and key-prefix guard]
    Temp[(Private staging file)]
    Internal[Internal RGW HTTPS endpoint]
    NoRetry[Non-retrying create-only RGW client]
    Signer[Local SigV4 signer]
    Client[Browser or guest with signed URL]
    Caller -->|Object operation and optional expected_identity| Adapter
    Adapter --> Scope
    Scope -->|VersionId and IfMatch GET| Internal
    Scope -->|Non-retrying IfNoneMatch PUT| NoRetry
    Internal -->|Verified response identity and bounded stream| Adapter
    Adapter -->|Conditional copy staging| Temp
    Temp -->|Non-retrying IfNoneMatch PUT| NoRetry
    Caller -->|Presign request and expiry| Adapter
    Adapter -->|Resolved VersionId and signing credentials| Signer
    Signer -->|Short-lived URL| Client
```

Signed URLs never rewrite the host after signing.
The signing client performs local SigV4 computation without network calls.

## Security controls and failure behavior

| Threat or boundary | Control | Verification |
| --- | --- | --- |
| Ambient credential or proxy hijack | Explicit internal and optional signing credentials, and `proxies={}` on all clients | Client construction unit tests |
| Plaintext or untrusted TLS | HTTPS-only endpoints without userinfo/query/fragment and required CA bundle file | Invalid config and missing CA tests |
| Whole-bucket or cross-prefix access | `RGWScopeBinding` checks bucket, operation, exact key, or trailing-`/` namespace prefix before every call and signing request | Disallowed bucket, operation, adjacent-prefix, exact-key, and traversal tests |
| Object replacement during read (TOCTOU) | Require non-sentinel `version_id` and unquoted `etag`; bind `VersionId` and `IfMatch`; verify response identity before writing | Version mismatch, ETag mismatch, and stream closure tests |
| Versionless signed download drift | `generate_presigned_download_url` resolves the exact version via `head_object` when omitted and refuses missing or sentinel versions | Version-resolution and missing-version refusal tests |
| Oversized, short-write, or truncated stream | Reject declared oversize before stream open; cap chunked reads; loop short writes fail-closed; verify `ContentLength`; catch streaming SDK errors; unlink partial files | Oversize, ignored Range, short-write, zero-progress, truncation, and mid-stream SDK exception tests |
| Competing destination creation | `upload_new_object` and `copy_object_conditional` use a non-retrying client (`total_max_attempts=1`) with `IfNoneMatch="*"` | Botocore `total_max_attempts=1` check, oversize refusal, and temp cleanup tests |
| Unsafe cleanup after ambiguous write | Map only definite non-retried HTTP 412 / `PreconditionFailed` to `ObjectPreconditionError`; keep post-retry 412, HTTP 409, and timeouts as `CloudStorageError` | 412 vs post-retry 412 vs 409 vs timeout classification tests |
| Credential or payload leakage | `repr=False` on secrets; fixed value-free errors with `from None`; `safe_log_fingerprint` in logs | Repr, exception chain, and log redaction tests |

## Operating limits

Client-side `RGWScopeBinding` checks are defense in depth only.
P03 bucket-owner credentials have excessive authority for runtime workloads and must never be issued to them.
P10 and P11 must provision independently enforced RGW bucket policies per duty, operation set, and key namespace.
Adjacent AWS/GCP storage adapters and `ctf/s3.py` retain their existing optional-version signature outside P08.
Before P10, P11, and P18 open `onprem/dedicated` admission, three existing cross-subsystem boundaries require separate changes:

- CMS `_scoped_uploads.py` and `_upload_cleanup.py`: distinguish a definite create-only refusal from an ambiguous write without deleting an unowned destination.
- Named-file publication: verify installed bytes against the staged digest across conditional copy.
- Guest installer delivery (`linux_xdr_agent_install.py`, `xdr_agent_install.py`, and Windows `GuestSSHExecutor`): replace URL-bearing rendered scripts and `-EncodedCommand` arguments with a protected transport channel.

Unit tests with stubbed clients do not establish live Ceph RGW behavior.
Before P18 opens the dedicated support profile, live tests against the pinned RGW must verify:

- Concurrent overwrite rejection with identical ETags and competing destination creators.
- Exact-object policy denial across workload duties and quota exhaustion responses.
- Signed PUT and GET enforcement against the external HTTPS origin.
- Temporary storage sizing for concurrent `copy_object_conditional` transfers (default `max_copy_bytes` is 256 MiB).
