# Dedicated Keycloak identity

This design describes P07 of the [delivery plan](on-prem-deployment-delivery-3083.md) for issue #3099.
It expands [identity and authority](on-prem-deployment-design-3083.md#identity-and-authority) under [ADR-075](../adr/075-dedicated-on-premises-deployment.md).
It specifies the behavior for one installation.
The [reference](../technical/dev/onprem-keycloak.md) records the native evidence and its limits.
It makes no claim about support.

## Authority and data flow

Keycloak authenticates native users and service accounts.
Management owns the principal, immutable binding, session and credential limits.
OpenFGA supplies policy decisions for the active store and model.
The application also checks the current SQL scope and credential limits.
A valid token alone gives no permission.

The [deployment diagram](on-prem-deployment-design-3083.md#deployment-topology) shows the physical boundaries.
This diagram expands flows F1 through F3 at the identity boundary.

```mermaid
flowchart LR
    H[Human and browser]
    S[Service caller]
    subgraph Operator[Private operator boundary]
        D[Release deployer]
        J[(Journal and private facts)]
    end
    subgraph Identity[Restricted identity boundary]
        K[Keycloak]
        I[(Identity PostgreSQL)]
    end
    subgraph Custody[Secret boundary]
        B[(OpenBao KV and PKI)]
    end
    subgraph Application[Application boundary]
        A[Login and proof adapters]
        M[Management and cutover services]
        P[(Application PostgreSQL)]
        F[OpenFGA]
    end
    D <-->|Ownership and returned IDs| J
    D <-->|Scoped TLS and credential versions| B
    D <-->|Private realm configuration and IDs| K
    D -->|Exact bootstrap facts| M
    H <-->|HTTPS login and code| K
    H <-->|Callback and session cookie| A
    A <-->|Code exchange and signing keys| K
    A <-->|Account and session status| K
    S <-->|Client authentication and access token| K
    S -->|Bearer proof| A
    B -->|Separate client credentials| S
    B -->|Login and status credentials| A
    K <-->|TLS realm and session data| I
    A -->|Verified facts| M
    M <-->|Bindings and admission state| P
    M <-->|Pinned relationships and decisions| F
```

The operator records provider identifiers outside the cluster.
The browser returns a code to the application.
The application checks the evidence with Keycloak before management resolves the principal.
Service callers use a separate token exchange.
OpenBao supplies each consumer through its own duty.
The two databases have separate access controls.

## Installation and recovery

The `onprem-keycloak` command uses the existing release deployer.
The closed settings select one realm, HTTPS issuer, exact callback and logout addresses, client identities and service audience.
The issuer includes the exact realm path.
The settings contain only references to private inputs.
The [installation contract](on-prem-installation-contract.md) retains an empty runtime capability set.

P07 supplies an explicit identity configuration to the existing Django adapters.
The normal process selector still rejects an incomplete backend.
P10 supplies runtime secrets and database access.
P11 supplies the application profile and enables the complete startup path.

The release manifest identifies the Keycloak version, image digest and verified archive.
The example version is synthetic.
The deployer checks the release signature, source revision, image provenance and copied bytes before use.
The command accepts no arbitrary realm import, shell fragment, image override or extra server options.
The deployer uses confined private files, fixed arguments and bounded operations.

The operator lock protects the journal.
A Kubernetes Lease in the identity namespace protects cluster changes across operators.
Its holder is one installation and one command run.
Each change renews the lease and compares its holder and version first.
Loss of the lease stops further changes.
Another run can take the lease only after its expiry.

The deployer checks host fingerprints, foundation contracts, storage identity, OpenBao issuer and root revocation.

It compares the retained database system identifier with the live primary.
A stage name alone cannot establish readiness.

The journal records intent before each change.
Private custody records contain installation and object IDs, contract digests, credential versions and progress.
They contain no passwords, tokens or keys.

Only the exact previous settings without the optional identity section can authorize its addition.
The earlier settings must already declare the Keycloak database, certificate and OpenBao duties.
The identity stage cannot add those duties to an installed P04 or P05 configuration.
A release change also requires the declared previous digest.
An earlier stage can run again without erasing identity custody.

The deployer compares live object IDs and installation ownership before each retry.
Custody selects the realm, user and client identifiers before their creation.
These identifiers connect a lost response to one object in the owned realm.
Ambiguous results, foreign objects and missing retained identity stop the operation.

A retry cannot select an account by name or email.
Recovery requires the matching journal and service state.
A release rollback cannot undo SQL, realm or policy changes.

### Server and database

Keycloak runs in production mode on separate platform hosts in one cluster.
The restricted namespace uses the declared P05 service account.
Pods run without root privileges, added capabilities, host mounts or automatic API tokens.
The namespace has the P05 database client label.
The Pod policy restricts database access to the declared workload.

Default denial permits only the necessary DNS, database, peer, probe and approved HTTPS flows.
The edge exposes only the required browser paths.
Administrative paths and management probes stay private.
The public hostname remains fixed across replicas.

[OpenBao](on-prem-openbao-services.md) supplies scoped server certificates and trust material.
Clients check the certificate chain and server name.
Projected workload tokens have the OpenBao audience only.
The operator retains separate recovery keys.
Keycloak cannot unseal OpenBao.

[P05](on-prem-database.md) supplies the identity database and the `keycloak_runtime` login.
Database connection permission alone cannot initialize Keycloak.
A separate migration login controls only the identity schema during migration.
The pinned server supplies the schema changes.

The migration duty applies them before runtime starts.
The runtime login has schema access and only the necessary table and sequence privileges.
It cannot create objects, assume the owner role or read other databases.
Runtime starts with schema validation and verified TLS 1.3.
Reconciliation preserves these grants across P05 reruns.

Readiness requires the expected running digest, a healthy database connection and successful HTTPS realm discovery.
The observed issuer, endpoints, key set and client configuration must agree with the installation.
A successful probe cannot open application admission.

## Bootstrap and admission

Each installation run creates one temporary administrator client through the native Keycloak recovery command.
Keycloak requires all servers to stop before this command.
Thus each install, rotation or retirement run interrupts the identity service for a short time.
During this interval, new logins and due session checks fail closed.

The recovery command uses the migration duty and applies the pinned schema changes.
The temporary client configures the realm through the private interface.
The run removes this client before it records readiness, and the next run removes a client that an interruption left.
Operators with the migration duty can always create a new temporary administrator.
This recovery path does not use a stored administrator password.
No infrastructure administrator receives an application grant.

The deployer creates one native bootstrap user.
It checks the returned user ID against the realm record.
It records the issuer and ID as private `IdentityBootstrapFacts`.

Only an authorized administrator can confirm the email address after independent verification.
The realm prevents self-verification and unverified address changes.
Native account creation and administrator password reset need no SMTP service.
A password reset alone does not end the existing Keycloak sessions.
The administrator must also end the sessions of the user.
The next provider check then denies the application session.

The administrator completes password and OTP authentication before activation.
The client requires the realm assurance level for these two factors.
The signed ID token must confirm that level for the exact bootstrap subject.
Enrollment alone gives no evidence of a completed challenge.

The private activation check uses the login verifier without issuing an application session.

The operator starts a single-use code flow with a fixed callback address.
The command shows the login address and reads the returned address from its standard input.
The verifier checks the nonce, authentication time and returned subject in memory.
The strict audit record of the grant contains the principal and the assurance level.

A saved outcome cannot replace a live check.
The bootstrap grant and final verification require current evidence for the same identity.
A changed binding, missing factor or unavailable provider stops activation.

```mermaid
flowchart LR
    A[Recorded identity] -->|Exact facts on empty installation| B[Prepared principal]
    B -->|Plan digest and SQL intent| C[Policy pending]
    C -->|Verified MFA and pinned policy| D[Verified administrator grant]
    D -->|Readback and invalidation| E[Activated cutover]
    E -->|Matching store and model| F[Identity ready]
```

The existing cutover services prepare the first principal before the plan.
They reject a different first principal on a retained installation.
They verify the administrator relationship and invalidate earlier credentials before activation.
The runtime checks the active store and model again.
P11 owns the installed policy service and application startup sequence.
This sequence adds no second activation state machine.

## Human login and revocation

The dedicated selector requires Keycloak for login, logout, session checks and service proofs.
Missing, mixed or unknown settings cause refusal before network access.
AWS and GCP retain their own selectors.
The dedicated backend list excludes local platform password login and development login.
It keeps the existing local login for temporary CTF users.
The dedicated path never calls Cognito, Firebase, Google token verification or AWS STS.

The Keycloak backend uses the Mozilla OIDC protocol classes directly.
The Cognito subclass permits an email search and synchronizes groups.
These operations would violate the dedicated identity contract.
The dedicated transport checks TLS and rejects endpoint redirects.
Each request has a timeout and a response size limit.

The Django OIDC client uses Authorization Code with S256 PKCE, one-use state and nonce.
Both redirect addresses must match the configured HTTPS addresses exactly.
The verifier accepts only the configured algorithm and keys from the trusted realm.
It checks signature, exact issuer, sole client audience, authorized party, token type, times, nonce and assurance.
It rejects malformed subjects and mismatched UserInfo subjects.
The signed identity must have a nonempty email and literal boolean `email_verified=true`.

[ADR-009](../adr/009-aws-and-gcp-keep-provider-specific-identity-stacks.md) requires `VerifiedIdentity` before user lookup.
Only the exact case-sensitive issuer and subject can select an existing human.
An empty legacy issuer cannot match.
A first login can create a new unprivileged human only without a conflicting account.

Creation, binding and strict audit share one transaction.
No email match can join accounts.
Group, role and infrastructure claims cannot change membership, staff status, token eligibility or policy.
Temporary CTF users retain their separate origin and event checks.

One browser flow requires password and OTP for every native Keycloak user.
This rule does not apply to temporary CTF users.
They keep their local login and have no Keycloak account.
A user who receives administrator rights during a session already has this assurance.
The verifier rejects a login without the required assurance level.

The session contains the verified pair, provider session ID, assurance and times.
It contains no provider token.
Every use checks the local lifecycle and exact current binding.
The read-only status client checks the exact user ID, enabled state, verified email and active provider session.

Its rights exclude user changes, client management and application access.
A missing session, timeout or invalid reply denies a due check.
Only success advances the check time.
Concurrent checks cannot recreate a deleted session.
Provider calls occur outside SQL locks.

| Existing limit | Default | Permitted interval |
| --- | --- | --- |
| Absolute session age from authentication | 28800 s | 60 to 86400 s |
| Idle time | 1800 s | 60 to 3600 s |
| Provider check interval | 300 s | 1 to 300 s |
| Idle socket check interval | Smaller of 15 s and the provider interval | Existing socket timeout also applies |

Local logout removes the Django session before the provider redirect.
Failure at the provider cannot restore that session.
The application keeps no token, so Keycloak asks the user to confirm its own logout.
Account disablement and binding changes invalidate affected credentials through the existing lifecycle controls.

HTTP, socket and stored credential consumers use the same checks.
A local transaction check cannot renew remote assurance.
An inactive browser can retain a cookie until the next request.
The provider interval alone gives no measured revocation bound.

## Service proofs and rotation

Each service uses a separate confidential client with only the client credentials flow.
The realm maps one exact HTTPS service audience.
The verifier rejects ID tokens, human clients, extra audiences and tokens outside the short configured lifetime.

It checks the signature, issuer, service subject and authorized client.
The signed client must own the signed service account.
The registered admission then selects the exact subject.
The verifier uses bounded key retrieval and one controlled refresh for an unknown key.
An untrusted token cannot select a key URL.
A provider failure cannot select another verifier.

[ADR-066](../adr/066-account-principal-resource-scope.md) requires explicit admission.
Management resolves the active issuer, subject and audience to one service principal.
The registered scopes limit every policy decision.
A later operation checks the current admission again.
A Kubernetes token cannot satisfy this contract.

The maximum token age and overlap interval are finite release settings.
The key cache accepts 16 keys at most and expires after 300 seconds.
One refresh serves concurrent requests, with at most one request in 30 seconds.
Repeated unknown keys cannot cause unlimited requests.

Rotation uses two client identities for a bounded interval.
This permits overlap without a preview feature or a change to an immutable binding.
The operator stages the new credential in a separate OpenBao version.
An authorized application administrator registers the new service subject against the same principal with the same limits.
Browser and status clients retain their original duties without service grants.
The verifier accepts only the client selected for each login transaction.

This procedure applies to the browser, status and service clients.
Both clients must work during overlap.
Each consumer must complete its real operation with the new version.
Keycloak records a successful event for the new client after its publication.
The retirement step requires that event.
Each run compares both published clients with custody and OpenBao, and it does no login with a published new client.

A Pod annotation alone cannot prove use.
The administrator disables the old service admission before the operator retires the old client.

The retirement step requires an explicit refusal of the old credential.
An outage or an unknown answer stops the step.
For a service client, the step then waits until each earlier proof has expired.
After the wait, it authenticates to OpenBao again.
It destroys the old secret only after that time.

An interrupted change resumes from the recorded versions and live client IDs.
The retirement step records its intent before it disables the old client, so a second run can complete it.

After the overlap deadline, the retirement step closes an old client whose successor has no recorded use.
No background timer does this step.
No retry restores revoked authority.
A signed token can outlive its client until the retirement step ends.
Local admission revocation stops such a token at once.

## Security evidence and limits

| Threat and boundary | Control | Required observation |
| --- | --- | --- |
| Foreign release or cluster at installation | Provenance, lock, lease and object identity | Refusal before mutation and exact retry after interruption |
| Secret exposure across duties | Scoped KV, private inputs and separate SQL roles | Cross-duty denial and no secret in arguments, logs, reports or journal |
| False administrator at bootstrap | Returned ID, completed MFA and pinned policy | No grant on substitution or incomplete authentication |
| Account collision at login | Strict evidence and atomic binding | No new binding, privilege or session after refusal |
| Stale authority at a consumer | Current binding and bounded provider checks | Measured last success and first denial for each consumer |
| Stolen service proof | Exact client, tuple, lifetime and ceiling | Wrong audience and retired proof fail at the protected operation |
| False readiness after recovery | Database identity and realm readback | Restart retains the same users, clients and grants |

Audit records contain the operation, outcome and safe identifiers.
Exceptions exclude provider payloads.
A compromised realm administrator remains a risk to identity evidence.
Separate operator duties and application authorization limit that risk.

P17 owns coordinated recovery of the realm, SQL, OpenBao and policy state.
P18 alone qualifies the deployment.

## Technical sources

- [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html) and [OAuth security practice](https://www.rfc-editor.org/rfc/rfc9700.html)
- [Django OIDC settings](https://mozilla-django-oidc.readthedocs.io/en/stable/settings.html)
- [Keycloak administration](https://www.keycloak.org/docs/latest/server_admin/) and [REST API](https://www.keycloak.org/docs-api/latest/rest-api/index.html)
- [Single-cluster architecture](https://www.keycloak.org/high-availability/single-cluster/introduction) and [hostname configuration](https://www.keycloak.org/server/hostname)
- [Database configuration](https://www.keycloak.org/server/db), [schema migration](https://www.keycloak.org/docs/latest/upgrading/) and [PostgreSQL privileges](https://www.postgresql.org/docs/current/ddl-priv.html)
- [Temporary administrator](https://www.keycloak.org/server/bootstrap-admin-recovery) and [health checks](https://www.keycloak.org/observability/health)
