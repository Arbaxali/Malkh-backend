import csv
import io
from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import CRMTask, Customer, Lead, LeadActivity
from app.security import log_audit, require_permission

router = APIRouter(prefix="/crm", tags=["CRM & B2B Leads"])

PIPELINE_STAGES = [
    "New Lead", "Contacted", "Qualified", "Meeting",
    "Sample Sent", "Quotation Sent", "Negotiation", "Converted", "Lost",
]


def _serialize_lead(l: Lead) -> dict:
    return {
        "id": l.id,
        "lead_code": l.lead_code,
        "business_name": l.business_name,
        "contact_person": l.contact_person,
        "phone": l.phone,
        "email": l.email,
        "website": l.website,
        "address": l.address,
        "buyer_category": l.buyer_category,
        "source": l.source,
        "contact_status": l.contact_status,
        "evidence_note": l.evidence_note,
        "suggested_approach": l.suggested_approach,
        "priority": l.priority,
        "status": l.status,
        "assigned_to_id": l.assigned_to_id,
        "estimated_order_value": float(l.estimated_order_value or 0),
        "notes": l.notes,
        "last_contacted_date": str(l.last_contacted_date) if l.last_contacted_date else None,
        "next_follow_up_date": str(l.next_follow_up_date) if l.next_follow_up_date else None,
        "converted_customer_id": l.converted_customer_id,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    }


@router.get("/dashboard")
def crm_dashboard(db: Session = Depends(get_db), _user=Depends(require_permission("crm:read"))):
    total = db.query(Lead).count()
    counts = dict(db.query(Lead.status, func.count(Lead.id)).group_by(Lead.status).all())
    today = date.today()
    follow_ups_due = db.query(Lead).filter(
        Lead.next_follow_up_date.isnot(None),
        Lead.next_follow_up_date <= today,
        Lead.status.notin_(["Converted", "Lost"]),
    ).count()
    pipeline_value = db.query(func.coalesce(func.sum(Lead.estimated_order_value), 0)).filter(
        Lead.status.notin_(["Lost"])
    ).scalar()
    converted = counts.get("Converted", 0)
    conv_pct = round((converted / total) * 100, 1) if total > 0 else 0.0
    by_priority = dict(db.query(Lead.priority, func.count(Lead.id)).group_by(Lead.priority).all())
    return {
        "total_leads": total,
        "new_leads": counts.get("New Lead", 0),
        "contacted": counts.get("Contacted", 0),
        "qualified": counts.get("Qualified", 0),
        "follow_ups_due": follow_ups_due,
        "converted": converted,
        "lost": counts.get("Lost", 0),
        "conversion_pct": conv_pct,
        "pipeline_value": float(pipeline_value or 0),
        "stages": [{"stage": s, "count": counts.get(s, 0)} for s in PIPELINE_STAGES],
        "by_priority": by_priority,
    }


@router.get("/leads")
def list_leads(
    q: str = Query(""),
    status: str = Query(""),
    priority: str = Query(""),
    category: str = Query(""),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("crm:read")),
):
    query = db.query(Lead)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(
            (Lead.business_name.ilike(like))
            | (Lead.contact_person.ilike(like))
            | (Lead.phone.ilike(like))
            | (Lead.email.ilike(like))
            | (Lead.address.ilike(like))
            | (Lead.buyer_category.ilike(like))
        )
    if status:
        query = query.filter(Lead.status == status)
    if priority:
        query = query.filter(Lead.priority == priority.upper())
    if category:
        query = query.filter(Lead.buyer_category.ilike(f"%{category.strip()}%"))
    total = query.count()
    rows = query.order_by(Lead.priority.asc(), Lead.id.asc()).offset((page - 1) * limit).limit(limit).all()
    return {"items": [_serialize_lead(l) for l in rows], "total": total, "page": page}


class LeadCreateRequest(BaseModel):
    business_name: str = Field(..., min_length=2)
    contact_person: str = ""
    phone: str = ""
    email: str = ""
    website: str = ""
    address: str = ""
    buyer_category: str = "Retail Store"
    source: str = "Manual Entry"
    priority: str = "B"
    status: str = "New Lead"
    estimated_order_value: Decimal = Decimal("10000.00")
    notes: str = ""
    next_follow_up_date: date | None = None


@router.post("/leads", status_code=201)
def create_lead(
    payload: LeadCreateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("crm:write")),
):
    count = db.query(Lead).count()
    code = f"LEAD-{count + 1:03d}"
    while db.query(Lead).filter(Lead.lead_code == code).first():
        count += 1
        code = f"LEAD-{count + 1:03d}"
    lead = Lead(lead_code=code, **payload.model_dump())
    db.add(lead)
    db.flush()
    db.add(LeadActivity(lead_id=lead.id, user_id=user.id, activity_type="note", summary="Lead created"))
    log_audit(db, user, "lead.created", "lead", lead.id, {"business_name": lead.business_name})
    db.commit()
    db.refresh(lead)
    return _serialize_lead(lead)


class LeadUpdateRequest(BaseModel):
    business_name: str | None = None
    contact_person: str | None = None
    phone: str | None = None
    email: str | None = None
    buyer_category: str | None = None
    priority: str | None = None
    status: str | None = None
    estimated_order_value: Decimal | None = None
    notes: str | None = None
    last_contacted_date: date | None = None
    next_follow_up_date: date | None = None


