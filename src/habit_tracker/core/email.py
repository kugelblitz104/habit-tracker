"""Outbound email through Resend's HTTPS API.

HTTPS because Railway blocks outbound SMTP below its Pro plan. When
``resend_api_key`` is unset (the local-dev default) messages are logged instead
of sent, so the calling flow is testable offline.
"""

import logging

import httpx

from habit_tracker.core.config import settings

logger = logging.getLogger(__name__)


async def send_email(to: str, subject: str, body: str) -> None:
    """Send a plain-text email, or log it when Resend isn't configured."""
    if not settings.resend_api_key:
        logger.warning(
            "RESEND_API_KEY not set; email to %s NOT sent.\nSubject: %s\n%s",
            to,
            subject,
            body,
        )
        return

    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            json={
                "from": settings.email_from,
                "to": [to],
                "subject": subject,
                "text": body,
            },
        )
    if response.is_error:
        logger.error("Resend rejected the email: %s", response.text)
    response.raise_for_status()
    logger.info("Sent email to %s (subject: %s)", to, subject)


async def send_password_reset_email(to: str, reset_link: str) -> None:
    subject = "Reset your Habit Tracker password"
    body = (
        "We received a request to reset your Habit Tracker password.\n\n"
        f"Reset it using the link below (it expires in "
        f"{settings.reset_token_expiry_minutes} minutes):\n\n"
        f"{reset_link}\n\n"
        "If you didn't request this, you can safely ignore this email — your "
        "password won't change."
    )
    await send_email(to, subject, body)
