# Install dedicated Keycloak identity

This guide runs the P07 `onprem-keycloak` command on an admitted dedicated cluster.
Complete P02 foundation, P03 storage, P04 OpenBao and P05 PostgreSQL before you run this command.
You can install the optional P06 messaging services before or after this command.
The [reference](../technical/dev/onprem-keycloak.md) lists the settings, limits and checks.

## Prerequisites

- The `bigrae.yaml` file contains the `identity` settings.
- The database settings declare the `keycloak_runtime` and `keycloak_migrator` duties in the `bigrae-identity` namespace.
- One OpenBao PKI role permits exactly the public hostname and the two Keycloak Service names.
- Exactly one OpenBao JWT role can read each identity duty, and it reads no other identity duty.
- The approved release directory contains `keycloak-images.tar.zst`.
- All private inputs are confined files with mode `0600`.

Prepare these private inputs:

1. Prepare the server certificate chain and its private key.
2. Prepare a JSON object with the passwords of the two identity database logins.
3. For the first installation, prepare a JSON object with these two temporary passwords:
   - `realm_administrator`
   - `application_administrator`

Each temporary password must have 14 characters or more.
The two temporary passwords must be different.

## Install the service

Each run stops the Keycloak servers for a short time.
New logins and due session checks fail during this interval.

```shell
uv run --project scripts/bootstrap scripts/bootstrap/deploy.py onprem-keycloak \
  --inputs <input-directory> \
  --release <release-directory> \
  --state <state-directory> \
  --server-cert-ref file:<server-cert-path> \
  --server-key-ref file:<server-key-path> \
  --database-credentials-ref file:<database-passwords-json-path> \
  --initial-passwords-ref file:<initial-passwords-json-path>
```

Omit `--initial-passwords-ref` after the first installation.
If a run stops, correct the reported cause and run the same command again.
Do not delete `identity-custody.json`.

## Verify the result

1. Confirm that the journal reached stage `identity-ready`.
2. Confirm that these files exist with mode `0600` in the state directory:
   - `identity-custody.json`
   - `identity-bootstrap-facts.json`
   - `identity-service-clients.json`
3. Delete the initial password file.

## Complete the first administrator login

1. Sign in to Keycloak as the application administrator.
2. Replace the temporary password.
3. Enroll an authenticator application.

The identity cutover commands use `identity-bootstrap-facts.json`.
On this backend, `identity_cutover_bootstrap --plan-digest` and `identity_cutover verify` show a login address.

1. Open the address in a browser.
2. Complete the password and OTP login.
3. Copy the complete final address from the browser.
4. Paste the address at the command prompt.

The browser can show an error page at the final address.
The address works one time only.

## Reset a password

1. Set a temporary password for the user in the Keycloak administration interface.
2. End all sessions of the same user.

A password reset alone does not end the existing sessions.

## Rotate a client

Use `browser`, `status` or the name of one declared service client.

1. Run the installation command with `--mode rotate-client --client <name>`.
2. For a service client, register the new subject from `identity-service-clients.json`.
   Use the existing service principal and the same scopes.
3. Restart the consumer with the new OpenBao version.
4. Do one real operation with the consumer.
5. For a service client, disable the old service admission in the application.
6. Run the installation command with `--mode retire-client --client <name>`.

The `retire-client` mode fails if the consumer did not use the new client.
For a service client, this mode takes up to 11 minutes, because each earlier proof must expire.
After the overlap deadline, this mode closes the old client and reports the failure.
If this mode stops, correct the reported cause and run the same command again.
A repeated command after a completed retirement changes no client.

## Limits

Do not treat unit tests or rendered manifests as production qualification.
P10 delivers the runtime credentials.
P11 delivers the edge route and the application profile.
P18 owns physical qualification and support activation.
