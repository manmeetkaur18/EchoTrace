"""
Transactional email delivery for EchoTrace password resets.

Supports Resend (via HTTPS API) and standard SMTP via environment variables.
Never logs raw reset tokens or email credentials, and disables any local
development preview mechanism whenever ECHOTRACE_ENV == "production".
"""

import html
import logging
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_PATH = BACKEND_DIR / ".env"

if ENV_PATH.is_file():
    load_dotenv(dotenv_path=ENV_PATH)


def is_production_env() -> bool:
    return os.getenv("ECHOTRACE_ENV", "development").strip().lower() == "production"


def get_frontend_base_url() -> str:
    raw = os.getenv("FRONTEND_BASE_URL", "http://localhost:5173").strip()
    return (raw or "http://localhost:5173").rstrip("/")


def build_reset_link(raw_token: str) -> str:
    base = get_frontend_base_url()
    return f"{base}/reset-password?token={quote(raw_token, safe='')}"


def build_password_reset_email(
    recipient_name: str,
    reset_url: str,
    expires_minutes: int = 20,
) -> Dict[str, str]:
    safe_name = html.escape((recipient_name or "there").strip())
    safe_url = html.escape(reset_url, quote=True)

    subject = "Reset your EchoTrace password"
    text_body = (
        f"Hi {recipient_name or 'there'},\n\n"
        f"We received a request to reset your EchoTrace password.\n"
        f"Use the link below within {expires_minutes} minutes to choose a new password:\n\n"
        f"{reset_url}\n\n"
        f"This link can only be used once. If you did not request a password reset, "
        f"you can safely ignore this email—your account remains secure.\n\n"
        f"— EchoTrace Security"
    )
    html_body = f"""<!DOCTYPE html>
<html lang="en">
<body style="margin:0;padding:24px;background:#09090b;color:#f4f4f5;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <div style="max-width:520px;margin:0 auto;background:#18181b;border:1px solid #27272a;border-radius:12px;padding:28px;">
    <h2 style="margin:0 0 12px;font-size:20px;color:#ffffff;">Reset your EchoTrace password</h2>
    <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#d4d4d8;">
      Hi {safe_name}, we received a request to reset the password for your EchoTrace account.
    </p>
    <p style="margin:0 0 22px;">
      <a href="{safe_url}" style="display:inline-block;padding:11px 20px;background:#6366f1;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:14px;">
        Reset Password
      </a>
    </p>
    <p style="margin:0 0 10px;font-size:12px;line-height:1.5;color:#a1a1aa;">
      This link expires in {expires_minutes} minutes and works only once. If you did not request a password reset, you can safely ignore this message.
    </p>
    <p style="margin:0;font-size:11px;color:#71717a;word-break:break-all;">
      If the button does not work, copy and paste this URL:<br/>{safe_url}
    </p>
  </div>
</body>
</html>"""
    return {"subject": subject, "text": text_body, "html": html_body}


def _send_via_resend(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    api_key: str,
    sender: str,
) -> None:
    response = httpx.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "from": sender,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        },
        timeout=15.0,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"Resend email delivery failed with status {response.status_code}.")


def _send_via_smtp(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    sender: str,
) -> None:
    host = os.getenv("SMTP_HOST", "").strip()
    port_raw = os.getenv("SMTP_PORT", "587").strip()
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() in ("1", "true", "yes")

    try:
        port = int(port_raw)
    except ValueError as err:
        raise RuntimeError("Invalid SMTP_PORT configuration.") from err

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if port == 465 and not use_tls:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            if username:
                server.login(username, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            if use_tls:
                server.starttls()
                server.ehlo()
            if username:
                server.login(username, password)
            server.send_message(msg)


def send_password_reset_email(
    to_email: str,
    recipient_name: str,
    raw_token: str,
    expires_minutes: int = 20,
) -> Dict[str, Any]:
    """
    Deliver a password-reset email using Resend or SMTP.
    Never logs raw_token or credentials.
    Returns delivery metadata; only returns `dev_reset_url` if explicitly enabled
    in a non-production environment via ALLOW_DEV_RESET_PREVIEW=true.
    """
    reset_url = build_reset_link(raw_token)
    content = build_password_reset_email(
        recipient_name=recipient_name,
        reset_url=reset_url,
        expires_minutes=expires_minutes,
    )
    sender = os.getenv("EMAIL_FROM", "EchoTrace <no-reply@echotrace.example.com>").strip()
    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    smtp_host = os.getenv("SMTP_HOST", "").strip()

    if resend_key:
        _send_via_resend(
            to_email=to_email,
            subject=content["subject"],
            html_body=content["html"],
            text_body=content["text"],
            api_key=resend_key,
            sender=sender,
        )
        logger.info("Password reset email dispatched via Resend.")
        return {"sent": True, "provider": "resend", "dev_reset_url": None}

    if smtp_host:
        _send_via_smtp(
            to_email=to_email,
            subject=content["subject"],
            html_body=content["html"],
            text_body=content["text"],
            sender=sender,
        )
        logger.info("Password reset email dispatched via SMTP.")
        return {"sent": True, "provider": "smtp", "dev_reset_url": None}

    if is_production_env():
        raise RuntimeError("No transactional email provider configured in production.")

    allow_dev_preview = (
        os.getenv("ALLOW_DEV_RESET_PREVIEW", "false").strip().lower() in ("1", "true", "yes")
    )
    if allow_dev_preview:
        logger.info("Password reset generated in development preview mode (no email provider configured).")
        return {"sent": False, "provider": "dev_preview", "dev_reset_url": reset_url}

    logger.warning(
        "Password reset requested without RESEND_API_KEY or SMTP_HOST configured; email not dispatched."
    )
    return {"sent": False, "provider": "unconfigured", "dev_reset_url": None}
