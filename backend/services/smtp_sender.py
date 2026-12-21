"""Dependency-free SMTP sender shared by the backend mailer and the frontend management API."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formataddr

logger = logging.getLogger(__name__)


def smtp_configured() -> bool:
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_USER"))


def make_msg_id() -> str:
    import uuid
    return f"<{uuid.uuid4().hex}@vbio>"


def frontend_base_url() -> str:
    return str(os.environ.get("FRONTEND_URL") or "").rstrip("/")


def send_plain_smtp(to_email: str, subject: str, body: str) -> bool:
    """Send one plain-text email."""
    return send_smtp(to_email, subject, body)


def send_smtp(to_email: str, subject: str, body: str, html: str | None = None) -> bool:
    if not smtp_configured():
        logger.warning("SMTP not configured; dropping email to %s", to_email)
        return False
    try:
        msg = EmailMessage(policy=SMTP.clone(cte_type="7bit"))
        msg.set_content(body, charset="utf-8")
        if html:
            msg.add_alternative(html, subtype="html", charset="utf-8")
        msg["Subject"] = subject
        msg["From"] = formataddr(
            (str(os.environ.get("SMTP_SENDER_NAME") or "V-Bio"),
             str(os.environ["SMTP_USER"])))
        msg["To"] = to_email.strip()
        try:
            smtp_port = int(os.environ.get("SMTP_PORT") or 465)
        except ValueError:
            logger.warning("Invalid SMTP_PORT %r; falling back to 465.", os.environ.get("SMTP_PORT"))
            smtp_port = 465
        msg["Message-ID"] = make_msg_id()
        with smtplib.SMTP_SSL(
            str(os.environ["SMTP_HOST"]),
            smtp_port,
            timeout=30,
        ) as server:
            server.login(str(os.environ["SMTP_USER"]),
                         str(os.environ.get("SMTP_PASS") or ""))
            server.sendmail(str(os.environ["SMTP_USER"]), [to_email.strip()],
                            msg.as_bytes())
        logger.info("email sent, message ID %s", msg["Message-ID"])
        return True
    except Exception:
        logger.exception("email delivery failed")
        return False
