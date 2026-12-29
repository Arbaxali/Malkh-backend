import json
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    Coupon,
    Customer,
    Inventory,
    InventoryMovement,
    Notification,
    Order,
    OrderItem,
    Payment,
    Product,
    ProductVariant,
    Shipment,
    User,
)
from app.security import get_current_user, get_optional_user, log_audit, require_permission
from app.services.payment import PaymentService
from app.services.order_notifications import notify_new_order, notify_payment_verified
from app.services.tax_invoice import D, calculate_gst_breakdown, generate_invoice_from_order, get_setting

router = APIRouter(prefix="/orders", tags=["Orders, Checkout & Payments"])


class CartItemInput(BaseModel):
    variant_id: int
    quantity: int = Field(..., ge=1, le=500)


class CheckoutRequest(BaseModel):
    items: list[CartItemInput] = Field(..., min_length=1)
    customer_name: str = Field(..., min_length=2, max_length=200)
    customer_email: str = ""
    customer_phone: str = Field(..., min_length=8, max_length=40)
    customer_gstin: str = ""
    shipping_address: str = Field(..., min_length=5)
    billing_address: str = ""
    city: str = "Bengaluru"
    state: str = "Karnataka"
    pin_code: str = Field(..., min_length=5, max_length=12)
    payment_method: str = "razorpay"  # razorpay | upi | card | netbanking | cod
    coupon_code: str = ""
    channel: str = "website"
    notes: str = ""


def _serialize_order(o: Order) -> dict:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "channel": o.channel,
        "status": o.status,
        "payment_status": o.payment_status,
        "payment_method": o.payment_method,
        "customer_name": o.customer_name,
        "customer_email": o.customer_email,
        "customer_phone": o.customer_phone,
        "customer_gstin": o.customer_gstin,
        "shipping_address": o.shipping_address,
        "billing_address": o.billing_address,
        "city": o.city,
        "state": o.state,
        "pin_code": o.pin_code,
        "coupon_code": o.coupon_code,
        "subtotal": float(o.subtotal),
        "discount_amount": float(o.discount_amount),
        "taxable_amount": float(o.taxable_amount),
        "cgst_amount": float(o.cgst_amount),
        "sgst_amount": float(o.sgst_amount),
        "igst_amount": float(o.igst_amount),
        "tax_amount": float(o.tax_amount),
        "shipping_amount": float(o.shipping_amount),
        "grand_total": float(o.grand_total),
        "is_gst_applied": o.is_gst_applied,
        "notes": o.notes,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "items": [
            {
                "id": i.id,
                "variant_id": i.variant_id,
                "product_name": i.product_name,
                "variant_label": i.variant_label,
                "sku": i.sku,
                "hsn_code": i.hsn_code,
                "quantity": i.quantity,
                "unit_price": float(i.unit_price),
                "line_total": float(i.line_total),
            }
            for i in o.items
        ],
        "payments": [
            {
                "id": p.id,
                "provider": p.provider,
                "provider_order_id": p.provider_order_id,
                "provider_payment_id": p.provider_payment_id,
                "amount": float(p.amount),
                "status": p.status,
                "verified_via_webhook": p.verified_via_webhook,
            }
            for p in o.payments
        ],
        "shipments": [
            {
                "id": s.id,
                "courier_name": s.courier_name,
                "tracking_number": s.tracking_number,
                "tracking_url": s.tracking_url,
                "status": s.status,
                "shipped_at": s.shipped_at.isoformat() if s.shipped_at else None,
            }
            for s in o.shipments
        ],
    }


