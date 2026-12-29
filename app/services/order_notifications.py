import logging
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import BusinessSetting, Notification, Order, WhatsAppContact, WhatsAppMessage
from app.services.email import EmailService
from app.services.whatsapp import WhatsAppService

logger = logging.getLogger("malkh.notifications")
settings = get_settings()


def _get_setting(db: Session, key: str, default: str = "") -> str:
    row = db.query(BusinessSetting).filter(BusinessSetting.key == key).first()
    return row.value.strip() if row and row.value else default


def _send_and_log_whatsapp(
    db: Session,
    phone: str,
    name: str,
    body: str,
    template_name: str = "",
    customer_id: int | None = None,
):
    clean_phone = (phone or "").strip()
    if not clean_phone:
        return
    contact = db.query(WhatsAppContact).filter(WhatsAppContact.phone == clean_phone).first()
    if not contact:
        contact = WhatsAppContact(
            phone=clean_phone,
            name=name or clean_phone,
            customer_id=customer_id,
            opt_in=True,
        )
        db.add(contact)
        db.flush()
    if not contact.opt_in:
        logger.info(f"WhatsApp skipped (opted out): {clean_phone}")
        return

    res = WhatsAppService.send_message(clean_phone, body, template_name=template_name)
    db.add(WhatsAppMessage(
        contact_id=contact.id,
        direction="outbound",
        template_name=template_name,
        body=body,
        provider_message_id=res.get("provider_message_id", ""),
        status=res.get("status", "sandbox_queued"),
        error_message=res.get("error_message", ""),
    ))
    contact.last_message_at = datetime.now(timezone.utc)


def notify_new_order(order_id: int):
    """Background task: send order confirmation to customer & alert to admin via Email + WhatsApp."""
    db = SessionLocal()
    try:
        order = db.query(Order).filter(Order.id == order_id).first()
        if not order:
            return

        items_lines = "\n".join(
            f"- {i.product_name} ({i.variant_label}) × {i.quantity} = ₹{float(i.line_total):.2f}"
            for i in order.items
        )
        total_str = f"₹{float(order.grand_total):.2f}"

        # 1. Customer Email
        if order.customer_email:
            cust_subject = f"MALKH Order Confirmation — {order.order_number}"
            cust_text = (
                f"Hello {order.customer_name},\n\n"
                f"Thank you for ordering from MALKH!\n"
                f"Order Number: {order.order_number}\n"
                f"Payment Method: {order.payment_method.upper()} ({order.payment_status})\n\n"
                f"Items:\n{items_lines}\n\n"
                f"Grand Total: {total_str}\n"
                f"Shipping To: {order.shipping_address}, {order.city}, {order.state} - {order.pin_code}\n\n"
                f"Track your order: https://malkh.me/track\n\n"
                f"Warm regards,\nMALKH Team, Bengaluru"
            )
            cust_html = (
                f"<div style='font-family:sans-serif;color:#3b2414;max-width:560px'>"
                f"<h2 style='color:#23402f'>MALKH — Order Confirmation</h2>"
                f"<p>Hello {order.customer_name}, thank you for your order!</p>"
                f"<p><strong>Order Number:</strong> {order.order_number}<br/>"
                f"<strong>Status:</strong> {order.status} ({order.payment_status})</p>"
                f"<pre style='background:#f5eee1;padding:12px;border-radius:6px'>{items_lines}</pre>"
                f"<p><strong>Grand Total:</strong> {total_str}</p>"
                f"<p><strong>Delivery Address:</strong> {order.shipping_address}, {order.city}, {order.state} - {order.pin_code}</p>"
                f"<p style='font-size:12px;color:#666'>Track at https://malkh.me/track</p></div>"
            )
            EmailService.send_email(order.customer_email, cust_subject, cust_text, cust_html)

        # 2. Admin Email Alert
        admin_email = (
            settings.ADMIN_NOTIFY_EMAIL
            or _get_setting(db, "support_email", "")
            or settings.ADMIN_EMAIL
        )
        if admin_email:
            adm_subject = f"[NEW ORDER] {order.order_number} — {total_str} ({order.customer_name})"
            adm_text = (
                f"New order placed on MALKH!\n\n"
                f"Order: {order.order_number}\n"
                f"Customer: {order.customer_name}\n"
                f"Phone: {order.customer_phone}\n"
                f"Email: {order.customer_email or '-'}\n"
                f"Payment: {order.payment_method.upper()} ({order.payment_status})\n"
                f"Total: {total_str}\n\n"
                f"Items:\n{items_lines}\n\n"
                f"Address: {order.shipping_address}, {order.city}, {order.state} - {order.pin_code}\n"
            )
            EmailService.send_email(admin_email, adm_subject, adm_text)

        # 3. Customer WhatsApp
        if order.customer_phone:
            cust_wa_body = (
                f"Thank you for your MALKH order {order.order_number}! "
                f"Total: {total_str} ({order.payment_method.upper()}). "
                f"We will notify you once it is confirmed and packed."
            )
            _send_and_log_whatsapp(
                db,
                phone=order.customer_phone,
                name=order.customer_name,
                body=cust_wa_body,
                template_name="new_order",
                customer_id=order.customer_id,
            )

        # 4. Admin WhatsApp Alert
        admin_wa = (
            settings.ADMIN_WHATSAPP_NUMBER
            or _get_setting(db, "whatsapp_business_number", "")
        )
        if admin_wa:
            adm_wa_body = (
                f"New MALKH Order: {order.order_number}\n"
                f"Customer: {order.customer_name} ({order.customer_phone})\n"
                f"Total: {total_str} | {order.payment_method.upper()}"
            )
            _send_and_log_whatsapp(
                db,
                phone=admin_wa,
                name="MALKH Admin",
                body=adm_wa_body,
                template_name="",
            )

        db.commit()
    except Exception as exc:
        logger.error(f"Order notification error for order_id={order_id}: {exc}")
        db.rollback()
    finally:
        db.close()


def notify_payment_verified(order_id: int, invoice_number: str = ""):
    """Background task: notify customer & admin when a server-side payment webhook verifies payment."""
    db = SessionLocal()
    try:
        order = db.query(Order).filter(Order.id == order_id).first()
        if not order:
            return
        total_str = f"₹{float(order.grand_total):.2f}"
        inv_line = f" Invoice: {invoice_number}." if invoice_number else ""

        if order.customer_email:
            EmailService.send_email(
                order.customer_email,
                f"Payment Received — {order.order_number}",
                f"Hello {order.customer_name},\n\nWe have received your payment of {total_str} for order {order.order_number}.{inv_line}\n\nThank you for shopping with MALKH!",
            )
        if order.customer_phone:
            _send_and_log_whatsapp(
                db,
                phone=order.customer_phone,
                name=order.customer_name,
                body=f"Payment received for MALKH order {order.order_number} ({total_str}).{inv_line} Thank you!",
                template_name="payment_received",
                customer_id=order.customer_id,
            )
        db.add(Notification(
            title=f"Payment Verified: {order.order_number}",
            message=f"{total_str} received from {order.customer_name}.{inv_line}",
            event_type="payment_verified",
        ))
        db.commit()
    except Exception as exc:
        logger.error(f"Payment notification error for order_id={order_id}: {exc}")
        db.rollback()
    finally:
        db.close()
