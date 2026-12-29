from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────
# 1. RBAC & USERS
# ─────────────────────────────────────────────────────────────

class Role(Base):
    __tablename__ = "roles"
    id = Column(Integer, primary_key=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Permission(Base):
    __tablename__ = "permissions"
    id = Column(Integer, primary_key=True)
    role_code = Column(String(50), ForeignKey("roles.code", ondelete="CASCADE"), nullable=False, index=True)
    permission_code = Column(String(100), nullable=False)
    __table_args__ = (UniqueConstraint("role_code", "permission_code", name="uq_role_perm"),)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    full_name = Column(String(200), nullable=False)
    phone = Column(String(40), default="")
    password_hash = Column(String(255), nullable=False)
    role_code = Column(String(50), default="customer", nullable=False, index=True)
    is_active = Column(Boolean, default=True, nullable=False)
    whatsapp_opt_in = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ─────────────────────────────────────────────────────────────
# 2. CUSTOMERS & WISHLISTS
# ─────────────────────────────────────────────────────────────

class Customer(Base):
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    customer_code = Column(String(40), unique=True, nullable=False, index=True)
    full_name = Column(String(200), nullable=False)
    business_name = Column(String(255), default="")
    customer_type = Column(String(40), default="b2c", nullable=False)  # b2c | b2b
    buyer_category = Column(String(100), default="Direct Consumer")
    email = Column(String(255), default="", index=True)
    phone = Column(String(40), default="", index=True)
    gstin = Column(String(30), default="")
    state = Column(String(100), default="Karnataka")
    city = Column(String(100), default="Bengaluru")
    discount_pct = Column(Numeric(5, 2), default=Decimal("0.00"))
    credit_limit = Column(Numeric(12, 2), default=Decimal("0.00"))
    payment_terms = Column(String(100), default="Prepaid")
    whatsapp_opt_in = Column(Boolean, default=False)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    addresses = relationship("CustomerAddress", back_populates="customer", cascade="all, delete-orphan")


class CustomerAddress(Base):
    __tablename__ = "customer_addresses"
    id = Column(Integer, primary_key=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(60), default="Home")
    recipient_name = Column(String(200), nullable=False)
    phone = Column(String(40), nullable=False)
    address_line1 = Column(String(255), nullable=False)
    address_line2 = Column(String(255), default="")
    city = Column(String(100), nullable=False)
    state = Column(String(100), nullable=False)
    pin_code = Column(String(20), nullable=False)
    is_default = Column(Boolean, default=False)
    customer = relationship("Customer", back_populates="addresses")


class WishlistItem(Base):
    __tablename__ = "wishlists"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("user_id", "product_id", name="uq_user_wishlist"),)


# ─────────────────────────────────────────────────────────────
# 3. CATALOGUE: CATEGORIES, PRODUCTS, VARIANTS, IMAGES
# ─────────────────────────────────────────────────────────────

class Category(Base):
    __tablename__ = "categories"
    id = Column(Integer, primary_key=True)
    slug = Column(String(100), unique=True, nullable=False)
    name = Column(String(150), nullable=False)
    description = Column(Text, default="")
    sort_order = Column(Integer, default=0)


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True)
    slug = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    variety = Column(String(100), nullable=False, index=True)
    tag = Column(String(100), default="")
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    short_description = Column(Text, default="")
    long_description = Column(Text, default="")
    origin_info = Column(Text, default="")
    ingredients = Column(String(255), default="Honey (single ingredient — confirm per final batch label)")
    storage_instructions = Column(Text, default="Store in a cool, dry place away from direct sunlight. Do not refrigerate.")
    hsn_code = Column(String(20), default="")  # Admin-configured HSN
    gst_rate = Column(Numeric(5, 2), default=Decimal("0.00"))  # Only charged when business GST is enabled
    is_featured = Column(Boolean, default=True)
    is_bestseller = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    image_url = Column(String(500), default="")
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    variants = relationship("ProductVariant", back_populates="product", cascade="all, delete-orphan")
    images = relationship("ProductImage", back_populates="product", cascade="all, delete-orphan")


