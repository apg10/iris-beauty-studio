"""Email delivery for Customer magic-link deep links.

Builds a fixed-scheme deep-link URL and sends it via Django's configured
email backend.  Raw codes are never logged or persisted outside memory.
"""

from __future__ import annotations

from urllib.parse import urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.core.mail import send_mail

# ---------------------------------------------------------------------------
# Deep-link builder
# ---------------------------------------------------------------------------

_EXPECTED_DEEPLINK_BASE = ("barberos-customer", "auth", "/magic-link")


class MagicLinkDeliveryError(Exception):
    """Internal delivery/configuration failure; never expose provider details."""

    def __init__(self, message: str, *, configuration_error: bool = False):
        super().__init__(message)
        self.configuration_error = configuration_error


def _deep_link_base() -> tuple[str, str, str]:
    """Return a validated fixed deep-link base without request-controlled parts."""
    configured = getattr(settings, "CUSTOMER_DEEPLINK_BASE", "")
    parsed = urlsplit(configured)
    expected_scheme, expected_netloc, expected_path = _EXPECTED_DEEPLINK_BASE
    if (
        parsed.scheme != expected_scheme
        or parsed.netloc != expected_netloc
        or parsed.path.rstrip("/") != expected_path
        or parsed.query
        or parsed.fragment
    ):
        raise MagicLinkDeliveryError(
            "Magic-link delivery is unavailable.", configuration_error=True
        )
    return parsed.scheme, parsed.netloc, parsed.path


def build_deep_link(tenant_slug: str, code: str) -> str:
    """Return a deep-link URL for the given tenant and *code*.

    The scheme, host, and path are fixed by environment configuration. Tenant and
    code are URL-encoded query values and cannot control the destination.
    """
    scheme, netloc, path = _deep_link_base()
    return urlunsplit(
        (scheme, netloc, path, urlencode({"tenant": tenant_slug, "code": code}), "")
    )


# ---------------------------------------------------------------------------
# Email delivery
# ---------------------------------------------------------------------------

_MAGIC_LINK_SUBJECT = "Your BarberOS verification code"


def ensure_magic_link_delivery_configured() -> None:
    """Fail uniformly before identity issuance when deep-link config is invalid."""
    _deep_link_base()


def deliver_magic_link(*, email: str, tenant_slug: str, code: str) -> None:
    """Send the magic-link deep link to *email*.

    The raw *code* is never logged or persisted beyond this function's scope.
    Uses Django's standard ``send_mail`` which respects EMAIL_* environment
    variables (console backend in development / locmem in tests).
    """
    deep_link = build_deep_link(tenant_slug, code)
    try:
        send_mail(
            subject=_MAGIC_LINK_SUBJECT,
            message=f"Use this link to sign in: {deep_link}",
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
        )
    except Exception as exc:
        raise MagicLinkDeliveryError("Magic-link delivery is unavailable.") from exc
