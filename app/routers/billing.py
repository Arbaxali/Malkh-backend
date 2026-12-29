from datetime import date
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import CreditNote, Invoice, Order
from app.security import log_audit, require_permission
from app.services.tax_invoice import D, generate_invoice_from_order, render_invoice_pdf

router = APIRouter(prefix="/billing", tags=["GST Billing & Invoices"])


def _serialize_invoice(inv: Invoice) -> dict:
    return {
        "id": inv.id,
        "invoice_number": inv.invoice_number,
        "invoice_type": inv.invoice_type,
        "financial_year": inv.financial_year,
        "order_id": inv.order_id,
        "issue_date": str(inv.issue_date),
        "seller_name": inv.seller_name,
        "seller_gstin": inv.seller_gstin,
        "is_gst_registered": inv.is_gst_registered,
        "customer_name": inv.customer_name,
        "customer_state": inv.customer_state,
        "customer_gstin": inv.customer_gstin,
        "subtotal": float(inv.subtotal),
        "discount_amount": float(inv.discount_amount),
        "taxable_amount": float(inv.taxable_amount),
        "cgst_amount": float(inv.cgst_amount),
        "sgst_amount": float(inv.sgst_amount),
        "igst_amount": float(inv.igst_amount),
        "shipping_amount": float(inv.shipping_amount),
        "grand_total": float(inv.grand_total),
        "amount_in_words": inv.amount_in_words,
        "status": inv.status,
        "items": [
            {
                "description": i.description,
                "hsn_code": i.hsn_code,
                "quantity": i.quantity,
                "unit_price": float(i.unit_price),
                "taxable_value": float(i.taxable_value),
                "gst_rate": float(i.gst_rate),
                "cgst_amount": float(i.cgst_amount),
                "sgst_amount": float(i.sgst_amount),
                "igst_amount": float(i.igst_amount),
                "line_total": float(i.line_total),
            }
            for i in inv.items
        ],
    }


@router.get("/invoices")
def list_invoices(db: Session = Depends(get_db), _user=Depends(require_permission("invoices:read"))):
    rows = db.query(Invoice).order_by(Invoice.id.desc()).all()
    return {"items": [_serialize_invoice(r) for r in rows], "total": len(rows)}


@router.post("/invoices/from-order/{order_id}", status_code=201)
def create_invoice_for_order(
    order_id: int,
    db: Session = Depends(get_db),
    user=Depends(require_permission("invoices:write")),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    inv = generate_invoice_from_order(db, order, "invoice")
    log_audit(db, user, "invoice.generated", "invoice", inv.id, {"invoice_number": inv.invoice_number, "order_id": order_id})
    db.commit()
    db.refresh(inv)
    return _serialize_invoice(inv)


@router.get("/invoices/{invoice_id}/pdf")
def download_invoice_pdf(invoice_id: int, db: Session = Depends(get_db), _user=Depends(require_permission("invoices:read"))):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    try:
        pdf_bytes = render_invoice_pdf(inv)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{inv.invoice_number.replace("/", "-")}.pdf"'},
        )
    except ImportError:
        raise HTTPException(status_code=501, detail="ReportLab is not installed on this server. Install requirements.txt to enable PDF generation.")


@router.post("/invoices/{invoice_id}/cancel")
def cancel_invoice(invoice_id: int, db: Session = Depends(get_db), user=Depends(require_permission("invoices:cancel"))):
    inv = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv.status = "Cancelled"
    log_audit(db, user, "invoice.cancelled", "invoice", inv.id, {"invoice_number": inv.invoice_number})
    db.commit()
    return {"ok": True, "status": "Cancelled"}


class CreditNoteCreate(BaseModel):
    invoice_id: int
    note_type: str = "credit"
    amount: Decimal
    reason: str = ""


@router.post("/credit-notes", status_code=201)
def create_credit_note(
    payload: CreditNoteCreate,
    db: Session = Depends(get_db),
    user=Depends(require_permission("invoices:write")),
):
    inv = db.query(Invoice).filter(Invoice.id == payload.invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice not found")
    count = db.query(CreditNote).count()
    prefix = "CN" if payload.note_type == "credit" else "DN"
    note = CreditNote(
        note_number=f"MALKH/{prefix}/{count + 1:04d}",
        invoice_id=inv.id,
        note_type=payload.note_type,
        amount=D(payload.amount),
        reason=payload.reason,
        issue_date=date.today(),
    )
    db.add(note)
    log_audit(db, user, "credit_note.created", "credit_note", note.note_number, {"amount": float(payload.amount)})
    db.commit()
    return {"ok": True, "note_number": note.note_number}


@router.get("/gst-summary")
def gst_summary(db: Session = Depends(get_db), _user=Depends(require_permission("invoices:read"))):
    rows = db.query(
        func.count(Invoice.id),
        func.coalesce(func.sum(Invoice.taxable_amount), 0),
        func.coalesce(func.sum(Invoice.cgst_amount), 0),
        func.coalesce(func.sum(Invoice.sgst_amount), 0),
        func.coalesce(func.sum(Invoice.igst_amount), 0),
        func.coalesce(func.sum(Invoice.grand_total), 0),
    ).filter(Invoice.status != "Cancelled").one()
    return {
        "invoice_count": int(rows[0] or 0),
        "total_taxable_value": float(rows[1] or 0),
        "total_cgst": float(rows[2] or 0),
        "total_sgst": float(rows[3] or 0),
        "total_igst": float(rows[4] or 0),
        "total_grand_sales": float(rows[5] or 0),
        "disclaimer": "Reconciliation summary only. This application does not file GST returns or issue IRP e-invoices.",
    }
