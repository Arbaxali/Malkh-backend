import hashlib
import hmac
import secrets
import httpx
from app.config import get_settings

settings = get_settings()


class WhatsAppService:
    """Official WhatsApp Business Platform (Cloud API) adapter.
    Does NOT use unofficial WhatsApp Web automation or scraping.
    Runs in clearly labelled sandbox mode until Meta Cloud API env vars are provided.
    """

    @staticmethod
    def is_sandbox() -> bool:
        return settings.whatsapp_sandbox_mode

    @staticmethod
    def send_message(phone: str, body: str, template_name: str = "") -> dict:
        digits = "".join(c for c in phone if c.isdigit())
        if len(digits) == 10:
            digits = "91" + digits
        if settings.whatsapp_sandbox_mode:
            return {
                "mode": "sandbox",
                "provider_message_id": f"wamid.sbx.{secrets.token_hex(8)}",
                "status": "sandbox_queued",
                "to": digits,
                "note": "Sandbox mode active. Configure WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN for live Meta Cloud API delivery.",
            }
        url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        headers = {"Authorization": f"Bearer {settings.WHATSAPP_ACCESS_TOKEN}"}
        if template_name:
            payload = {
                "messaging_product": "whatsapp",
                "to": digits,
                "type": "template",
                "template": {"name": template_name, "language": {"code": "en"}},
            }
        else:
            payload = {
                "messaging_product": "whatsapp",
                "to": digits,
                "type": "text",
                "text": {"body": body},
            }
        with httpx.Client(timeout=15) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                return {"mode": "live", "status": "failed", "error_message": resp.text}
            data = resp.json()
            msg_id = (data.get("messages") or [{}])[0].get("id", "")
            return {"mode": "live", "provider_message_id": msg_id, "status": "sent"}

    @staticmethod
    def verify_meta_signature(raw_body: bytes, signature_header: str) -> bool:
        if not settings.WHATSAPP_APP_SECRET or not signature_header:
            return False
        expected = "sha256=" + hmac.new(
            settings.WHATSAPP_APP_SECRET.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature_header)
