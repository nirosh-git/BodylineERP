"""E-Mail-Versand über SMTP (Standardbibliothek). Ohne SMTP_HOST: kein Versand."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from app import config

log = logging.getLogger(__name__)


class MailFehler(RuntimeError):
    pass


def eingerichtet() -> bool:
    return bool(config.SMTP_HOST)


def absender() -> str:
    return config.SMTP_FROM or config.FIRMA_EMAIL


def senden(an: str, betreff: str, text: str, html: str | None = None) -> None:
    """Sendet eine E-Mail. Wirft MailFehler, wenn es nicht klappt."""
    if not eingerichtet():
        raise MailFehler("E-Mail-Versand ist nicht eingerichtet (SMTP_HOST fehlt).")
    msg = EmailMessage()
    msg["From"] = formataddr((config.FIRMA_NAME, absender()))
    msg["To"] = an
    msg["Subject"] = betreff
    msg["Message-ID"] = make_msgid(domain=absender().split("@")[-1] or None)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        if config.SMTP_SICHERHEIT == "ssl":
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20,
                                      context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20)
        with server:
            if config.SMTP_SICHERHEIT == "starttls":
                server.starttls(context=ssl.create_default_context())
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        log.warning("E-Mail an %s fehlgeschlagen: %s", an, e.__class__.__name__)
        raise MailFehler("Die E-Mail konnte nicht gesendet werden. Bitte später nochmals versuchen.") from e
