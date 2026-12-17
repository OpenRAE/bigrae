# Design explanations and references

Designs describe a decision, proposal, or implementation boundary.
Their status and evidence limits apply even when source code exists.
An approved design does not establish production activation or live qualification.

## Current design routes

| Subject | Explanation and applicability |
| --- | --- |
| Contributor tooling retirement | [Retirement preflight](contributor-tooling-retirement-preflight-3052.md) records the removed tools, the preserved hooks, and the quality-contract boundaries for #3052 |
| Django migration history | [Squash preflight](django-migration-squash-preflight-3053.md) records replacement compatibility, physical schema ownership, database security controls, and tenant evidence for #3053 |
| Provisioner packages | [Responsibility-package preflight](provisioner-packages-preflight-2864.md) records import, deployment, contract, and security boundaries for #2864 |
| Range backends | [Backend interface design](range-backend-interface-2870.md) selects the EC2 or GCE backend through one interface and shares one guest verification sequence for #2870 |
| Identity | [Integrated identity cutover](identity-cutover-2321-proposal.md) records S8 approval, integration corrections, and verification limits |
| Authorization surface inventory | [S8 inventory design](s8-authorization-surface-inventory-3045.md) defines the inventory source and coverage checks for #3045 |
| Provider identity | [AWS integration](aws-native-identity-integration-2313.md) and [GCP integration](gcp-native-identity-integration-2320.md) state their provider-specific evidence limits |
| Content and range authority | [Authority proposal](content-range-authority-2319-proposal.md) and [gateway revalidation](guacamole-gateway-revalidation-2319-proposal.md) describe the approved boundaries |
| Communications | [Console boundaries](ctf-communications-console-boundaries-2052.md) and [participant inbox](ctf-participant-inbox-boundaries-2053.md) specialize the communication design |
| Email | [Ledger templates](ctf-ledger-email-template-boundaries-580.md) and [recipient time zones](ctf-recipient-time-zone-582.md) record accepted design constraints |
| Scoreboards | [Refresh design](ctf-scoreboard-refresh-576.md) explains the 30-second update boundary; [dual-scoreboard design](ctf-dual-scoreboards-2968.md) adds the individual and team boards; its [preflight](ctf-dual-scoreboards-preflight-2968.md) records selection and access boundaries |
| Team solve attribution | [Solver name design](ctf-team-solver-name-2997.md) shows the teammate who solved a challenge first; its [preflight](ctf-team-solve-attribution-preflight-2997.md) records identity, projection, and refresh boundaries |
| Leaderboard controls | [Sorting and filtering preflight](ctf-leaderboard-controls-preflight-3001.md) records browser controls, official-rank preservation, bracket semantics, and existing security boundaries |
| Leaderboard sort and filter | [Controls design](ctf-leaderboard-controls-3001.md) adds a browser-side name filter and sort to the participant scoreboards |
| Leaderboard graphs | [Graph design](ctf-leaderboard-graphs-3004.md) adds score-over-time graphs to the scoreboards; its [preflight](ctf-leaderboard-graphs-preflight-3004.md) records rendering, publication, scoring, and history boundaries |
| Challenge list boundaries | [Participant list preflight](ctf-challenge-list-preflight-2998.md) records filtering, ordering, solve-state views, and existing security boundaries before implementation |
| Challenge list | [List views design](ctf-challenge-list-views-2998.md) adds browser-side search, sort, and grouping to the participant list |
| Correct submissions | [Participant flag preflight](ctf-correct-submissions-preflight-3002.md) defines self-history disclosure, receipt redaction, and API boundaries for #3002; [correct flags design](ctf-correct-flags-3002.md) adds the flags to the **Account** page |
| Submission history | [Attempt history preflight](ctf-submission-history-preflight-539.md) defines organizer search and participant access for #537; [history design](ctf-submission-history-537.md) adds the organizer log, challenge attempts, and the event setting |
| Challenge layouts | [Layout preflight](ctf-challenge-layout-preflight-3012.md) separates cards, list, and table from grouping, with shared data and navigation boundaries; [layout design](ctf-challenge-list-layout-3012.md) adds the card, list, and table layouts |
| Challenge navigation | [Navigation preflight](ctf-challenge-navigation-preflight-2999.md) records event scope, response boundaries, and challenge-specific browser state; [navigation design](ctf-challenge-navigation-2999.md) adds previous and next buttons in the list order |
| Visual identity | [BigRAE brand guidelines](brand/guidelines.md) define the mark, palette, typography, icons, and voice of the selected Clarity direction; the [identity preflight](ux-002-oss-visual-identity-preflight.md) bounds #714 to design assets and guidelines |
| UX research | [Research personas](ux-003-oss-shifter-research-personas.md) and [information architecture](ux-003-information-architecture-sitemap.md) retain their dated research context |

The [ADR registry](../adr/README.md) records governing decisions and supersession.
The [current architecture](../technical/architecture.md) describes the implemented system.
The [subsystem references](../technical/shifter_platform/index.md) describe current contracts.

## Preflights and evidence

Preflights record constraints for an issue at its review baseline.
An accepted ADR can retain those constraints after implementation.
The filename alone does not determine whether a decision still applies.
Follow the document's status, amendments, and governing ADR before using it.

Issue #3045 removed the `operation_policy.py` modules; where a note names one, update the [authorization surface inventory](../../shifter/shifter_platform/tests/contracts/identity_authorization_surfaces.json) instead.

Dates, research results, approval quotations, and original verification outputs remain source-bound evidence.
They do not become current operating instructions through a prose change.
Executable examples retain their exact contracts.
