from datetime import date, timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    FinishedBatch,
    Inventory,
    InventoryMovement,
    PackingOrder,
    Product,
    ProductVariant,
    PurchaseOrder,
    RawMaterialLot,
    Supplier,
    SupplierDocument,
)
from app.security import log_audit, require_permission

router = APIRouter(prefix="/operations", tags=["Inventory, Suppliers & Traceability"])


@router.get("/inventory")
def list_inventory(db: Session = Depends(get_db), _user=Depends(require_permission("inventory:read"))):
    rows = db.query(Inventory, ProductVariant, Product).join(
        ProductVariant, Inventory.variant_id == ProductVariant.id
    ).join(
        Product, ProductVariant.product_id == Product.id
    ).order_by(Product.sort_order.asc(), ProductVariant.size_grams.asc()).all()
    items = []
    for inv, var, prod in rows:
        items.append({
            "inventory_id": inv.id,
            "variant_id": var.id,
            "sku": var.sku,
            "product_name": prod.name,
            "variety": prod.variety,
            "size_label": var.label,
            "warehouse_location": inv.warehouse_location,
            "qty_available": inv.qty_available,
            "qty_reserved": inv.qty_reserved,
            "qty_dispatched": inv.qty_dispatched,
            "qty_damaged": inv.qty_damaged,
            "reorder_threshold": var.reorder_threshold,
            "low_stock": inv.qty_available <= var.reorder_threshold,
            "unit_cost": float(inv.unit_cost or 0),
            "stock_value": float((inv.unit_cost or 0) * inv.qty_available),
        })
    return {"items": items, "total_value": sum(i["stock_value"] for i in items)}


class StockAdjustRequest(BaseModel):
    inventory_id: int
    movement_type: str  # stock_in | stock_out | adjustment | damage | return
    quantity: int = Field(..., ge=1)
    notes: str = ""


@router.post("/inventory/adjust")
def adjust_stock(
    payload: StockAdjustRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("inventory:write")),
):
    inv = db.query(Inventory).filter(Inventory.id == payload.inventory_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Inventory record not found")
    delta = payload.quantity if payload.movement_type in ("stock_in", "return") else -payload.quantity
    if inv.qty_available + delta < 0:
        raise HTTPException(status_code=400, detail="Cannot reduce stock below zero")
    inv.qty_available += delta
    if payload.movement_type == "damage":
        inv.qty_damaged += payload.quantity
    db.add(InventoryMovement(
        inventory_id=inv.id,
        variant_id=inv.variant_id,
        movement_type=payload.movement_type,
        quantity=delta,
        reference_type="manual",
        notes=payload.notes,
        created_by_id=user.id,
    ))
    log_audit(db, user, "inventory.adjusted", "inventory", inv.id, payload.model_dump())
    db.commit()
    return {"ok": True, "qty_available": inv.qty_available}


@router.get("/inventory/movements")
def list_movements(db: Session = Depends(get_db), _user=Depends(require_permission("inventory:read"))):
    rows = db.query(InventoryMovement, ProductVariant).join(
        ProductVariant, InventoryMovement.variant_id == ProductVariant.id
    ).order_by(InventoryMovement.created_at.desc()).limit(100).all()
    return [
        {
            "id": m.id,
            "sku": v.sku,
            "movement_type": m.movement_type,
            "quantity": m.quantity,
            "reference_type": m.reference_type,
            "reference_id": m.reference_id,
            "notes": m.notes,
            "created_at": m.created_at.isoformat(),
        }
        for m, v in rows
    ]


@router.get("/suppliers")
def list_suppliers(db: Session = Depends(get_db), _user=Depends(require_permission("suppliers:read"))):
    suppliers = db.query(Supplier).order_by(Supplier.id.asc()).all()
    return [
        {
            "id": s.id,
            "name": s.name,
            "supplier_type": s.supplier_type,
            "contact_person": s.contact_person,
            "phone": s.phone,
            "email": s.email,
            "website": s.website,
            "address": s.address,
            "gstin": s.gstin,
            "fssai_licence": s.fssai_licence,
            "payment_terms": s.payment_terms,
            "verification_status": s.verification_status,
            "notes": s.notes,
            "documents": [
                {"id": d.id, "doc_type": d.doc_type, "title": d.title, "status": d.status, "expiry_date": str(d.expiry_date) if d.expiry_date else None}
                for d in s.documents
            ],
        }
        for s in suppliers
    ]


@router.get("/traceability")
def get_traceability(db: Session = Depends(get_db), _user=Depends(require_permission("batches:read"))):
    lots = db.query(RawMaterialLot).order_by(RawMaterialLot.id.desc()).all()
    orders = db.query(PackingOrder).order_by(PackingOrder.id.desc()).all()
    batches = db.query(FinishedBatch).order_by(FinishedBatch.id.desc()).all()
    sup_map = {s.id: s.name for s in db.query(Supplier).all()}
    var_map = {v.id: v.sku for v in db.query(ProductVariant).all()}
    lot_map = {l.id: l.lot_code for l in lots}

    return {
        "raw_lots": [
            {
                "id": l.id,
                "lot_code": l.lot_code,
                "supplier_name": sup_map.get(l.supplier_id, ""),
                "variety": l.variety,
                "processing_type": l.processing_type,
                "harvest_region": l.harvest_region,
                "received_date": str(l.received_date) if l.received_date else None,
                "quantity_received_kg": float(l.quantity_received_kg),
                "quantity_available_kg": float(l.quantity_available_kg),
                "coa_reference": l.coa_reference,
                "qc_status": l.qc_status,
            }
            for l in lots
        ],
        "packing_orders": [
            {
                "id": p.id,
                "order_code": p.order_code,
                "raw_lot_code": lot_map.get(p.raw_lot_id, ""),
                "packer_name": sup_map.get(p.packer_supplier_id, "TBD"),
                "sku": var_map.get(p.variant_id, ""),
                "raw_quantity_kg": float(p.raw_quantity_kg),
                "planned_units": p.planned_units,
                "actual_units": p.actual_units,
                "packaging_material_batch": p.packaging_material_batch,
                "packing_date": str(p.packing_date) if p.packing_date else None,
                "status": p.status,
            }
            for p in orders
        ],
        "finished_batches": [
            {
                "id": b.id,
                "batch_number": b.batch_number,
                "raw_lot_code": lot_map.get(b.raw_lot_id, ""),
                "sku": var_map.get(b.variant_id, ""),
                "packing_date": str(b.packing_date) if b.packing_date else None,
                "best_before_date": str(b.best_before_date) if b.best_before_date else None,
                "units_produced": b.units_produced,
                "units_rejected": b.units_rejected,
                "retain_sample_ref": b.retain_sample_ref,
                "qc_status": b.qc_status,
            }
            for b in batches
        ],
    }


class BatchApproveRequest(BaseModel):
    qc_status: str  # Approved | Hold | Recalled


@router.patch("/batches/{batch_id}")
def update_batch_status(
    batch_id: int,
    payload: BatchApproveRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("batches:write")),
):
    batch = db.query(FinishedBatch).filter(FinishedBatch.id == batch_id).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    batch.qc_status = payload.qc_status
    if payload.qc_status == "Approved":
        batch.approved_by_id = user.id
    log_audit(db, user, "batch.qc_updated", "finished_batch", batch.id, {"qc_status": payload.qc_status})
    db.commit()
    return {"ok": True, "qc_status": batch.qc_status}
