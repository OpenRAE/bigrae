"""Email eligibility shared by Identity Platform login and invitations."""

from django.conf import settings

from shared.email_addresses import normalized_email_address, normalized_email_domain


def identity_platform_email_domain() -> str:
    """Return the configured corporate email domain, lowercased."""
    return getattr(settings, "IDENTITY_ALLOWED_EMAIL_DOMAIN", "paloaltonetworks.com").strip().lower()


def is_allowed_identity_email(email: str) -> bool:
    """Return whether the configured Identity Platform sign-in policy accepts the address."""
    try:
        normalized = normalized_email_address(email)
        allowed = {
            normalized_email_address(address)
            for address in getattr(settings, "IDENTITY_ALLOWED_EMAILS", [])
            if address.strip()
        }
        if normalized in allowed:
            return True
        domain = normalized_email_domain(identity_platform_email_domain())
    except ValueError:
        return False
    return normalized.rpartition("@")[2] == domain
