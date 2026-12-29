import logging
import smtplib
from email.message import EmailMessage
from app.config import get_settings

logger = logging.getLogger("malkh.email")
settings = get_settings()


class EmailService:
    """SMTP email sender supporting Zoho Mail, Gmail App Password, Brevo, etc.
    Runs in sandbox mode (logs instead of failing) until SMTP credentials are set in env.
    """

    @staticmethod
    def is_sandbox() -> bool:
        return settings.email_sandbox_mode

    @staticmethod
    def send_email(to_email: str, subject: str, text_body: str, html_body: str = "") -> dict:
        recipient = (to_email or "").strip()
        if not recipient:
            return {"status": "skipped", "reason": "empty_recipient"}

        if settings.email_sandbox_mode:
            logger.info(f"[EMAIL SANDBOX] To: {recipient} | Subject: {subject}")
            return {
                "mode": "sandbox",
                "status": "sandbox_logged",
                "to": recipient,
                "note": "Configure SMTP_HOST, SMTP_USERNAME, and SMTP_PASSWORD on Render for live email delivery.",
            }

        try:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME
            msg["To"] = recipient
            msg.set_content(text_body)
            if html_body:
                msg.add_alternative(html_body, subtype="html")

            if settings.SMTP_PORT == 465:
                with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
                    server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
                    if settings.SMTP_USE_TLS:
                        server.starttls()
                    server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                    server.send_message(msg)

            logger.info(f"[EMAIL SENT] To: {recipient} | Subject: {subject}")
            return {"mode": "live", "status": "sent", "to": recipient}
        except Exception as exc:
            logger.error(f"[EMAIL FAILED] To: {recipient} | Error: {exc}")
            return {"mode": "live", "status": "failed", "error_message": str(exc)}
