# Dedicated PostgreSQL services

This explanation defines the P05 database service for [issue #3097](https://github.com/OpenRAE/bigrae/issues/3097).
It applies the [accepted design](on-prem-deployment-design-3083.md), [ADR-075](../adr/075-dedicated-on-premises-deployment.md), and the [database preflight](on-prem-database-preflight-3097.md).
It builds on the [platform foundation](on-prem-platform-foundation.md), [dedicated storage](on-prem-storage.md), and [OpenBao services](on-prem-openbao-services.md).
P18 remains the qualification boundary.

## Components and authority

The installation loader owns typed database intent in `settings.database`.
The release manifest owns the CloudNativePG chart, image archive, and reviewed configuration pins.
The existing deployer runs `onprem-database` against the admitted cluster.
CloudNativePG owns PostgreSQL replication, promotion, and instance reconciliation across three host-separated instances.
Data and WAL volumes use the retained P03 `dedicated-ceph-block` StorageClass.

Superuser access stays disabled (`enableSuperuserAccess: false`).
Server and replication certificates come from P04 OpenBao PKI roles with verified DNS SANs and key usages.
`pg_hba.conf` requires TLS with `scram-sha-256` for client logins and `cert` for replication.
Plaintext connections are rejected through explicit `hostnossl` rules.

Six authority categories keep credentials separate: application, provisioner, policy, identity, migration, and recovery.
Separate databases isolate `bigrae`, `openfga`, `keycloak`, and `guacamole`.
Application (`portal_runtime`) and provisioner (`provisioner_lambda`) share the application database through restricted grants.
Runtime logins never inherit `SUPERUSER`, `CREATEROLE`, `CREATEDB`, `REPLICATION`, or `BYPASSRLS`.

## Trust and data flows

```mermaid
flowchart LR
    Operator[Authorized operator]
    Release[Signed release artifacts]
    subgraph Local[Operator custody boundary]
        Deployer[Installation loader and database deployer]
        Custody[(Locked journal and database-custody.json)]
    end
    subgraph Cluster[Trusted platform cluster boundary]
        InputPolicy[CNPG CR admission policy]
        PodPolicy[Restricted Pod admission policy]
        CNPG[CloudNativePG operator]
        PG[(Three host-separated PostgreSQL instances)]
        RGW[HTTPS RGW backup bucket]
    end
    Operator -->|Validated settings and TLS references| Deployer
    Release -->|Verified chart, images, and configuration| Deployer
    Deployer -->|Certificate serials and contract digest| Custody
    Deployer -->|Constrained Cluster and ScheduledBackup CRs| InputPolicy
    InputPolicy -->|Admitted database intent| CNPG
    CNPG -->|Restricted Pods| PodPolicy
    PodPolicy -->|TLS 1.3 and SCRAM instances| PG
    PG -->|Encrypted WAL and base backups| RGW
```

## Security controls and failure behavior

| Threat or boundary | Control | Verification |
| --- | --- | --- |
| Plaintext SQL or wrong server identity | `ssl_min_protocol_version: TLSv1.3`, verified SAN/EKU certs, and `hostnossl ... reject` | Certificate SAN/EKU and `pg_hba.conf` contract tests |
| Cross-database or privilege escalation | Distinct databases, `REVOKE ALL FROM PUBLIC`, and non-privileged role checks | Recording-cursor privilege verification and SQL composition tests |
| Unbounded operator or Pod mutation | Fail-closed `ValidatingAdmissionPolicy` (`Deny`) and restricted PSS | Policy and manifest hardening tests |
| Undeclared cluster network access | Default-deny `NetworkPolicy` in `cnpg-system` and `bigrae-database` | Policy port and selector tests |
| Credential leakage in argv or custody | Client-side SCRAM-SHA-256 verifiers and value-free `database-custody.json` | SCRAM verifier and custody schema tests |
| Insecure backup transport | HTTPS-only `barmanObjectStore` endpoint and scoped bucket secret refs | Cluster manifest and input-policy tests |

## Operating limits and verification status

Replication and retained Ceph volumes do not replace off-cluster encrypted backups.
P17 owns the separate backup server, retention authority, and coordinated recovery sets.
P05 delivers installation contracts, admission/network policies, SQL duty separation, and unit tests.
Live three-host failover, backup restore, and effective-privilege execution remain unverified until run against a real cluster.
Only P18 opens the dedicated support profile after qualification.