class ProductVariant(Base):
    __tablename__ = "product_variants"
    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    sku = Column(String(80), unique=True, nullable=False, index=True)
    size_grams = Column(Integer, nullable=False)  # 250, 500, 1000
    label = Column(String(50), nullable=False)  # "250 g", "500 g", "1 kg"
    mrp = Column(Numeric(12, 2), nullable=False)
    selling_price = Column(Numeric(12, 2), nullable=False)
    b2b_price = Column(Numeric(12, 2), default=Decimal("0.00"))
    moq_b2b = Column(Integer, default=12)
    reorder_threshold = Column(Integer, default=15)
    is_active = Column(Boolean, default=True)

    product = relationship("Product", back_populates="variants")


class ProductImage(Base):
    __tablename__ = "product_images"
    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    image_url = Column(String(500), nullable=False)
    alt_text = Column(String(255), default="")
    sort_order = Column(Integer, default=0)
    product = relationship("Product", back_populates="images")


# ─────────────────────────────────────────────────────────────
# 4. CRM: LEADS, ACTIVITIES, TASKS
# ─────────────────────────────────────────────────────────────

class Lead(Base):
    __tablename__ = "leads"
    id = Column(Integer, primary_key=True)
    lead_code = Column(String(40), unique=True, nullable=False, index=True)
    business_name = Column(String(255), nullable=False, index=True)
    contact_person = Column(String(200), default="")
    phone = Column(String(80), default="")
    email = Column(String(255), default="")
    website = Column(String(500), default="")
    address = Column(Text, default="")
    buyer_category = Column(String(150), default="Retail Store")
    source = Column(String(150), default="Bengaluru Prospect Database")
    contact_status = Column(String(150), default="")
    evidence_note = Column(Text, default="")
    suggested_approach = Column(Text, default="")
    priority = Column(String(10), default="B", index=True)  # A | B | C
    status = Column(String(60), default="New Lead", index=True)
    # Stages: New Lead | Contacted | Qualified | Meeting | Sample Sent | Quotation Sent | Negotiation | Converted | Lost
    assigned_to_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    estimated_order_value = Column(Numeric(12, 2), default=Decimal("0.00"))
    notes = Column(Text, default="")
    last_contacted_date = Column(Date, nullable=True)
    next_follow_up_date = Column(Date, nullable=True, index=True)
    converted_customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    activities = relationship("LeadActivity", back_populates="lead", cascade="all, delete-orphan")


class LeadActivity(Base):
    __tablename__ = "lead_activities"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    activity_type = Column(String(50), default="note")  # call | email | whatsapp | meeting | sample | quote | note | status_change
    summary = Column(String(255), nullable=False)
    details = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    lead = relationship("Lead", back_populates="activities")


class CRMTask(Base):
    __tablename__ = "crm_tasks"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True)
    assigned_to_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, default="")
    due_date = Column(Date, nullable=True, index=True)
    priority = Column(String(20), default="Medium")
    is_completed = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─────────────────────────────────────────────────────────────
# 5. SUPPLIERS, PURCHASING, PACKING & BATCH TRACEABILITY
# ─────────────────────────────────────────────────────────────

class Supplier(Base):
    __tablename__ = "suppliers"
    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, unique=True)
    supplier_type = Column(String(60), default="bulk_honey")  # bulk_honey | contract_packer | packaging | lab
    contact_person = Column(String(200), default="")
    phone = Column(String(80), default="")
    email = Column(String(255), default="")
    website = Column(String(255), default="")
    address = Column(Text, default="")
    gstin = Column(String(30), default="")
    fssai_licence = Column(String(60), default="")
    fssai_valid_until = Column(Date, nullable=True)
    payment_terms = Column(Text, default="")
    verification_status = Column(String(60), default="Pending Verification")  # Pending Verification | Verified | Rejected
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    documents = relationship("SupplierDocument", back_populates="supplier", cascade="all, delete-orphan")


