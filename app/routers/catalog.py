from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Coupon, Inventory, Product, ProductVariant
from app.security import log_audit, require_permission

router = APIRouter(prefix="/catalog", tags=["Products & Catalogue"])


def _variant_stock(db: Session, variant_id: int) -> int:
    total = db.query(func.coalesce(func.sum(Inventory.qty_available), 0)).filter(Inventory.variant_id == variant_id).scalar()
    return int(total or 0)


def serialize_product(db: Session, p: Product) -> dict:
    variants = []
    for v in sorted(p.variants, key=lambda x: x.size_grams):
        stock = _variant_stock(db, v.id)
        variants.append({
            "id": v.id,
            "sku": v.sku,
            "size_grams": v.size_grams,
            "label": v.label,
            "mrp": float(v.mrp),
            "selling_price": float(v.selling_price),
            "b2b_price": float(v.b2b_price or 0),
            "moq_b2b": v.moq_b2b,
            "stock_available": stock,
            "in_stock": stock > 0,
            "reorder_threshold": v.reorder_threshold,
            "is_active": v.is_active,
        })
    return {
        "id": p.id,
        "slug": p.slug,
        "name": p.name,
        "variety": p.variety,
        "tag": p.tag,
        "short_description": p.short_description,
        "long_description": p.long_description,
        "origin_info": p.origin_info,
        "ingredients": p.ingredients,
        "storage_instructions": p.storage_instructions,
        "hsn_code": p.hsn_code,
        "gst_rate": float(p.gst_rate or 0),
        "is_featured": p.is_featured,
        "is_bestseller": p.is_bestseller,
        "is_active": p.is_active,
        "image_url": p.image_url,
        "variants": variants,
    }


@router.get("/products")
def list_products(
    q: str = Query("", description="Search by name or description"),
    variety: str = Query("", description="Filter by variety"),
    size_grams: int | None = Query(None, description="Filter by pack size in grams"),
    featured_only: bool = False,
    db: Session = Depends(get_db),
):
    query = db.query(Product).filter(Product.is_active.is_(True))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((Product.name.ilike(like)) | (Product.short_description.ilike(like)) | (Product.variety.ilike(like)))
    if variety:
        query = query.filter(Product.variety.ilike(variety.strip()))
    if featured_only:
        query = query.filter(Product.is_featured.is_(True))
    products = query.order_by(Product.sort_order.asc(), Product.id.asc()).all()
    out = []
    for p in products:
        data = serialize_product(db, p)
        if size_grams is not None:
            data["variants"] = [v for v in data["variants"] if v["size_grams"] == size_grams]
            if not data["variants"]:
                continue
        out.append(data)
    return {"items": out, "total": len(out)}


@router.get("/products/{slug}")
def get_product(slug: str, db: Session = Depends(get_db)):
    p = db.query(Product).filter(Product.slug == slug, Product.is_active.is_(True)).first()
    if not p:
        raise HTTPException(status_code=404, detail="Product not found")
    return serialize_product(db, p)


class VariantUpdateRequest(BaseModel):
    mrp: Decimal | None = None
    selling_price: Decimal | None = None
    b2b_price: Decimal | None = None
    reorder_threshold: int | None = None
    is_active: bool | None = None


@router.patch("/variants/{variant_id}")
def update_variant(
    variant_id: int,
    payload: VariantUpdateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("products:write")),
):
    v = db.query(ProductVariant).filter(ProductVariant.id == variant_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Variant not found")
    for field in ("mrp", "selling_price", "b2b_price", "reorder_threshold", "is_active"):
        val = getattr(payload, field)
        if val is not None:
            setattr(v, field, val)
    log_audit(db, user, "variant.updated", "product_variant", v.id, payload.model_dump(exclude_none=True))
    db.commit()
    return {"ok": True, "id": v.id, "sku": v.sku, "selling_price": float(v.selling_price)}


class CouponValidateRequest(BaseModel):
    code: str
    subtotal: Decimal


@router.post("/coupons/validate")
def validate_coupon(payload: CouponValidateRequest, db: Session = Depends(get_db)):
    code = payload.code.strip().upper()
    c = db.query(Coupon).filter(Coupon.code == code, Coupon.is_active.is_(True)).first()
    if not c:
        raise HTTPException(status_code=404, detail="Coupon code not found or inactive")
    if payload.subtotal < c.min_order_amount:
        raise HTTPException(status_code=400, detail=f"Minimum order amount is ₹{c.min_order_amount}")
    if c.usage_limit is not None and c.times_used >= c.usage_limit:
        raise HTTPException(status_code=400, detail="Coupon usage limit reached")
    if c.discount_type == "percent":
        discount = (payload.subtotal * c.discount_value / Decimal("100")).quantize(Decimal("0.01"))
        if c.max_discount is not None:
            discount = min(discount, c.max_discount)
    else:
        discount = min(c.discount_value, payload.subtotal)
    return {"valid": True, "code": c.code, "discount_amount": float(discount), "description": c.description}
