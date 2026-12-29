from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import WhatsAppContact, WhatsAppMessage, WhatsAppTemplate
from app.security import require_permission
from app.services.whatsapp import WhatsAppService

router = APIRouter(prefix="/whatsapp", tags=["WhatsApp Business Cloud API"])
settings = get_settings()


@router.get("/status")
def whatsapp_status(_user=Depends(require_permission("whatsapp:read"))):
    return {
        "mode": "sandbox" if WhatsAppService.is_sandbox() else "live",
        "configured": not WhatsAppService.is_sandbox(),
        "api_version": settings.WHATSAPP_API_VERSION,
        "note": "Official WhatsApp Business Platform / Cloud API adapter. Configure Meta credentials in .env to enable live delivery."
        if WhatsAppService.is_sandbox()
        else "Live Meta Cloud API configured.",
    }


@router.get("/templates")
def list_templates(db: Session = Depends(get_db), _user=Depends(require_permission("whatsapp:read"))):
    rows = db.query(WhatsAppTemplate).order_by(WhatsAppTemplate.id.asc()).all()
    return [
        {
            "id": t.id,
            "name": t.name,
            "category": t.category,
            "language": t.language,
            "body_text": t.body_text,
            "approval_status": t.approval_status,
            "is_active": t.is_active,
        }
        for t in rows
    ]


@router.get("/contacts")
def list_contacts(db: Session = Depends(get_db), _user=Depends(require_permission("whatsapp:read"))):
    rows = db.query(WhatsAppContact).order_by(WhatsAppContact.last_message_at.desc()).all()
    return [
        {
            "id": c.id,
            "phone": c.phone,
            "name": c.name,
            "opt_in": c.opt_in,
            "status": c.status,
            "lead_id": c.lead_id,
            "customer_id": c.customer_id,
            "last_message_at": c.last_message_at.isoformat() if c.last_message_at else None,
        }
        for c in rows
    ]


@router.get("/contacts/{contact_id}/messages")
def get_messages(contact_id: int, db: Session = Depends(get_db), _user=Depends(require_permission("whatsapp:read"))):
    rows = db.query(WhatsAppMessage).filter(WhatsAppMessage.contact_id == contact_id).order_by(WhatsAppMessage.created_at.asc()).all()
    return [
        {
            "id": m.id,
            "direction": m.direction,
            "template_name": m.template_name,
            "body": m.body,
            "status": m.status,
            "created_at": m.created_at.isoformat(),
        }
        for m in rows
    ]


class SendWhatsAppRequest(BaseModel):
    phone: str = Field(..., min_length=8)
    name: str = ""
    body: str = Field(..., min_length=1)
    template_name: str = ""
    lead_id: int | None = None


@router.post("/send", status_code=201)
def send_whatsapp_message(
    payload: SendWhatsAppRequest,
    db: Session = Depends(get_db),
    _user=Depends(require_permission("whatsapp:write")),
):
    phone = payload.phone.strip()
    contact = db.query(WhatsAppContact).filter(WhatsAppContact.phone == phone).first()
    if not contact:
        contact = WhatsAppContact(phone=phone, name=payload.name or phone, lead_id=payload.lead_id, opt_in=True)
        db.add(contact)
        db.flush()
    if not contact.opt_in:
        raise HTTPException(status_code=400, detail="Contact has opted out of WhatsApp messages.")
    res = WhatsAppService.send_message(phone, payload.body, payload.template_name)
    msg = WhatsAppMessage(
        contact_id=contact.id,
        direction="outbound",
        template_name=payload.template_name,
        body=payload.body,
        provider_message_id=res.get("provider_message_id", ""),
        status=res.get("status", "sandbox_queued"),
        error_message=res.get("error_message", ""),
    )
    contact.last_message_at = datetime.now(timezone.utc)
    db.add(msg)
    db.commit()
    return {"ok": True, "mode": res.get("mode"), "status": msg.status, "contact_id": contact.id, "message_id": msg.id}


@router.get("/webhook")
def verify_webhook(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
    hub_challenge: str = Query("", alias="hub.challenge"),
):
    if hub_mode == "subscribe" and settings.WHATSAPP_VERIFY_TOKEN and hub_verify_token == settings.WHATSAPP_VERIFY_TOKEN:
        return int(hub_challenge) if hub_challenge.isdigit() else hub_challenge
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@router.post("/webhook")
async def inbound_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    sig = request.headers.get("X-Hub-Signature-256", "")
    if not WhatsAppService.is_sandbox() and not WhatsAppService.verify_meta_signature(raw, sig):
        raise HTTPException(status_code=401, detail="Invalid Meta webhook signature")
    data = await request.json()
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for m in value.get("messages", []):
                sender = m.get("from", "")
                text = (m.get("text") or {}).get("body", "")
                if sender and text:
                    contact = db.query(WhatsAppContact).filter(WhatsAppContact.phone == sender).first()
                    if not contact:
                        contact = WhatsAppContact(phone=sender, name=sender, opt_in=True)
                        db.add(contact)
                        db.flush()
                    if text.strip().upper() == "STOP":
                        contact.opt_in = False
                    db.add(WhatsAppMessage(contact_id=contact.id, direction="inbound", body=text, provider_message_id=m.get("id", ""), status="delivered"))
                    contact.last_message_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True}
