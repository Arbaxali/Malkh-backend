import hashlib
import hmac
import secrets
from decimal import Decimal
from app.config import get_settings

settings = get_settings()


class PaymentService:
    """Payment abstraction layer supporting Razorpay (live) and Sandbox mode.
    NEVER marks an order paid from a frontend message — only verified server-side webhook/signature.
    """

    @staticmethod
    def create_gateway_order(order_number: str, amount_inr: Decimal, method: str = "razorpay") -> dict:
        amount_paise = int(amount_inr * 100)
        if settings.payment_sandbox_mode:
            return {
                "provider": "razorpay_sandbox",
                "mode": "sandbox",
                "provider_order_id": f"order_sbx_{secrets.token_hex(8)}",
                "amount": amount_paise,
                "currency": "INR",
                "key_id": "rzp_test_sandbox_placeholder",
                "note": "Sandbox mode: RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET not configured. Use /api/v1/payments/webhook/sandbox-verify for testing.",
            }
        # Live Razorpay order creation via REST API
        import httpx
        with httpx.Client(timeout=15) as client:
            resp = client.post(
                "https://api.razorpay.com/v1/orders",
                auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
                json={"amount": amount_paise, "currency": "INR", "receipt": order_number},
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "provider": "razorpay",
                "mode": "live",
                "provider_order_id": data["id"],
                "amount": data["amount"],
                "currency": data["currency"],
                "key_id": settings.RAZORPAY_KEY_ID,
            }

    @staticmethod
    def verify_webhook_signature(raw_body: bytes, signature_header: str) -> bool:
        if settings.payment_sandbox_mode or not settings.RAZORPAY_WEBHOOK_SECRET:
            return False
        expected = hmac.new(
            settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature_header or "")