class SupplierDocument(Base):
    __tablename__ = "supplier_documents"
    id = Column(Integer, primary_key=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False, index=True)
    doc_type = Column(String(80), nullable=False)  # FSSAI | COA | NOC | Agreement | Quotation | GST
    title = Column(String(255), nullable=False)
    file_url = Column(String(500), default="")
    expiry_date = Column(Date, nullable=True)
    status = Column(String(50), default="Pending")  # Pending | Verified | Expired
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    supplier = relationship("Supplier", back_populates="documents")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id = Column(Integer, primary_key=True)
    po_number = Column(String(50), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    status = Column(String(50), default="Draft")  # Draft | Approved | Ordered | Partially Received | Received | Cancelled
    order_date = Column(Date, nullable=True)
    expected_date = Column(Date, nullable=True)
    subtotal = Column(Numeric(12, 2), default=Decimal("0.00"))
    tax_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    freight_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    total_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    payment_status = Column(String(40), default="Unpaid")  # Unpaid | Advance Paid | Paid
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    items = relationship("PurchaseOrderItem", back_populates="purchase_order", cascade="all, delete-orphan")


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    id = Column(Integer, primary_key=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False)
    item_description = Column(String(255), nullable=False)
    variety = Column(String(100), default="")
    quantity_kg = Column(Numeric(12, 3), nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=False)
    line_total = Column(Numeric(12, 2), nullable=False)
    purchase_order = relationship("PurchaseOrder", back_populates="items")


class RawMaterialLot(Base):
    __tablename__ = "raw_material_lots"
    id = Column(Integer, primary_key=True)
    lot_code = Column(String(80), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id", ondelete="SET NULL"), nullable=True)
    variety = Column(String(100), nullable=False)
    processing_type = Column(String(100), default="Unheated filtered (to confirm)")
    harvest_region = Column(String(200), default="")
    received_date = Column(Date, nullable=True)
    quantity_received_kg = Column(Numeric(12, 3), nullable=False)
    quantity_available_kg = Column(Numeric(12, 3), nullable=False)
    coa_reference = Column(String(120), default="")
    lab_name = Column(String(200), default="")
    moisture_pct = Column(Numeric(5, 2), nullable=True)
    hmf_value = Column(Numeric(8, 2), nullable=True)
    qc_status = Column(String(50), default="Pending QC")  # Pending QC | Approved | Rejected
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class PackingOrder(Base):
    __tablename__ = "packing_orders"
    id = Column(Integer, primary_key=True)
    order_code = Column(String(60), unique=True, nullable=False, index=True)
    raw_lot_id = Column(Integer, ForeignKey("raw_material_lots.id", ondelete="RESTRICT"), nullable=False)
    packer_supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False)
    raw_quantity_kg = Column(Numeric(12, 3), nullable=False)
    planned_units = Column(Integer, nullable=False)
    actual_units = Column(Integer, default=0)
    rejected_units = Column(Integer, default=0)
    packaging_material_batch = Column(String(100), default="")
    packing_date = Column(Date, nullable=True)
    status = Column(String(50), default="Planned")  # Planned | In Packing | QC Pending | Approved | Completed | Rejected
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class FinishedBatch(Base):
    __tablename__ = "finished_batches"
    id = Column(Integer, primary_key=True)
    batch_number = Column(String(80), unique=True, nullable=False, index=True)
    raw_lot_id = Column(Integer, ForeignKey("raw_material_lots.id", ondelete="RESTRICT"), nullable=False)
    packing_order_id = Column(Integer, ForeignKey("packing_orders.id", ondelete="SET NULL"), nullable=True)
    variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False)
    packing_date = Column(Date, nullable=True)
    best_before_date = Column(Date, nullable=True)
    units_produced = Column(Integer, nullable=False)
    units_rejected = Column(Integer, default=0)
    retain_sample_ref = Column(String(100), default="")
    qc_status = Column(String(50), default="Pending Approval")  # Pending Approval | Approved | Hold | Recalled
    approved_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─────────────────────────────────────────────────────────────
# 6. INVENTORY & MOVEMENTS
# ─────────────────────────────────────────────────────────────