@router.patch("/leads/{lead_id}")
def update_lead(
    lead_id: int,
    payload: LeadUpdateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("crm:write")),
):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    old_status = lead.status
    data = payload.model_dump(exclude_none=True)
    for k, v in data.items():
        setattr(lead, k, v)
    if "status" in data and data["status"] != old_status:
        db.add(LeadActivity(
            lead_id=lead.id,
            user_id=user.id,
            activity_type="status_change",
            summary=f"Stage changed: {old_status} → {data['status']}",
        ))
    db.commit()
    db.refresh(lead)
    return _serialize_lead(lead)


@router.delete("/leads/{lead_id}")
def delete_lead(lead_id: int, db: Session = Depends(get_db), user=Depends(require_permission("crm:delete"))):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    db.delete(lead)
    log_audit(db, user, "lead.deleted", "lead", lead_id)
    db.commit()
    return {"ok": True}


class ActivityCreateRequest(BaseModel):
    activity_type: str = "call"
    summary: str = Field(..., min_length=2)
    details: str = ""


@router.get("/leads/{lead_id}/activities")
def get_lead_activities(lead_id: int, db: Session = Depends(get_db), _user=Depends(require_permission("crm:read"))):
    rows = db.query(LeadActivity).filter(LeadActivity.lead_id == lead_id).order_by(LeadActivity.created_at.desc()).all()
    return [
        {"id": a.id, "activity_type": a.activity_type, "summary": a.summary, "details": a.details, "created_at": a.created_at.isoformat()}
        for a in rows
    ]


@router.post("/leads/{lead_id}/activities", status_code=201)
def add_lead_activity(
    lead_id: int,
    payload: ActivityCreateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("crm:write")),
):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    act = LeadActivity(lead_id=lead.id, user_id=user.id, activity_type=payload.activity_type, summary=payload.summary, details=payload.details)
    lead.last_contacted_date = date.today()
    db.add(act)
    db.commit()
    return {"ok": True, "id": act.id}


@router.post("/leads/{lead_id}/convert")
def convert_lead(lead_id: int, db: Session = Depends(get_db), user=Depends(require_permission("crm:write"))):
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if lead.converted_customer_id:
        return {"ok": True, "customer_id": lead.converted_customer_id, "already_converted": True}
    count = db.query(Customer).count()
    cust = Customer(
        customer_code=f"CUST-{count + 1:04d}",
        full_name=lead.contact_person or lead.business_name,
        business_name=lead.business_name,
        customer_type="b2b",
        buyer_category=lead.buyer_category,
        email=lead.email,
        phone=lead.phone,
        discount_pct=Decimal("25.00"),
        payment_terms="Net 15 (to confirm)",
        notes=lead.notes,
    )
    db.add(cust)
    db.flush()
    lead.converted_customer_id = cust.id
    lead.status = "Converted"
    db.add(LeadActivity(lead_id=lead.id, user_id=user.id, activity_type="status_change", summary=f"Converted to B2B customer {cust.customer_code}"))
    db.commit()
    return {"ok": True, "customer_id": cust.id, "customer_code": cust.customer_code}


@router.get("/leads/export/csv")
def export_leads_csv(db: Session = Depends(get_db), _user=Depends(require_permission("crm:read"))):
    rows = db.query(Lead).order_by(Lead.priority.asc(), Lead.id.asc()).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Lead Code", "Priority", "Business Name", "Buyer Category", "Phone", "Email", "Website", "Address", "Status", "Est Value", "Next Follow-up", "Notes"])
    for l in rows:
        writer.writerow([
            l.lead_code, l.priority, l.business_name, l.buyer_category, l.phone, l.email,
            l.website, l.address, l.status, float(l.estimated_order_value or 0),
            str(l.next_follow_up_date or ""), l.notes,
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=malkh_leads.csv"},
    )


@router.post("/leads/import/csv")
async def import_leads_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user=Depends(require_permission("crm:write")),
):
    content = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(content))
    imported = 0
    for row in reader:
        bname = (row.get("Business name") or row.get("Business Name") or row.get("business_name") or "").strip()
        if not bname:
            continue
        if db.query(Lead).filter(Lead.business_name == bname).first():
            continue
        count = db.query(Lead).count()
        db.add(Lead(
            lead_code=f"LEAD-{count + 1:03d}",
            business_name=bname,
            buyer_category=(row.get("Buyer type") or row.get("buyer_category") or "Retail Store").strip(),
            phone=(row.get("Public phone") or row.get("phone") or "").strip(),
            email=(row.get("Public email") or row.get("email") or "").strip(),
            address=(row.get("Address") or row.get("address") or "").strip(),
            priority=((row.get("Priority") or row.get("priority") or "B").strip().upper()[:1]) or "B",
            status="New Lead",
            source=f"CSV Import: {file.filename}",
        ))
        imported += 1
    log_audit(db, user, "leads.imported", "lead", None, {"count": imported, "file": file.filename})
    db.commit()
    return {"ok": True, "imported": imported}


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db), _user=Depends(require_permission("crm:read"))):
    rows = db.query(CRMTask).order_by(CRMTask.is_completed.asc(), CRMTask.due_date.asc()).all()
    return [
        {"id": t.id, "lead_id": t.lead_id, "title": t.title, "due_date": str(t.due_date) if t.due_date else None, "priority": t.priority, "is_completed": t.is_completed}
        for t in rows
    ]
