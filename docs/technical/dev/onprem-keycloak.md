# Dedicated Keycloak identity reference

The `onprem-keycloak` command installs the P07 identity service on an admitted dedicated cluster.
The Django adapters use this service for human login, session checks and service proofs.
The backend retains empty runtime capabilities, so a normal process still refuses to start with this backend.
Only P18 opens the dedicated support profile after measured qualification.

The [operator guide](../../how-to/install-onprem-keycloak.md) gives the steps.
The [architecture explanation](../../architecture/on-prem-keycloak.md) gives the data flows, threats and controls.

## Command modes

| Mode | Effect |
| --- | --- |
| `install` | Installs or verifies the service, realm, clients and OpenBao credentials. |
| `rotate-client` | Creates and publishes the next client. The old client continues to work. |
| `retire-client` | Removes the old client after recorded use of the new client. |

`--client` selects `browser`, `status` or one declared service client.
All paths must resolve inside `BIGRAE_ONPREM_ROOT` without symbolic links.
Each mode stops the servers, because the native recovery command requires stopped servers.
Each mode also compares the published credentials in Keycloak and OpenBao with the retained identifiers.
For a service client, `retire-client` waits for `access_token_seconds` and 30 seconds after it closes the old client.

## Installation settings

| `identity` setting | Permitted value | Default |
| --- | --- | --- |
| `replicas` | 2 to 3 | 2 |
| `access_token_seconds` | 60 to 600 | 300 |
| `rotation_overlap_seconds` | 600 to 86400 | 3600 |

The section also declares the realm, public hostname, server PKI role, two administrators and service clients.
The names `browser` and `status` are not permitted for a service client.

## Private state

| File | Content |
| --- | --- |
| `identity-custody.json` | Installation, database, realm, user and client identifiers, and rotation progress |
| `identity-bootstrap-facts.json` | Issuer and subject of the first application administrator |
| `identity-service-clients.json` | Issuer, audience, client identifiers and subjects for service admission |

These files have mode `0600` and contain no password, token or key.
OpenBao holds the client credentials.
The `browser` and `status` credentials are in the `identity-application` duty.
Each service credential is in its own `identity-service-<name>` duty.
One OpenBao JWT role can read only one of these duties.

## Application environment

`AUTH_PROVIDER=keycloak` and `CLOUD_PROVIDER=onprem` require each other.
A missing value, a value of another provider or `DJANGO_DEBUG=true` stops the process.

| Variable | Purpose |
| --- | --- |
| `KEYCLOAK_ISSUER` | Exact public issuer with the realm path |
| `KEYCLOAK_INTERNAL_URL` | Private origin for all server requests |
| `KEYCLOAK_PORTAL_URL` | Public application origin for the fixed callback addresses |
| `KEYCLOAK_CA_FILE` | Absolute path of the trusted CA |
| `KEYCLOAK_CLIENT_ID`, `KEYCLOAK_CLIENT_SECRET` | Browser client |
| `KEYCLOAK_STATUS_CLIENT_ID`, `KEYCLOAK_STATUS_CLIENT_SECRET` | Read-only status client |
| `KEYCLOAK_SERVICE_AUDIENCE` | Exact audience of service proofs |
| `KEYCLOAK_ACCESS_TOKEN_SECONDS` | Maximum service token lifetime, 60 to 600 |

## Protocol checks

| Proof | Required evidence |
| --- | --- |
| Human login | RS256 signature, exact issuer, one audience, authorized party, ID token type, nonce, PKCE, `acr=bigrae-mfa`, provider session, literal verified email and equal UserInfo subject |
| Session check | Exact native binding, enabled account, verified email and live provider session |
| Service proof | RS256 signature, exact issuer, one audience, access token type, equal client claims, service account name, bounded lifetime and active admission |

The adapter does not search by email and does not read group or role claims.
A first login with the email of an existing platform account is refused.
Temporary CTF users keep their local login and have no Keycloak account.

## Operating limits

| Item | Limit |
| --- | --- |
| Request time | 3 s to connect, 5 s for each read, 10 s for the response body |
| Response size | 1 MiB |
| Signing keys | 16 keys, 300 s age, one request in 30 s |
| Clock tolerance | 10 s |
| Kubernetes Lease | 300 s without renewal before takeover |
| Client use events | 30 days |

A failed key request can delay recovery by 30 s after an outage.
A revoked session can continue until the next provider check.
`IDENTITY_SESSION_RECHECK_SECONDS` sets that interval, with a maximum of 300 s.

A signed service token can continue to verify until its expiry.
The application admission gives immediate revocation.

A native test ran on one host on 2026-12-23 with a recheck interval of one second.
Each consumer used its own login session.
The table gives the seconds from the provider event to the last access and to the first refusal.

| Event | Consumer | Last access | First refusal |
| --- | --- | --- | --- |
| Provider logout | HTTP request | 0.63 | 0.75 |
| Provider logout | WebSocket session | 0.76 | 0.86 |
| Provider logout | Stored session reference | 0.77 | 0.90 |
| Account disablement | HTTP request | 0.50 | 0.66 |
| Account disablement | WebSocket session | 0.67 | 0.76 |
| Account disablement | Stored session reference | 0.83 | 0.93 |

These values are not a limit for a production installation.

## Checks

```shell
cd scripts/bootstrap
uv run pytest tests/test_onprem_keycloak.py
uv run pytest -m integration tests/test_onprem_keycloak_live.py
```

```shell
cd shifter/shifter_platform
uv run pytest -n0 tests/config/test_keycloak.py
KEYCLOAK_NATIVE_TESTS=1 uv run pytest -n0 tests/config/test_keycloak_native.py
```

The native tests need Docker.
They start the pinned Keycloak and PostgreSQL images with the installer SQL, server options and realm document.
A private socket carries the synthetic client credentials between the two test processes.
The [OpenBao live test](https://github.com/OpenRAE/bigrae/blob/dev/scripts/bootstrap/tests/test_onprem_openbao_live.py) writes, reads and destroys the client credentials on a real three-member cluster.
These tests do not cover network isolation, a multiple-host installation or credential delivery to a running consumer.