class Inventory(Base):
    __tablename__ = "inventory"
    id = Column(Integer, primary_key=True)
    variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("finished_batches.id", ondelete="SET NULL"), nullable=True)
    warehouse_location = Column(String(120), default="Bengaluru Main")
    qty_available = Column(Integer, default=0, nullable=False)
    qty_reserved = Column(Integer, default=0, nullable=False)
    qty_dispatched = Column(Integer, default=0, nullable=False)
    qty_damaged = Column(Integer, default=0, nullable=False)
    unit_cost = Column(Numeric(12, 2), default=Decimal("0.00"))
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    id = Column(Integer, primary_key=True)
    inventory_id = Column(Integer, ForeignKey("inventory.id", ondelete="CASCADE"), nullable=False, index=True)
    variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="CASCADE"), nullable=False)
    movement_type = Column(String(40), nullable=False)  # stock_in | stock_out | reserve | release | dispatch | adjustment | damage | return
    quantity = Column(Integer, nullable=False)  # positive for in, negative for out
    reference_type = Column(String(50), default="")  # order | batch | manual | return
    reference_id = Column(String(80), default="")
    notes = Column(Text, default="")
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─────────────────────────────────────────────────────────────
# 7. E-COMMERCE: CARTS, COUPONS, ORDERS, PAYMENTS, SHIPMENTS
# ─────────────────────────────────────────────────────────────

class Coupon(Base):
    __tablename__ = "coupons"
    id = Column(Integer, primary_key=True)
    code = Column(String(50), unique=True, nullable=False, index=True)
    description = Column(String(255), default="")
    discount_type = Column(String(20), default="percent")  # percent | flat
    discount_value = Column(Numeric(12, 2), nullable=False)
    min_order_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    max_discount = Column(Numeric(12, 2), nullable=True)
    usage_limit = Column(Integer, nullable=True)
    times_used = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    valid_until = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True)
    order_number = Column(String(50), unique=True, nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True, index=True)
    channel = Column(String(40), default="website")  # website | b2b | whatsapp | manual
    status = Column(String(40), default="Pending", index=True)
    # Pending | Payment Pending | Confirmed | Processing | Packed | Shipped | Delivered | Cancelled | Returned | Refunded
    payment_status = Column(String(40), default="Unpaid", index=True)  # Unpaid | Paid | Partially Paid | Refunded | Failed
    payment_method = Column(String(40), default="razorpay")  # razorpay | upi | card | netbanking | cod
    customer_name = Column(String(200), nullable=False)
    customer_email = Column(String(255), default="")
    customer_phone = Column(String(40), nullable=False)
    customer_gstin = Column(String(30), default="")
    shipping_address = Column(Text, nullable=False)
    billing_address = Column(Text, default="")
    city = Column(String(100), default="Bengaluru")
    state = Column(String(100), default="Karnataka")
    pin_code = Column(String(20), default="")
    coupon_code = Column(String(50), default="")
    subtotal = Column(Numeric(12, 2), nullable=False)
    discount_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    taxable_amount = Column(Numeric(12, 2), nullable=False)
    cgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    sgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    igst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    tax_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    shipping_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    grand_total = Column(Numeric(12, 2), nullable=False)
    is_gst_applied = Column(Boolean, default=False)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    items = relationship("OrderItem", back_populates="order", cascade="all, delete-orphan")
    payments = relationship("Payment", back_populates="order", cascade="all, delete-orphan")
    shipments = relationship("Shipment", back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    variant_id = Column(Integer, ForeignKey("product_variants.id", ondelete="RESTRICT"), nullable=False)
    batch_id = Column(Integer, ForeignKey("finished_batches.id", ondelete="SET NULL"), nullable=True)
    product_name = Column(String(200), nullable=False)
    variant_label = Column(String(60), nullable=False)
    sku = Column(String(80), nullable=False)
    hsn_code = Column(String(20), default="")
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=False)
    discount_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    gst_rate = Column(Numeric(5, 2), default=Decimal("0.00"))
    line_total = Column(Numeric(12, 2), nullable=False)
    order = relationship("Order", back_populates="items")


