"""
Transactional email delivery for EchoTrace password resets.

Supports Resend (via HTTPS API: https://api.resend.com/emails) and standard SMTP
via environment variables. Never logs raw reset tokens, reset URLs containing tokens,
API keys, or passwords.
"""

import html
import logging
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict
from urllib.parse import quote, urlparse

import httpx
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_PATH = BACKEND_DIR / ".env"

if ENV_PATH.is_file():
    load_dotenv(dotenv_path=ENV_PATH)

_PLACEHOLDER_DOMAINS = ("echotrace.example.com", "example.com")
_RESEND_DEFAULT_DEV_SENDER = "EchoTrace <onboarding@resend.dev>"


def is_production_env() -> bool:
    env_val = (
        os.getenv("ECHOTRACE_ENV")
        or os.getenv("ENVIRONMENT")
        or "development"
    )
    return env_val.strip().lower() == "production"


def get_frontend_base_url() -> str:
    raw = os.getenv("FRONTEND_BASE_URL", "").strip()
    if is_production_env():
        if not raw:
            raise RuntimeError(
                "FRONTEND_BASE_URL must be configured to your https:// production frontend URL when ECHOTRACE_ENV=production."
            )
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
        ):
            raise RuntimeError(
                "FRONTEND_BASE_URL must use https:// and must not point to localhost in production."
            )
        return raw.rstrip("/")

    return (raw or "http://localhost:5174").rstrip("/")


def build_reset_link(raw_token: str) -> str:
    base = get_frontend_base_url()
    return f"{base}/reset-password?token={quote(raw_token, safe='')}"


def _extract_email_domain(address: str) -> str:
    cleaned = (address or "").strip()
    if "<" in cleaned and ">" in cleaned:
        cleaned = cleaned.split("<", 1)[1].split(">", 1)[0].strip()
    if "@" not in cleaned:
        return ""
    return cleaned.rsplit("@", 1)[1].strip().lower()


def _resolve_sender(provider: str) -> str:
    configured = os.getenv("EMAIL_FROM", "").strip()
    if configured:
        domain = _extract_email_domain(configured)
        if any(domain == ph or domain.endswith(f".{ph}") for ph in _PLACEHOLDER_DOMAINS):
            raise RuntimeError(
                f"EMAIL_FROM uses an unverified placeholder domain ({domain}). "
                "Configure a Resend-verified sender domain in EMAIL_FROM "
                "(or use 'EchoTrace <onboarding@resend.dev>' in development)."
            )
        return configured

    if provider == "resend":
        if is_production_env():
            raise RuntimeError(
                "EMAIL_FROM is not configured. Set EMAIL_FROM to a verified sender domain in backend/.env."
            )
        logger.warning(
            "EMAIL_FROM is not configured; falling back to Resend development sender '%s' "
            "(Resend restricts onboarding@resend.dev deliveries to your Resend account email until a custom domain is verified).",
            _RESEND_DEFAULT_DEV_SENDER,
        )
        return _RESEND_DEFAULT_DEV_SENDER

    raise RuntimeError("EMAIL_FROM is not configured for SMTP delivery.")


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
) -> Dict[str, Any]:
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
        err_msg = ""
        err_name = ""
        try:
            err_json = response.json()
            if isinstance(err_json, dict):
                err_name = str(err_json.get("name") or "")
                err_msg = str(err_json.get("message") or "")
        except Exception:
            err_msg = (response.text or "")[:200]
        logger.error(
            "Resend API returned HTTP %s (name=%s): %s",
            response.status_code,
            err_name or "unknown",
            err_msg or "No error detail returned by Resend.",
        )
        raise RuntimeError(
            f"Resend email delivery failed with HTTP {response.status_code}: "
            f"{err_msg or err_name or 'Request rejected by Resend.'}"
        )

    message_id = None
    try:
        resp_json = response.json()
        if isinstance(resp_json, dict):
            message_id = resp_json.get("id")
    except Exception:
        pass
    return {"status_code": response.status_code, "message_id": message_id}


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
    Never logs raw_token, reset URL, passwords, or API credentials.
    """
    resend_key = os.getenv("RESEND_API_KEY", "").strip()
    smtp_host = os.getenv("SMTP_HOST", "").strip()
    sender_env = os.getenv("EMAIL_FROM", "").strip()
    raw_frontend = os.getenv("FRONTEND_BASE_URL", "").strip() or "http://localhost:5174"
    recipient_domain = _extract_email_domain(to_email) or "unknown"

    provider = "resend" if resend_key else ("smtp" if smtp_host else "none")
    logger.info(
        "Preparing password reset email delivery (provider=%s, resend_api_key_configured=%s, "
        "email_from_configured=%s, recipient_domain=%s, frontend_base_url=%s).",
        provider,
        "yes" if bool(resend_key) else "no",
        "yes" if bool(sender_env) else "no",
        recipient_domain,
        raw_frontend.rstrip("/"),
    )

    if not resend_key and not smtp_host and is_production_env():
        logger.error("No transactional email provider configured (RESEND_API_KEY/SMTP_HOST missing in production).")
        raise RuntimeError("No transactional email provider configured in production.")

    reset_url = build_reset_link(raw_token)
    content = build_password_reset_email(
        recipient_name=recipient_name,
        reset_url=reset_url,
        expires_minutes=expires_minutes,
    )

    if resend_key:
        sender = _resolve_sender("resend")
        resend_result = _send_via_resend(
            to_email=to_email,
            subject=content["subject"],
            html_body=content["html"],
            text_body=content["text"],
            api_key=resend_key,
            sender=sender,
        )
        logger.info(
            "Password reset email delivery succeeded via Resend (status=%s, sender=%s, recipient_domain=%s).",
            resend_result.get("status_code"),
            sender,
            recipient_domain,
        )
        return {
            "sent": True,
            "provider": "resend",
            "dev_reset_url": None,
            "status_code": resend_result.get("status_code"),
            "message_id": resend_result.get("message_id"),
        }

    if smtp_host:
        sender = _resolve_sender("smtp")
        _send_via_smtp(
            to_email=to_email,
            subject=content["subject"],
            html_body=content["html"],
            text_body=content["text"],
            sender=sender,
        )
        logger.info(
            "Password reset email delivery succeeded via SMTP (sender=%s, recipient_domain=%s).",
            sender,
            recipient_domain,
        )
        return {"sent": True, "provider": "smtp", "dev_reset_url": None}

    if is_production_env():
        logger.error("No transactional email provider configured (RESEND_API_KEY/SMTP_HOST missing in production).")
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
