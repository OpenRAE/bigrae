# Dedicated Ceph RADOS Gateway (RGW) storage adapters

This preflight applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md) to [issue #3100](https://github.com/OpenRAE/bigrae/issues/3100) at `574771b09`.
The [accepted design](on-prem-deployment-design-3083.md) requires proof that concurrent writes cannot replace validated bytes.
The [Ceph installation checks](on-prem-storage.md) establish neither atomic creation nor application authority.

## One adapter, two callers

The application and provisioner already use `shared.contracts.cloud.types.ObjectStorage`.
The provisioner image copies only the inert `shared` initializer and `shared.contracts` from the platform package.
Keep one complete Django-free implementation in `shared.contracts.cloud`, with the existing exceptions and [factory boundaries](unified-cloud-adapters-preflight-3058.md).
Exercise it through both callers with explicit inputs.
Preserve the AWS and GCP contracts, including AWS bucket ownership checks.

Adding `BackendCapability.STORAGE` alone would pass the empty-capability checks in both `config/_runtime_env.py` and provisioner `cloud/provider.py`.
Keep `ONPREM_BUNDLE`, both `get_object_storage` capability checks and shell secret hydration closed in P08.
[P10, P11 and P18](on-prem-deployment-delivery-3083.md) own runtime credentials, application and Job configuration, and qualification respectively.
No new environment parser, public settings, operation fields or lifecycle controller are necessary.

## Authority and transport

| Boundary | Required behavior |
| --- | --- |
| Installation | Use `installation.loader` and `OnpremSettings.storage` for the distinct RGW hostname, unique duty and bucket names, quotas and TLS references. The installation CA verifies both service and external names under `onprem_storage_tls.py`. |
| Client construction | Bind each workload to its permitted duties, actual buckets, object operations and key namespaces. Inject separate internal and signing endpoints, verified trust, signing region, scoped credentials and transfer bounds. A new bucket or credential rotation changes these bindings. Reject missing, expired or mismatched bindings before I/O or signing. |
| Provider policy | P03 uses bucket owners that can enable versioning. Neither `maxBuckets: 1` nor [OpenBao](on-prem-openbao-services.md) KV read access limits object operations. Require independent RGW enforcement. Separate version reads, staging writes, installation, tagging and cleanup. Deny unrelated objects, listing, administration and recovery deletion. Never give workloads the bootstrap owner keys. |
| Network | Use boto3 and botocore with path-style SigV4, explicit timeouts and bounded retries. P03 probes use `INTERNAL_RGW_SERVICE` on HTTPS port 8443 and signing region `us-east-1`. The RGW NetworkPolicy selects consumer namespaces by `bigrae.io/rgw-consumer`. Preserve restricted egress. Exclude ambient AWS credentials, metadata discovery, endpoint overrides, unapproved proxies and redirects. |
| Runtime handoff | Preserve `GeneratedOutput` sensitivity rules, role inventories, `config/env-manifest.json`, `engine/ecs/_env.py`, `sensitive_env.split_env`, `_job_manifest.py` and the provisioner Job admission policy. The classifier treats `_ID` and `_URL` as pointers and misses `_SECRET_ACCESS_KEY`. Never forward credentials or signed URLs as literals. Current Job volume rules also exclude arbitrary Secret mounts. |

## Object identity and limits

Use the existing identity mapping with exact integer `content_length`, unquoted `etag` and opaque `version_id`.
Reject incomplete supplied identities, invalid lengths and missing or sentinel versions.
An ETag can repeat across versions and cannot replace SHA-256.
Bind range and full GETs to `VersionId` and `IfMatch`.
Check the returned version and ETag before writing to a sink.
Check the range, declared length and actual bytes before accepting a result.

If callers omit identity, resolve the exact version internally.
Never replace a supplied version with the latest version.
Keep the positive `max_bytes` contract, bounded chunk reads and separate prefix and full-object semantics.
Handle zero-length objects, ignored ranges, truncation, short writes and oversized streams.
Close response bodies on every exit and leave caller sinks open.

Preserve non-seekable uploads from `shared.raes.content_payload` and the exact size, free-space and digest checks in provisioner `realization/guest/content_payload.py`.
ADR-032-R9 precludes a fixed size cap on this delivery path.
Keep the separate limits in `shared.raes.object_source` and `worker_trial/ops.py`.

Both `upload_new_object` and conditional installation require atomic destination absence.
AWS `CopySourceIfMatch` alone cannot provide this guarantee.
Use server-side copy only with verified source and destination conditions.
Otherwise use a bounded version read and one atomic `PutObject` with `IfNoneMatch="*"`.
Never substitute an existence check, ordinary copy or unconditional multipart completion.

Conditional copy has no byte-limit argument.
Use the validated source length within the caller's configured copy limit.
CMS permits 2 GiB installers, but the chart defaults to 256 MiB for portal temporary storage.
Private temporary storage needs sufficient capacity for concurrent transfers and cleanup on every exit.
Refuse unsupported sizes before issuance and document the effective limit.

## Publication and recovery

Mission Control retains the `UploadInitiation` response and serializers.
CMS `_scoped_uploads.py` owns completion tokens, current and initiating credential checks, scope, budget locks and strict audit.
Preserve immutable `AgentUpload` evidence and keep storage I/O outside SQL locks.

The copy contract returns no version, and tagging and subsequent HEAD use the current key.
Exclude other writers and verify the installed bytes before publication.
`_installer_integrity.py` checks the installed digest.
`create_uploaded_file` checks installed size and saves the observed identity with the staged digest.
Test same-size replacement between creation and publication.

**A refused write does not prove ownership of the destination.**
CMS marks an explicit precondition refusal as settled and cancels that upload.
`_upload_cleanup.py` can then delete the installation key on expiry.
Prove exclusive custody through reconciliation or withhold deletion when ownership is uncertain.
Preserve ADR-066 reservations, late-write sweeps and retirement checks.
A delete marker does not establish version erasure or quota recovery.

Use `ObjectPreconditionError` for definite conflicts.
An ambiguous timeout remains a `CloudStorageError`, even if a retry encounters the first write.
Only definite object absence permits `object_exists` to return false.
Distinguish quota exhaustion from permission denial even when both return 403.

Use fixed diagnostics without raw exception chains, SDK traces, keys, tags, credentials or URLs.
Preserve `shared.api.errors`, audit integrity checks and provisioner `_classify_failure`.
`shared.contracts.log_sanitize.safe_log_value` escapes control characters but leaves secrets readable.
Use `safe_log_fingerprint` only when correlation needs a private identifier.

## Signed access and evidence

Sign the exact reachable HTTPS origin, method, bucket, key and bounded lifetime.
Never rewrite a signed host.
Browser PUTs use `application/octet-stream` and the admitted length.
Treat them as replayable until expiry and retain final size checks.
P11 must reconcile exact-origin CORS, `_browser_security.py` connection policy and `ctf/s3.py` download validation.
Keep displayed content same-origin and reuse `attachment_disposition`.

CTF attachment requests omit `object_version`.
After `FileDownloadView` authorizes access, resolve the version and sign that exact GET.
Installer downloads require the retained version and SHA-256 in both `instances/agent_assets.py` and `range_terraform/variables.py`.
Never infer a missing installer version from HEAD.

Preserve zero-egress denial and authenticated RAES delivery.
The Linux and Windows installer templates currently pass URLs in curl arguments.
Do not expose RGW capabilities through process arguments, environment, rendered state or logs.
Signing alone cannot qualify guest delivery.

Use synthetic SDK contract tests and the existing CMS recovery tests.
Require service evidence against the release-pinned RGW for concurrent replacement, identical ETags and competing creators.
Check signed requests, denial across duties and cleanup after conflicts.
Verify one winner and unchanged bytes after reconciliation.
Record redacted limits and results separately from unit checks.
An unverified or failed atomicity guarantee keeps admission closed.