@router.post("/checkout", status_code=201)
def checkout(
    payload: CheckoutRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_optional_user),
):
    is_gst_reg = get_setting(db, "is_gst_registered", "false").lower() == "true"
    seller_state = get_setting(db, "business_state", "Karnataka")
    free_ship_threshold = D(get_setting(db, "free_shipping_threshold", "799"))
    flat_ship_fee = D(get_setting(db, "flat_shipping_fee", "60"))
    cod_enabled = get_setting(db, "cod_enabled", "true").lower() == "true"

    if payload.payment_method == "cod" and not cod_enabled:
        raise HTTPException(status_code=400, detail="Cash on Delivery is currently disabled.")

    subtotal = Decimal("0.00")
    order_items_to_create: list[tuple[ProductVariant, Product, int, Decimal, Inventory]] = []

    # Transactional stock reservation to prevent overselling
    for req_item in payload.items:
        variant = db.query(ProductVariant).filter(ProductVariant.id == req_item.variant_id, ProductVariant.is_active.is_(True)).first()
        if not variant:
            raise HTTPException(status_code=404, detail=f"Product variant {req_item.variant_id} not found")
        product = db.query(Product).filter(Product.id == variant.product_id).first()
        inv = db.query(Inventory).filter(Inventory.variant_id == variant.id).first()
        if not inv or inv.qty_available < req_item.quantity:
            avail = inv.qty_available if inv else 0
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient stock for {product.name} ({variant.label}). Available: {avail}",
            )
        line_sub = D(variant.selling_price) * req_item.quantity
        subtotal += line_sub
        order_items_to_create.append((variant, product, req_item.quantity, line_sub, inv))

    # Coupon calculation on backend
    discount_amount = Decimal("0.00")
    applied_coupon = ""
    if payload.coupon_code.strip():
        c = db.query(Coupon).filter(Coupon.code == payload.coupon_code.strip().upper(), Coupon.is_active.is_(True)).first()
        if c and subtotal >= c.min_order_amount and (c.usage_limit is None or c.times_used < c.usage_limit):
            if c.discount_type == "percent":
                discount_amount = (subtotal * c.discount_value / Decimal("100")).quantize(Decimal("0.01"))
                if c.max_discount is not None:
                    discount_amount = min(discount_amount, c.max_discount)
            else:
                discount_amount = min(c.discount_value, subtotal)
            c.times_used += 1
            applied_coupon = c.code

    taxable_amount = max(Decimal("0.00"), subtotal - discount_amount)

    # GST calculation strictly gated by is_gst_registered setting
    cgst = sgst = igst = total_tax = Decimal("0.00")
    if is_gst_reg:
        for variant, product, qty, line_sub, _ in order_items_to_create:
            share = (line_sub / subtotal) if subtotal > 0 else Decimal("0")
            item_taxable = max(Decimal("0.00"), line_sub - (discount_amount * share))
            bd = calculate_gst_breakdown(item_taxable, D(product.gst_rate), seller_state, payload.state, True)
            cgst += bd["cgst"]
            sgst += bd["sgst"]
            igst += bd["igst"]
            total_tax += bd["total_tax"]

    shipping_amount = Decimal("0.00") if taxable_amount >= free_ship_threshold else flat_ship_fee
    grand_total = D(taxable_amount + total_tax + shipping_amount)

    # Resolve or create customer profile
    customer = None
    if current_user:
        customer = db.query(Customer).filter(Customer.user_id == current_user.id).first()
    if not customer and payload.customer_email:
        customer = db.query(Customer).filter(Customer.email == payload.customer_email.strip().lower()).first()
    if not customer:
        count = db.query(Customer).count()
        customer = Customer(
            user_id=current_user.id if current_user else None,
            customer_code=f"CUST-{count + 1:04d}",
            full_name=payload.customer_name.strip(),
            email=payload.customer_email.strip().lower(),
            phone=payload.customer_phone.strip(),
            gstin=payload.customer_gstin.strip().upper(),
            city=payload.city.strip(),
            state=payload.state.strip(),
        )
        db.add(customer)
        db.flush()

    order_no = f"MLK-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
    order = Order(
        order_number=order_no,
        customer_id=customer.id,
        channel=payload.channel,
        status="Confirmed" if payload.payment_method == "cod" else "Payment Pending",
        payment_status="Unpaid",
        payment_method=payload.payment_method,
        customer_name=payload.customer_name.strip(),
        customer_email=payload.customer_email.strip().lower(),
        customer_phone=payload.customer_phone.strip(),
        customer_gstin=payload.customer_gstin.strip().upper(),
        shipping_address=payload.shipping_address.strip(),
        billing_address=(payload.billing_address or payload.shipping_address).strip(),
        city=payload.city.strip(),
        state=payload.state.strip(),
        pin_code=payload.pin_code.strip(),
        coupon_code=applied_coupon,
        subtotal=subtotal,
        discount_amount=discount_amount,
        taxable_amount=taxable_amount,
        cgst_amount=cgst,
        sgst_amount=sgst,
        igst_amount=igst,
        tax_amount=total_tax,
        shipping_amount=shipping_amount,
        grand_total=grand_total,
        is_gst_applied=is_gst_reg,
        notes=payload.notes,
    )
    db.add(order)
    db.flush()

    # Create items + reserve inventory
    for variant, product, qty, line_sub, inv in order_items_to_create:
        db.add(OrderItem(
            order_id=order.id,
            variant_id=variant.id,
            product_name=product.name,
            variant_label=variant.label,
            sku=variant.sku,
            hsn_code=product.hsn_code,
            quantity=qty,
            unit_price=D(variant.selling_price),
            gst_rate=D(product.gst_rate) if is_gst_reg else Decimal("0.00"),
            line_total=line_sub,
        ))
        inv.qty_available -= qty
        inv.qty_reserved += qty
        db.add(InventoryMovement(
            inventory_id=inv.id,
            variant_id=variant.id,
            movement_type="reserve",
            quantity=-qty,
            reference_type="order",
            reference_id=order.order_number,
            notes=f"Reserved for order {order.order_number}",
        ))

    gateway_info = None
    if payload.payment_method != "cod":
        gateway_info = PaymentService.create_gateway_order(order.order_number, grand_total, payload.payment_method)
        db.add(Payment(
            order_id=order.id,
            provider=gateway_info["provider"],
            provider_order_id=gateway_info["provider_order_id"],
            amount=grand_total,
            method=payload.payment_method,
            status="created",
        ))
    else:
        # For COD, issue invoice immediately
        generate_invoice_from_order(db, order, "invoice")

    db.add(Notification(
        title=f"New Order {order.order_number}",
        message=f"{order.customer_name} placed an order worth ₹{grand_total:.2f} ({payload.payment_method}).",
        event_type="new_order",
    ))
    db.commit()
    db.refresh(order)
    background_tasks.add_task(notify_new_order, order.id)
    return {"order": _serialize_order(order), "payment_gateway": gateway_info}


