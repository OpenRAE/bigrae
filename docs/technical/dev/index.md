# Development

This section is for source changes. To install BigRAE, use
[Install on Google Cloud](../../getting-started/install-gcp.md).
The local contribution route does not require a cloud deployment.

## Set up development

- [Local development setup](local-setup.md): run the portal and targeted checks
- [Developer environment setup](setup.md): prepare and deploy a development
  environment from a published release
- [Configuration schema](installation-config.md)
- [Dedicated installation contract](onprem-installation-contract.md): experimental settings and release data only
- [Dedicated platform foundation](onprem-platform-foundation.md): experimental RKE2 foundation bootstrap inputs and checks
- [Dedicated Ceph storage](onprem-storage.md): experimental Rook/Ceph block and RGW object storage inputs and checks
- [Dedicated OpenBao and certificate services](onprem-openbao-services.md): experimental OpenBao Raft, JWT, PKI, and rotation contracts
- [Dedicated PostgreSQL services](onprem-database.md): experimental CloudNativePG cluster, duty separation, and admission policies
- [Dedicated RabbitMQ and Redis services](onprem-messaging.md): experimental quorum-queue and TLS Redis contracts
- [Dedicated Keycloak identity](onprem-keycloak.md): experimental identity settings, protocol checks, limits, and native evidence
- [Dedicated Ceph RGW storage adapters](onprem-rgw.md): shared Django-free RGW `ObjectStorage` adapter reference and limits
- [Dedicated Proxmox range-host bootstrap](onprem-range-hosts.md): experimental range-host contract, custody metadata, API confinement, and CLI reference
- [Test commands](../../dev/testing.md)
- [Architecture rules](adr-enforcement.md)

Use the Python and frontend versions declared by the package that you change.
Submit source changes to `dev`. Follow the repository's contribution instructions.

## Reference

- [Platform API development](api.md)
- [Cloud adapters](cloud-adapters.md)
- [Terraform](terraform.md)
- [CI/CD](ci-cd.md)
- [Secrets](secrets.md)
- [Privacy notice](privacy-notice.md)
- [Development principles](principles.md)

## Submit and qualify a change

- [Contribution and documentation workflow](https://github.com/OpenRAE/bigrae/blob/dev/CONTRIBUTING.md)
- [Development and release workflow](../../DEVELOPMENT_WORKFLOW.md)
- [QA protocols](../../qa/index.md): authorized live qualification and its limits
- [Support](../../reference/support.md): ordinary defects and private security reporting
