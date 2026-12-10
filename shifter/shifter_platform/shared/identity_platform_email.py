"""Email eligibility shared by Identity Platform login and invitations."""

from django.conf import settings


def identity_platform_email_domain() -> str:
    """Return the configured corporate email domain, lowercased."""
    return getattr(settings, "IDENTITY_ALLOWED_EMAIL_DOMAIN", "paloaltonetworks.com").strip().lower()


def is_allowed_identity_email(email: str) -> bool:
    """Return whether the configured Identity Platform sign-in policy accepts the address."""
    normalized = email.strip().casefold()
    allowed = {
        address.strip().casefold() for address in getattr(settings, "IDENTITY_ALLOWED_EMAILS", []) if address.strip()
    }
    return normalized in allowed or bool(
        normalized and normalized.endswith(f"@{identity_platform_email_domain().casefold()}")
    )
