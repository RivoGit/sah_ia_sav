"""Envoi d'e-mails. Sans serveur SMTP configuré, le message est écrit dans le journal."""

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

log = logging.getLogger("app.mail")


def _send_sync(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    msg = EmailMessage()
    msg["From"] = settings.smtp_from or settings.smtp_user
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)


async def send(to: str, subject: str, body: str) -> bool:
    """Vrai si l'e-mail est parti ; faux s'il n'y a pas de serveur SMTP (ou en cas d'échec)."""
    if not get_settings().smtp_host:
        log.warning("E-mail non envoyé (pas de serveur SMTP) à %s : %s\n%s", to, subject, body)
        return False
    try:
        await asyncio.to_thread(_send_sync, to, subject, body)
        return True
    except (OSError, smtplib.SMTPException):
        log.exception("Échec d'envoi d'e-mail à %s", to)
        return False
