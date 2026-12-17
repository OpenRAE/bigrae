# ADR-071: Email delivery reports observed outcomes

## Status

Accepted 2026-10-29. Specializes ADR-051 for the CTF email channel (ADR-051-R14)
and amends PLAT-103. Issue
[#1525](https://github.com/Brad-Edwards/bigrae/issues/1525) records the work.
The [design](https://github.com/OpenRAE/bigrae/blob/dev/docs/architecture/email-delivery-design-1525.md) records the
architecture, the data flows, and the security controls.

## Context

CTF announcement state advanced before recipient outcomes were known. Workspace
invitations used a fire-and-forget thread pool, so a restart lost the send.
Administrator password reset reported success when the send failed. A console
backend printed signed links to logs. The issue review (#2080) forbids a second
email outbox. It requires retries, idempotence, and observable failure for each
claimed critical delivery.

## Decision

1. **CTF email uses the communication ledger.** Email is a `ChannelAdapter`.
   The `DeliveryAttempt` row is the durable command. The existing worker owns
   retry, backoff, and the attempt and elapsed ceilings. It checks the ceilings
   before I/O as well as after a result.
2. **The occurrence delivery state is persisted.** `CommunicationIntent`
   stores `delivery_state` separately from its release lifecycle. One locked
   derivation from committed rows writes it.
3. **Invitation and reset messages use one bounded synchronous attempt after
   commit.** The invitation stores its delivery status for the current
   generation. The reset API returns `reset_delivery_failed` when the backend
   does not accept the message. Resend is the retry. No second outbox exists.
4. **`shared.email.attempt_email()` is the only transport seam.** It makes one
   backend call within one wall-clock deadline. Each blocking read and write of
   the connection gets only the time left. It returns a closed outcome, a closed
   reason, and an optional validated receipt. SDK retries and django-ses
   automatic throttling are off.
5. **Non-delivering backends are unavailable outside development and test.**
   A console, file, or dummy backend sends nothing in a deployed runtime. The
   outcome is `unavailable`, never accepted.
6. **Idempotency is at the ledger level.** One command exists for each recipient
   and channel. Each attempt carries a stable Message-ID from the command key.
   A crash after provider acceptance and before settlement can send a duplicate.
   This at-least-once window is a documented limit.

## Consequences

- Provider acceptance is the strongest success claim. It is not mailbox
  delivery, read, or acknowledgement.
- An HTTP request that sends an invitation or reset waits up to the interactive
  timeout.
- Deployments that render a console backend report email as unavailable.
- Organizer-only alerts stay unavailable. The participant ledger has no
  organizer recipient contract (ADR-065).

## Summary

Email success is a backend acceptance observed by one bounded send attempt,
never a dispatch, a thread submission, or a release. CTF email is a
ChannelAdapter on the ADR-051 communication ledger: the DeliveryAttempt row is
the durable command and the existing worker is the only retry owner. Workspace
invitation and administrator password-reset messages use one bounded synchronous
attempt after commit; the invitation persists its delivery status for the
current generation and the reset API reports a non-accepted send. Resend is
their retry, and no second email outbox exists. shared.email.attempt_email is
the single transport seam: it enforces one wall-clock deadline on every socket
read and write of the attempt (SMTP, the requests-based Anymail ESPs, and SES
through a botocore before-send hook), disables SDK retries and django-ses
throttling sleeps, and returns a closed outcome, closed reason, and validated
optional receipt. Console, file, and dummy backends are unavailable outside
development and test runtimes. Idempotency is ledger-level: one command per
recipient and channel with a stable Message-ID; the crash window after provider
acceptance and before settlement is a documented at-least-once limit.

## Scope

`shifter_platform`

## Rules

### ADR-071-R1

CTF email delivery runs only through the communication ChannelAdapter seam and
the existing DeliveryAttempt worker. The worker enforces the attempt and elapsed
ceilings before transport I/O and after a retriable result, releases unattempted
claims on graceful shutdown, and persists CommunicationIntent.delivery_state
through one locked derivation from committed rows. In-app success is the
committed inbox receipt, not the wake-up command.

### ADR-071-R2

Workspace invitation and administrator password-reset email use one bounded
synchronous shared.email attempt after the triggering transaction commits. The
invitation records pending, accepted, failed, or unavailable for its current
generation only, and a later resend or revoke fences an earlier send. A
non-accepted reset send returns reset_delivery_failed. Neither path adds an
outbox, scheduler row, retry loop, or thread pool.

### ADR-071-R3

shared.email.attempt_email makes exactly one backend call that stops at one
wall-clock deadline, because each blocking socket operation gets only the
remaining time, returns a closed outcome and reason, and never logs a recipient,
body, provider text, or traceback. EMAIL_DELIVERY_AVAILABLE is false for
console, file, and dummy backends outside development and test runtimes; an
unavailable backend sends nothing and is never reported as accepted.

## Enforcement

- ci
- agent-policy

## Evidence

- `https://github.com/Brad-Edwards/bigrae/issues/1525`
- `docs/adr/071-observed-email-delivery-outcomes.md`
- `docs/architecture/email-delivery-design-1525.md`
- `docs/architecture/ctf-email-durable-delivery-preflight-1525.md`
- `shifter/shifter_platform/shared/email.py`
- `shifter/shifter_platform/shared/email_classification.py`
- `shifter/shifter_platform/shared/email_deadline.py`
- `shifter/shifter_platform/config/_email.py`
- `shifter/shifter_platform/ctf/services/communication/adapters/email.py`
- `shifter/shifter_platform/ctf/services/communication/delivery.py`
- `shifter/shifter_platform/ctf/services/communication/disposition.py`
- `shifter/shifter_platform/workspaces/services/_invitations.py`
- `shifter/shifter_platform/workspaces/services/_invitation_delivery.py`
- `shifter/shifter_platform/management/password_reset.py`
