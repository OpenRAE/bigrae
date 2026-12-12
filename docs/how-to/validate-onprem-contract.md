# Validate a dedicated installation contract

Use this guide to check synthetic `onprem/dedicated` configuration locally.
This procedure installs no services and establishes no deployment support.
The reference pins and inventory are synthetic.
Do not use them to install hosts.

## Prerequisites

Use a source checkout and the repository's supported Python and `uv` tools.
Run the commands from the repository root.
Keep real installation inputs in private operator storage.

## Check the example

1. Validate the synthetic root file:

   ```shell
   uv run --project shifter/installation bigrae-config validate shifter/installation/examples/onprem.yaml
   ```

2. Check the published contract and runtime inventory:

   ```shell
   uv run --project shifter/installation bigrae-config contract check
   uv run --project shifter/installation bigrae-config runtime-inventory --check
   ```

3. Run the dedicated contract tests:

   ```shell
   uv run --project shifter/installation pytest shifter/installation/tests/test_onprem.py shifter/installation/tests/test_onprem_release.py
   ```

`bigrae-config init --backend onprem` copies the checked root example into a local `bigrae.yaml`.
It does not acquire or qualify the referenced release.
Doctor can check local syntax and declared tools without contacting a dedicated host.
The AWS and GCP deployment commands reject a dedicated configuration.

## Interpret results

Validation exits `0` for a valid contract and `1` for invalid input.
Failure messages identify safe field paths without printing rejected keys or values.
Correct an invalid input against the [contract reference](../technical/dev/onprem-installation-contract.md).
Do not treat successful parsing or rendered files as host, containment, recovery, or service evidence.
Follow the [accepted delivery plan](../architecture/on-prem-deployment-delivery-3083.md) for the remaining implementation and qualification boundaries.