class Payment(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(40), default="razorpay_sandbox")
    provider_order_id = Column(String(120), default="", index=True)
    provider_payment_id = Column(String(120), default="", index=True)
    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(10), default="INR")
    method = Column(String(40), default="upi")
    status = Column(String(40), default="created")  # created | authorized | captured | verified | failed | refunded
    verified_via_webhook = Column(Boolean, default=False)
    raw_payload_json = Column(Text, default="{}")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    order = relationship("Order", back_populates="payments")


class Shipment(Base):
    __tablename__ = "shipments"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    courier_name = Column(String(120), default="Pending assignment")
    tracking_number = Column(String(120), default="")
    tracking_url = Column(String(500), default="")
    status = Column(String(50), default="Pending")  # Pending | Packed | Dispatched | In Transit | Delivered | Returned
    shipped_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
    notes = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    order = relationship("Order", back_populates="shipments")


# ─────────────────────────────────────────────────────────────
# 8. BILLING: INVOICES, CREDIT NOTES, REFUNDS
# ─────────────────────────────────────────────────────────────

class Invoice(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True)
    invoice_number = Column(String(60), unique=True, nullable=False, index=True)
    invoice_type = Column(String(30), default="invoice")  # draft | proforma | invoice | tax_invoice
    financial_year = Column(String(20), default="2026-27")
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    issue_date = Column(Date, nullable=False)
    due_date = Column(Date, nullable=True)
    seller_name = Column(String(255), default="MALKH (Legal entity to be finalized)")
    seller_address = Column(Text, default="Bengaluru, Karnataka, India")
    seller_gstin = Column(String(30), default="")
    seller_state = Column(String(100), default="Karnataka")
    is_gst_registered = Column(Boolean, default=False)
    customer_name = Column(String(200), nullable=False)
    customer_address = Column(Text, default="")
    customer_state = Column(String(100), default="Karnataka")
    customer_gstin = Column(String(30), default="")
    subtotal = Column(Numeric(12, 2), nullable=False)
    discount_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    taxable_amount = Column(Numeric(12, 2), nullable=False)
    cgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    sgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    igst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    shipping_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    grand_total = Column(Numeric(12, 2), nullable=False)
    amount_in_words = Column(String(500), default="")
    status = Column(String(40), default="Issued")  # Draft | Issued | Paid | Partially Paid | Cancelled
    terms = Column(Text, default="Thank you for choosing MALKH. Goods once opened cannot be returned for food safety reasons.")
    created_at = Column(DateTime(timezone=True), default=utcnow)

    items = relationship("InvoiceItem", back_populates="invoice", cascade="all, delete-orphan")


class InvoiceItem(Base):
    __tablename__ = "invoice_items"
    id = Column(Integer, primary_key=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False)
    description = Column(String(255), nullable=False)
    hsn_code = Column(String(20), default="")
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Numeric(12, 2), nullable=False)
    discount_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    taxable_value = Column(Numeric(12, 2), nullable=False)
    gst_rate = Column(Numeric(5, 2), default=Decimal("0.00"))
    cgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    sgst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    igst_amount = Column(Numeric(12, 2), default=Decimal("0.00"))
    line_total = Column(Numeric(12, 2), nullable=False)
    invoice = relationship("Invoice", back_populates="items")


class CreditNote(Base):
    __tablename__ = "credit_notes"
    id = Column(Integer, primary_key=True)
    note_number = Column(String(60), unique=True, nullable=False)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="RESTRICT"), nullable=False)
    note_type = Column(String(20), default="credit")  # credit | debit
    reason = Column(Text, default="")
    amount = Column(Numeric(12, 2), nullable=False)
    issue_date = Column(Date, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Refund(Base):
    __tablename__ = "refunds"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False)
    payment_id = Column(Integer, ForeignKey("payments.id", ondelete="SET NULL"), nullable=True)
    amount = Column(Numeric(12, 2), nullable=False)
    reason = Column(Text, default="")
    status = Column(String(40), default="Requested")  # Requested | Approved | Processed | Rejected
    created_at = Column(DateTime(timezone=True), default=utcnow)


