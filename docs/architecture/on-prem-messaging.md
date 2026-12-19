# Dedicated RabbitMQ and Redis messaging services

This explanation defines the P06 messaging and advisory-cache foundation for [issue #3098](https://github.com/OpenRAE/bigrae/issues/3098).
It applies [ADR-075](../adr/075-dedicated-on-premises-deployment.md), the [accepted design](on-prem-deployment-design-3083.md), and the [preflight](on-prem-messaging-preflight-3098.md).
The [platform foundation](on-prem-platform-foundation.md), [storage service](on-prem-storage.md), and [OpenBao service](on-prem-openbao-services.md) supply the hosts, Ceph block storage, and internal PKI.
P09 (#3101) owns runtime queue and event adapters, P11 owns application projections, P17 owns backup recovery, and P18 owns qualification.

## Components and contracts

The installation loader owns operator intent through an optional closed `messaging` settings block.
The release manifest pins the RabbitMQ archive, Redis archive, and reviewed configuration file.
The existing deployer runs `onprem-messaging` through `deploy.py` and `verified-deploy.sh`.
No parallel configuration schema, runtime capability, or admission exception is introduced.

Three RabbitMQ members run in a dedicated namespace (`bigrae-rabbitmq` by default), one per platform host.
Each member uses a stable broker name, a Ceph-backed persistent volume, and `OnDelete` updates.
A PodDisruptionBudget keeps at least two members available during planned maintenance.
Readiness probes avoid restarting a minority member during quorum loss.
Every declared queue duty uses quorum replication across all three members.

Redis runs as one private endpoint in a dedicated namespace (`bigrae-redis` by default).
It serves Channels on logical database 0 and the launch-admission cache on logical database 1.
Redis Cluster is excluded because it cannot serve multiple logical databases.
Redis remains advisory and never authorizes or recovers lifecycle state.
When Redis is unavailable, launch admission continues to fail closed with HTTP 503.

Both services run as non-root UID and GID `999` under the `restricted` Pod Security Standard.
Service accounts disable default Kubernetes API token automounting.
Only TLS listeners are exposed: AMQPS (`5671`), RabbitMQ HTTPS management (`15671`), metrics (`15691`), and Redis TLS (`6379`).
Plaintext listener ports remain disabled.

## Security and custody

RabbitMQ disables the default `guest` account.
Separate duty credentials govern administration, publication, consumption, probes, and cluster joining.
Each duty receives exact virtual-host permissions for configure, write, and read operations.
Redis uses one URI-safe generated password matching the existing `config/_redis.py` password-only client posture.
Password-based clients do not require TLS client certificates.

Generated passwords and the Erlang cookie are created once and saved in private `0600` custody before use.
Reruns reuse existing winning credentials and never regenerate cookies or passwords.
The `messaging-state.json` metadata file stores only SHA-256 digests, node names, serial numbers, and verification flags.
Process arguments never contain passwords, cookies, tokens, or connection URLs.
OpenBao PKI issues server certificates with exact DNS and IP SAN bounds and overlap retention during rotation.

```mermaid
flowchart LR
    subgraph Custody[Operator custody boundary]
        Op[Installation operator]
        State[(Locked journal and messaging-state.json)]
        Creds[(Private 0600 credential custody)]
    end
    subgraph Cluster[Trusted RKE2 platform boundary]
        Bao[OpenBao PKI and secret boundary]
        Rmq[Three RabbitMQ quorum members]
        Ceph[(Ceph RBD persistent volumes)]
        Red[Single authenticated TLS Redis]
        App[Declared platform client Pods]
    end
    Op -->|F1: verified release and manifests| Rmq
    Op -->|F2: verified release and manifests| Red
    Op -->|F3: exclusive lock and safe digests| State
    Op -->|F4: one-time URI-safe secrets and cookie| Creds
    Bao -->|F5: internal CA and rotating TLS leaves| Rmq
    Bao -->|F6: internal CA and rotating TLS leaves| Red
    Rmq -->|F7: durable queue and DLQ state| Ceph
    App -->|F8: AMQPS 5671 confirmed publish and ack| Rmq
    App -->|F9: TLS 6379 DB 0 channels and DB 1 cache| Red
```

Text alternative: the operator verifies release digests, locks local state, and stores one-time credentials in private custody.
OpenBao issues internal TLS certificates to RabbitMQ and Redis.
Three RabbitMQ members persist quorum queues and dead letters on Ceph RBD volumes.
Platform clients connect only over AMQPS and TLS Redis.

## Message durability and failure boundaries

RabbitMQ configures `overflow: reject-publish` on every active queue duty.
It rejects new publications under quota pressure instead of deleting pending messages.
Dead-letter queues have separate byte and count bounds and cannot route back to active queues.
Publisher confirms verify broker receipt, and `mandatory` flags detect unroutable messages.
Consumers acknowledge messages only after handler success; lost confirms permit duplicates, so SQL inbox and outbox tables retain authority.

Redis sets explicit `maxmemory`, container memory limits, `maxclients`, and an eviction policy (`noeviction` by default).
Optional Redis persistence stores data on a protected PVC, which is never classified as an authoritative backup.
Losing Redis clears transient channel state and resets or blocks admission until service recovers.

## Security controls and verification

| Threat and boundary | Control | Verification |
| --- | --- | --- |
| Weak or plaintext transport | TLS-only AMQPS, HTTPS management, and TLS Redis with pinned internal CA | Manifest tests, TLS handshake checks, and plaintext port denial |
| Secret exposure in argv, logs, or state | Private `0600` custody, value-free state JSON, URI-safe passwords, and `ProcessRunner` sanitization | Sentinel leakage tests across stdout, stderr, manifests, and errors |
| Credential reuse or drift on rerun | Persist generated winners before use; reject foreign or altered state | Idempotent rerun and predecessor-binding tests |
| Unauthorized vhost or queue access | Disabled `guest` account and duty-scoped RabbitMQ permissions | Config validation and native credential-denial probes |
| Message loss or cyclic dead letters | Quorum queues, `reject-publish`, bounded DLQ, cycle validator, and `OnDelete` updates | Schema cycle refusal, quorum placement, confirm, and persistence probes |
| Minority-quorum restart storm | PodDisruptionBudget (`minAvailable: 2`) and safe readiness checks | Manifest policy checks and host-loss simulation |
| Pod privilege escalation or lateral traffic | `restricted` Pod Security Standard and default-deny NetworkPolicies | Manifest security-context tests and network-policy tests |
| Multi-DB Redis incompatibility | Single-endpoint Redis serving DB 0 and DB 1 | Configuration and DB-isolation probe tests |

## Operating limits

Single-endpoint Redis does not provide automatic host-failure continuity.
Redis Sentinel or cluster redesign requires a separate architectural decision.
Physical host-failure tolerance, Ceph persistence across outages, and live TLS rotation require running-cluster verification.
Unit tests and rendered manifests verify contract mechanics, not qualified deployment support.
Only P18 opens the dedicated support profile after complete hardware qualification.
