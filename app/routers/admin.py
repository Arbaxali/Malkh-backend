from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    AuditLog,
    BusinessSetting,
    ContactMessage,
    Customer,
    Inventory,
    Lead,
    NewsletterSubscriber,
    Notification,
    Order,
    OrderItem,
    ProductVariant,
    SupportTicket,
)
from app.security import log_audit, require_permission

router = APIRouter(tags=["Admin, Analytics, Settings & Public Forms"])


# ─── Public endpoints ────────────────────────────────────────

class NewsletterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)


@router.post("/public/newsletter", status_code=201)
def subscribe_newsletter(payload: NewsletterRequest, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if not db.query(NewsletterSubscriber).filter(NewsletterSubscriber.email == email).first():
        db.add(NewsletterSubscriber(email=email))
        db.commit()
    return {"ok": True, "message": "Thank you for subscribing to MALKH updates."}


class ContactRequest(BaseModel):
    name: str = Field(..., min_length=2)
    email: str = ""
    phone: str = ""
    subject: str = "General Enquiry"
    message: str = Field(..., min_length=5)


@router.post("/public/contact", status_code=201)
def submit_contact(payload: ContactRequest, db: Session = Depends(get_db)):
    msg = ContactMessage(**payload.model_dump())
    db.add(msg)
    db.add(Notification(title=f"Contact Enquiry: {payload.subject}", message=f"From {payload.name} ({payload.email or payload.phone})", event_type="contact"))
    db.commit()
    return {"ok": True, "message": "We received your message and will reply shortly."}


@router.get("/public/store-config")
def public_store_config(db: Session = Depends(get_db)):
    keys = [
        "brand_name", "is_gst_registered", "cod_enabled",
        "free_shipping_threshold", "flat_shipping_fee", "checkout_notice",
        "support_email", "support_phone", "whatsapp_business_number",
    ]
    rows = db.query(BusinessSetting).filter(BusinessSetting.key.in_(keys)).all()
    cfg = {r.key: r.value for r in rows}
    cfg["is_gst_registered"] = cfg.get("is_gst_registered", "false").lower() == "true"
    cfg["cod_enabled"] = cfg.get("cod_enabled", "true").lower() == "true"
    return cfg


# ─── Admin Dashboard Analytics ───────────────────────────────

@router.get("/admin/dashboard")
def admin_dashboard(db: Session = Depends(get_db), _user=Depends(require_permission("dashboard:read"))):
    total_orders = db.query(Order).count()
    total_revenue = float(db.query(func.coalesce(func.sum(Order.grand_total), 0)).filter(Order.status != "Cancelled").scalar() or 0)
    gross_sales = float(db.query(func.coalesce(func.sum(Order.subtotal), 0)).filter(Order.status != "Cancelled").scalar() or 0)
    discounts = float(db.query(func.coalesce(func.sum(Order.discount_amount), 0)).filter(Order.status != "Cancelled").scalar() or 0)
    aov = round(total_revenue / total_orders, 2) if total_orders > 0 else 0.0
    total_customers = db.query(Customer).count()
    total_leads = db.query(Lead).count()
    pipeline_val = float(db.query(func.coalesce(func.sum(Lead.estimated_order_value), 0)).filter(Lead.status != "Lost").scalar() or 0)
    converted_leads = db.query(Lead).filter(Lead.status == "Converted").count()

    inv_rows = db.query(Inventory, ProductVariant).join(ProductVariant, Inventory.variant_id == ProductVariant.id).all()
    inv_value = sum(float((i.unit_cost or 0) * i.qty_available) for i, _ in inv_rows)
    low_stock_count = sum(1 for i, v in inv_rows if i.qty_available <= v.reorder_threshold)

    by_channel = [
        {"name": ch or "website", "value": int(cnt)}
        for ch, cnt in db.query(Order.channel, func.count(Order.id)).group_by(Order.channel).all()
    ]
    by_lead_status = [
        {"stage": st, "count": int(cnt)}
        for st, cnt in db.query(Lead.status, func.count(Lead.id)).group_by(Lead.status).all()
    ]
    top_products = [
        {"name": name, "qty": int(qty or 0), "revenue": float(rev or 0)}
        for name, qty, rev in db.query(
            OrderItem.product_name,
            func.sum(OrderItem.quantity),
            func.sum(OrderItem.line_total),
        ).group_by(OrderItem.product_name).order_by(func.sum(OrderItem.line_total).desc()).limit(5).all()
    ]

    return {
        "kpis": {
            "total_revenue": total_revenue,
            "gross_sales": gross_sales,
            "discounts": discounts,
            "net_sales": max(0.0, gross_sales - discounts),
            "total_orders": total_orders,
            "average_order_value": aov,
            "total_customers": total_customers,
            "inventory_value": round(inv_value, 2),
            "low_stock_count": low_stock_count,
            "total_leads": total_leads,
            "converted_leads": converted_leads,
            "pipeline_value": pipeline_val,
            "conversion_rate": round((converted_leads / total_leads) * 100, 1) if total_leads > 0 else 0.0,
        },
        "charts": {
            "by_channel": by_channel,
            "lead_pipeline": by_lead_status,
            "top_products": top_products,
        },
        "unread_notifications": db.query(Notification).filter(Notification.is_read.is_(False)).count(),
    }


# ─── Business Settings ───────────────────────────────────────

@router.get("/admin/settings")
def list_settings(db: Session = Depends(get_db), _user=Depends(require_permission("settings:read"))):
    rows = db.query(BusinessSetting).order_by(BusinessSetting.category.asc(), BusinessSetting.key.asc()).all()
    return [
        {"key": r.key, "value": r.value, "category": r.category, "description": r.description}
        for r in rows
    ]


class SettingsUpdateRequest(BaseModel):
    settings: dict[str, str]


@router.patch("/admin/settings")
def update_settings(
    payload: SettingsUpdateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("settings:write")),
):
    for key, val in payload.settings.items():
        row = db.query(BusinessSetting).filter(BusinessSetting.key == key).first()
        if row:
            row.value = str(val)
        else:
            db.add(BusinessSetting(key=key, value=str(val), category="custom"))
    log_audit(db, user, "settings.updated", "business_settings", None, payload.settings)
    db.commit()
    return {"ok": True}


# ─── Support Tickets ─────────────────────────────────────────

@router.get("/admin/tickets")
def list_tickets(db: Session = Depends(get_db), _user=Depends(require_permission("support:read"))):
    rows = db.query(SupportTicket).order_by(SupportTicket.created_at.desc()).all()
    return [
        {
            "id": t.id,
            "ticket_number": t.ticket_number,
            "customer_name": t.customer_name,
            "customer_email": t.customer_email,
            "subject": t.subject,
            "priority": t.priority,
            "status": t.status,
            "created_at": t.created_at.isoformat(),
        }
        for t in rows
    ]


@router.get("/admin/audit-logs")
def list_audit_logs(db: Session = Depends(get_db), _user=Depends(require_permission("settings:read"))):
    rows = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(100).all()
    return [
        {
            "id": a.id,
            "user_email": a.user_email,
            "action": a.action,
            "entity_type": a.entity_type,
            "entity_id": a.entity_id,
            "details_json": a.details_json,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]
