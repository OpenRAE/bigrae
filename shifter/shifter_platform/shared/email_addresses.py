"""Canonical email domains without changing the destination through case folding."""

import idna


def normalized_email_domain(domain: str) -> str:
    """Encode an IDNA2008 domain, retaining supported address literals."""
    if domain.startswith("[") and domain.endswith("]"):
        return domain.lower()
    return idna.encode(domain, uts46=True, transitional=False).decode("ascii").lower()


def normalized_email_address(value: str) -> str:
    """Retain the incumbent local-part comparison and canonicalize only the domain."""
    local, separator, domain = value.strip().rpartition("@")
    if not separator or not local or not domain:
        raise ValueError("Invalid email address")
    return f"{local.lower()}@{normalized_email_domain(domain)}"


def email_address_forms(value: str) -> tuple[str, str]:
    """Return canonical and Unicode forms for lookups of historical rows."""
    canonical = normalized_email_address(value)
    local, _, domain = canonical.rpartition("@")
    unicode_domain = domain if domain.startswith("[") else idna.decode(domain)
    return canonical, f"{local}@{unicode_domain}"