@router.post("/payments/webhook/sandbox-verify")
def sandbox_verify_payment(payload: dict, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Sandbox-only endpoint simulating a verified server-side gateway webhook.
    Disabled automatically when live Razorpay credentials are configured.
    """
    from app.config import get_settings
    if not get_settings().payment_sandbox_mode:
        raise HTTPException(status_code=403, detail="Sandbox verify is disabled when live Razorpay keys are configured.")
    order_number = payload.get("order_number", "")
    order = db.query(Order).filter(Order.order_number == order_number).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    payment = db.query(Payment).filter(Payment.order_id == order.id).first()
    if payment:
        payment.status = "verified"
        payment.provider_payment_id = f"pay_sbx_{secrets.token_hex(6)}"
        payment.verified_via_webhook = True
        payment.raw_payload_json = json.dumps({"simulated": True, "order_number": order_number})
    order.payment_status = "Paid"
    order.status = "Confirmed"
    inv = generate_invoice_from_order(db, order, "invoice")
    db.commit()
    background_tasks.add_task(notify_payment_verified, order.id, inv.invoice_number)
    return {"ok": True, "order_number": order.order_number, "payment_status": "Paid", "invoice_number": inv.invoice_number}


@router.post("/payments/webhook/razorpay")
async def razorpay_webhook(request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    raw_body = await request.body()
    sig = request.headers.get("X-Razorpay-Signature", "")
    if not PaymentService.verify_webhook_signature(raw_body, sig):
        raise HTTPException(status_code=401, detail="Invalid Razorpay webhook signature")
    event = json.loads(raw_body.decode("utf-8"))
    if event.get("event") in ("payment.captured", "order.paid"):
        entity = event.get("payload", {}).get("payment", {}).get("entity", {})
        rzp_order_id = entity.get("order_id", "")
        payment = db.query(Payment).filter(Payment.provider_order_id == rzp_order_id).first()
        if payment:
            payment.status = "verified"
            payment.provider_payment_id = entity.get("id", "")
            payment.verified_via_webhook = True
            payment.raw_payload_json = raw_body.decode("utf-8")
            order = db.query(Order).filter(Order.id == payment.order_id).first()
            if order:
                order.payment_status = "Paid"
                order.status = "Confirmed"
                inv = generate_invoice_from_order(db, order, "invoice")
                background_tasks.add_task(notify_payment_verified, order.id, inv.invoice_number)
            db.commit()
    return {"ok": True}


@router.get("/track")
def track_order(order_number: str = Query(...), phone: str = Query(""), db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.order_number == order_number.strip().upper()).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found. Please check your order number.")
    if phone:
        clean_in = "".join(c for c in phone if c.isdigit())[-10:]
        clean_db = "".join(c for c in order.customer_phone if c.isdigit())[-10:]
        if clean_in and clean_db and clean_in != clean_db:
            raise HTTPException(status_code=403, detail="Phone number does not match this order.")
    return _serialize_order(order)


@router.get("/my")
def my_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    customer = db.query(Customer).filter(Customer.user_id == user.id).first()
    if not customer:
        return {"items": []}
    orders = db.query(Order).filter(Order.customer_id == customer.id).order_by(Order.created_at.desc()).all()
    return {"items": [_serialize_order(o) for o in orders]}


@router.get("")
def list_orders(
    status: str = Query(""),
    q: str = Query(""),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user=Depends(require_permission("orders:read")),
):
    query = db.query(Order)
    if status:
        query = query.filter(Order.status == status)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((Order.order_number.ilike(like)) | (Order.customer_name.ilike(like)) | (Order.customer_phone.ilike(like)))
    total = query.count()
    rows = query.order_by(Order.created_at.desc()).offset((page - 1) * limit).limit(limit).all()
    return {"items": [_serialize_order(o) for o in rows], "total": total, "page": page}


class OrderUpdateRequest(BaseModel):
    status: str | None = None
    courier_name: str | None = None
    tracking_number: str | None = None
    notes: str | None = None


@router.patch("/{order_id}")
def update_order(
    order_id: int,
    payload: OrderUpdateRequest,
    db: Session = Depends(get_db),
    user=Depends(require_permission("orders:read")),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if payload.status:
        old = order.status
        order.status = payload.status
        if payload.status == "Shipped" and old != "Shipped":
            for item in order.items:
                inv = db.query(Inventory).filter(Inventory.variant_id == item.variant_id).first()
                if inv and inv.qty_reserved >= item.quantity:
                    inv.qty_reserved -= item.quantity
                    inv.qty_dispatched += item.quantity
                    db.add(InventoryMovement(
                        inventory_id=inv.id,
                        variant_id=item.variant_id,
                        movement_type="dispatch",
                        quantity=-item.quantity,
                        reference_type="order",
                        reference_id=order.order_number,
                        notes="Dispatched on shipment",
                        created_by_id=user.id,
                    ))
        if payload.status == "Cancelled" and old not in ("Cancelled", "Shipped", "Delivered"):
            for item in order.items:
                inv = db.query(Inventory).filter(Inventory.variant_id == item.variant_id).first()
                if inv and inv.qty_reserved >= item.quantity:
                    inv.qty_reserved -= item.quantity
                    inv.qty_available += item.quantity
                    db.add(InventoryMovement(
                        inventory_id=inv.id,
                        variant_id=item.variant_id,
                        movement_type="release",
                        quantity=item.quantity,
                        reference_type="order",
                        reference_id=order.order_number,
                        notes="Released on cancellation",
                        created_by_id=user.id,
                    ))
    if payload.courier_name or payload.tracking_number:
        ship = db.query(Shipment).filter(Shipment.order_id == order.id).first()
        if not ship:
            ship = Shipment(order_id=order.id)
            db.add(ship)
        if payload.courier_name:
            ship.courier_name = payload.courier_name
        if payload.tracking_number:
            ship.tracking_number = payload.tracking_number
        ship.status = "Dispatched" if order.status == "Shipped" else ship.status
        if order.status == "Shipped":
            ship.shipped_at = datetime.now(timezone.utc)
    if payload.notes is not None:
        order.notes = payload.notes
    log_audit(db, user, "order.updated", "order", order.id, payload.model_dump(exclude_none=True))
    db.commit()
    db.refresh(order)
    return _serialize_order(order)
