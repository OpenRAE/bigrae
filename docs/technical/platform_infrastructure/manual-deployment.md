# Manual Deployment

Each deployment runs from operator commands, not from CI/CD. This page lists
the stacks that an operator applies before the first deploy.

## AWS foundation

`platform/terraform/global/iam` is the AWS foundation root. It creates the
`shifter-<environment>-deploy` role, its permissions boundary, and its scoped
deploy policies. Only the exact operator principals in
`operator_principal_arns` can assume the role. An IAM user must sign in with
MFA. The role has no GitHub trust (ADR-073).

`deploy.py aws-foundation` applies the root with administrator credentials. It
first creates the private, versioned, encrypted state and deployment config
buckets and turns on EBS encryption by default:

```bash
./scripts/bootstrap/deploy.py aws-foundation \
  --environment <environment> --region <region> \
  --state-bucket <state-bucket> --config-bucket <config-bucket> \
  --operator-principal-arn <operator-arn> --profile <admin-profile>
```

The foundation state key is `<environment>/foundation/terraform.tfstate`.

## Deployment order

1. **Foundation** - `deploy.py aws-foundation`, once for each deployment.
2. **Bundle** - `deploy.py aws-config` publishes the deployment input bundle.
3. **Deploy** - `deploy.py aws-deploy` applies the core, range, portal, and EKS
   roots and rolls out the chart.

[Deploy BigRAE on AWS](../../dev/aws-deployment.md) gives each step.

## GCP

GCP manual setup is separate from the AWS stacks above. A GCP deployment can
run without GitHub (ADR-070). Use
[Install on Google Cloud](../../getting-started/install-gcp.md) for the
procedure, and the [GCP deployment handbook](../handbook/gcp-github-less-deployment.md)
for each command and the manual foundation. The
[GCP infrastructure page](gcp-infrastructure.md#deployment-path) lists what the
deploy command enforces.