# ─────────────────────────────────────────────────────────────
# 9. WHATSAPP BUSINESS CLOUD API
# ─────────────────────────────────────────────────────────────

class WhatsAppContact(Base):
    __tablename__ = "whatsapp_contacts"
    id = Column(Integer, primary_key=True)
    phone = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(200), default="")
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True)
    assigned_to_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    opt_in = Column(Boolean, default=True)
    status = Column(String(40), default="Open")  # Open | Pending | Resolved
    internal_notes = Column(Text, default="")
    last_message_at = Column(DateTime(timezone=True), default=utcnow)


class WhatsAppMessage(Base):
    __tablename__ = "whatsapp_messages"
    id = Column(Integer, primary_key=True)
    contact_id = Column(Integer, ForeignKey("whatsapp_contacts.id", ondelete="CASCADE"), nullable=False, index=True)
    direction = Column(String(20), nullable=False)  # outbound | inbound
    template_name = Column(String(120), default="")
    body = Column(Text, nullable=False)
    provider_message_id = Column(String(160), default="")
    status = Column(String(40), default="sandbox_queued")  # sandbox_queued | sent | delivered | read | failed
    error_message = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class WhatsAppTemplate(Base):
    __tablename__ = "whatsapp_templates"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), unique=True, nullable=False)
    category = Column(String(50), default="UTILITY")  # UTILITY | MARKETING | AUTHENTICATION
    language = Column(String(20), default="en")
    body_text = Column(Text, nullable=False)
    approval_status = Column(String(40), default="Draft")  # Draft | Pending Meta Approval | Approved | Rejected
    is_active = Column(Boolean, default=True)


# ─────────────────────────────────────────────────────────────
# 10. SUPPORT, NOTIFICATIONS, NEWSLETTER, SETTINGS, AUDIT
# ─────────────────────────────────────────────────────────────

class SupportTicket(Base):
    __tablename__ = "support_tickets"
    id = Column(Integer, primary_key=True)
    ticket_number = Column(String(40), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    customer_name = Column(String(200), nullable=False)
    customer_email = Column(String(255), default="")
    subject = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    priority = Column(String(20), default="Medium")  # Low | Medium | High | Urgent
    status = Column(String(40), default="Open")  # Open | In Progress | Waiting Customer | Resolved | Closed
    assigned_to_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    internal_notes = Column(Text, default="")
    resolution = Column(Text, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    event_type = Column(String(60), default="info")
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class NewsletterSubscriber(Base):
    __tablename__ = "newsletter_subscribers"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class ContactMessage(Base):
    __tablename__ = "contact_messages"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    email = Column(String(255), default="")
    phone = Column(String(40), default="")
    subject = Column(String(255), default="General Enquiry")
    message = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class BusinessSetting(Base):
    __tablename__ = "business_settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(100), unique=True, nullable=False, index=True)
    value = Column(Text, default="")
    category = Column(String(50), default="general")
    description = Column(String(255), default="")
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    user_email = Column(String(255), default="system")
    action = Column(String(100), nullable=False, index=True)
    entity_type = Column(String(100), nullable=False, index=True)
    entity_id = Column(String(80), nullable=True)
    details_json = Column(Text, default="{}")
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)


# ─────────────────────────────────────────────────────────────
# 11. FIRST-PARTY WEBSITE & PRODUCT SCROLL ANALYTICS
# ─────────────────────────────────────────────────────────────

class SiteEvent(Base):
    __tablename__ = "site_events"
    id = Column(Integer, primary_key=True)
    visitor_id = Column(String(80), nullable=False, index=True)
    session_id = Column(String(80), default="")
    event_type = Column(String(50), nullable=False, index=True)  # page_view | product_view | product_scroll | add_to_cart | checkout_start
    page_path = Column(String(255), default="/", index=True)
    product_slug = Column(String(100), default="", index=True)
    product_name = Column(String(200), default="")
    scroll_depth = Column(Integer, default=0)  # 0, 25, 50, 75, 100
    referrer = Column(String(500), default="")
    device_type = Column(String(30), default="desktop")  # mobile | tablet | desktop
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)

