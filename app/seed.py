"""Idempotent database seed script for MALKH platform.
Seeds:
- 9 RBAC roles + customer role and granular permissions
- Default admin & staff demo users
- Categories, 4 honey products (Multi-flora, Acacia, Forest, Small Bee) with 250g/500g/1kg variants
- Initial inventory & Shreevarni Export supplier record (marked Pending Verification)
- Sample raw material lot, contract packing order, finished batch with traceability
- All 79 real Bengaluru B2B prospects from MALKH_Bengaluru_Prospect_Database_Updated.csv
- WhatsApp message templates, coupons, and configurable business settings (GST defaulted to NOT registered)
"""
import csv
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    BusinessSetting,
    Category,
    Coupon,
    Customer,
    FinishedBatch,
    Inventory,
    InventoryMovement,
    Lead,
    PackingOrder,
    Permission,
    Product,
    ProductVariant,
    RawMaterialLot,
    Role,
    Supplier,
    SupplierDocument,
    User,
    WhatsAppTemplate,
)
from app.security import ROLES_PERMISSIONS, hash_password

settings = get_settings()

ROLE_NAMES = {
    "super_admin": ("Super Admin", "Full platform access across all modules and settings."),
    "business_owner": ("Business Owner", "Full business, financial, CRM and operations visibility."),
    "sales_manager": ("Sales Manager", "Manage CRM leads, B2B accounts, pipeline, WhatsApp and orders."),
    "crm_executive": ("CRM Executive", "Work assigned leads, follow-ups, notes and WhatsApp inbox."),
    "accountant": ("Accountant", "Manage invoices, credit notes, payments and GST-aware reports."),
    "inventory_manager": ("Inventory Manager", "Manage stock, suppliers, purchase orders and batches."),
    "packing_ops_manager": ("Packing / Operations Manager", "Manage contract packing orders, QC and finished batches."),
    "customer_support": ("Customer Support", "Handle tickets, order inquiries and customer communication."),
    "warehouse_staff": ("Warehouse Staff", "Update physical stock counts, pack and dispatch orders."),
    "customer": ("Customer", "Storefront shopper with access to personal account and orders."),
}

DEFAULT_SETTINGS = [
    ("brand_name", "MALKH", "general", "Public brand name"),
    ("legal_business_name", "MALKH (Legal entity to be finalised)", "general", "Registered legal entity name for invoices"),
    ("domain", "https://malkh.me", "general", "Primary website domain"),
    ("registered_address", "Bengaluru, Karnataka, India (confirm residential/business address permissions)", "general", "Registered office address"),
    ("business_state", "Karnataka", "tax", "Origin state used to determine intra-state vs inter-state GST"),
    ("is_gst_registered", "false", "tax", "Keep FALSE until GST registration is actually completed"),
    ("gstin", "", "tax", "Enter verified GSTIN only after registration"),
    ("default_hsn_honey", "0409", "tax", "Admin-configurable HSN code for natural honey (confirm with CA)"),
    ("default_gst_rate", "5.00", "tax", "Default GST rate % (only applied if is_gst_registered=true)"),
    ("fssai_licence", "", "compliance", "Enter verified MALKH FSSAI/FoSCoS licence number once issued"),
    ("legal_metrology_info", "", "compliance", "Enter Legal Metrology Rule 27 details once confirmed"),
    ("invoice_prefix", "MALKH/2026-27/", "billing", "Sequential invoice prefix"),
    ("financial_year", "2026-27", "billing", "Active financial year"),
    ("support_email", "hello@malkh.me", "contact", "Business support mailbox (create at domain host)"),
    ("support_phone", "", "contact", "Public customer care phone number"),
    ("whatsapp_business_number", "", "whatsapp", "Connected WhatsApp Business number"),
    ("cod_enabled", "true", "commerce", "Allow Cash on Delivery at checkout"),
    ("free_shipping_threshold", "799", "commerce", "Free shipping threshold in INR"),
    ("flat_shipping_fee", "60", "commerce", "Standard shipping fee below threshold in INR"),
    ("checkout_notice", "Planning & pilot launch build: confirm live licences, final pricing and payment gateway before accepting commercial orders.", "general", "Banner notice on storefront"),
]

WHATSAPP_TEMPLATES = [
    ("welcome_message", "UTILITY", "Hello {{1}}, welcome to MALKH Honey! We're based in Bengaluru. Reply to this message for product details or B2B enquiries."),
    ("new_order", "UTILITY", "Thank you for your MALKH order {{1}}! Total: INR {{2}}. We will notify you once it is confirmed and packed."),
    ("payment_received", "UTILITY", "Payment received for MALKH order {{1}} (INR {{2}}). Thank you!"),
    ("order_packed", "UTILITY", "Your MALKH order {{1}} has been packed and is ready for dispatch."),
    ("order_shipped", "UTILITY", "Your MALKH order {{1}} has been shipped via {{2}}. Tracking ID: {{3}}."),
    ("order_delivered", "UTILITY", "Your MALKH order {{1}} has been delivered. Enjoy your honey! Reply here if you need any help."),
    ("invoice_generated", "UTILITY", "Invoice {{1}} for your MALKH order is ready. Amount: INR {{2}}."),
    ("payment_reminder", "UTILITY", "Gentle reminder: Payment for MALKH invoice {{1}} (INR {{2}}) is pending."),
    ("b2b_enquiry", "UTILITY", "Hello {{1}}, thank you for connecting with MALKH for wholesale/retail honey supply. We'd be glad to share our price list and batch details."),
    ("follow_up", "UTILITY", "Hello {{1}}, following up on our recent conversation about MALKH honey for your store. Would you like us to arrange a sample or quotation?"),
    ("promotional_offer", "MARKETING", "Hello {{1}}, explore MALKH Multi-flora, Forest & Acacia honey in 250g, 500g & 1kg jars. Reply STOP to opt out."),
]


def run_seed(db: Session) -> dict:
    summary = {"roles": 0, "users": 0, "products": 0, "leads_imported": 0, "suppliers": 0}

    # 1. Roles & permissions
    for code, (name, desc) in ROLE_NAMES.items():
        if not db.query(Role).filter(Role.code == code).first():
            db.add(Role(code=code, name=name, description=desc))
            summary["roles"] += 1
    db.flush()
    for code in ROLE_NAMES:
        for perm in ROLES_PERMISSIONS.get(code, []):
            if not db.query(Permission).filter(Permission.role_code == code, Permission.permission_code == perm).first():
                db.add(Permission(role_code=code, permission_code=perm))
    db.flush()

    # 2. Users (admin + sample staff roles + demo customer)
    demo_users = [
        (settings.ADMIN_EMAIL, "MALKH Admin", "+91 90000 00000", settings.ADMIN_PASSWORD, "super_admin"),
        ("sales@malkh.me", "Sales Manager (Demo)", "+91 90000 00001", "Malkh@Sales2026!", "sales_manager"),
        ("accounts@malkh.me", "Accountant (Demo)", "+91 90000 00002", "Malkh@Acct2026!", "accountant"),
        ("ops@malkh.me", "Operations Manager (Demo)", "+91 90000 00003", "Malkh@Ops2026!", "packing_ops_manager"),
        ("customer@malkh.me", "Demo Customer", "+91 98000 00000", "Malkh@Cust2026!", "customer"),
    ]
    for email, name, phone, pwd, role in demo_users:
        if not db.query(User).filter(User.email == email).first():
            db.add(User(email=email, full_name=name, phone=phone, password_hash=hash_password(pwd), role_code=role, is_active=True))
            summary["users"] += 1
    db.flush()

    # 3. Settings
    for key, value, category, description in DEFAULT_SETTINGS:
        if not db.query(BusinessSetting).filter(BusinessSetting.key == key).first():
            db.add(BusinessSetting(key=key, value=value, category=category, description=description))
    db.flush()

    # 4. Category & products (using existing rendered MALKH jar assets)
    cat = db.query(Category).filter(Category.slug == "honey").first()
    if not cat:
        cat = Category(slug="honey", name="Honey Collection", description="MALKH retail & B2B honey varieties in 250 g, 500 g and 1 kg jars.", sort_order=1)
        db.add(cat)
        db.flush()

    products_data = [
        {
            "slug": "multiflora",
            "name": "Multi-flora Honey",
            "variety": "Multi-flora",
            "tag": "Everyday favourite",
            "short": "A rounded, versatile honey suited to toast, curd, tea and everyday kitchen use.",
            "long": "Multi-flora honey comes from nectar gathered across varied blossom sources. Colour, aroma and taste can naturally vary from batch to batch depending on the season. Final floral/source declarations will be tied to each approved batch COA.",
            "origin": "Bulk sourcing proposed via Shreevarni Export, Gujarat (batch-specific origin to be verified per lot).",
            "image": "/assets/jar-multiflora.webp",
            "featured": True,
            "bestseller": True,
            "sort": 1,
        },
        {
            "slug": "forest",
            "name": "Forest Honey",
            "variety": "Forest",
            "tag": "Deep and bold",
            "short": "Darker amber colour with a fuller, richer taste profile for cheese, rotis and glazes.",
            "long": "Forest honey typically displays a darker amber shade and fuller flavour compared with lighter floral honeys. Its exact profile varies by season and forage around the hives. Verified batch traceability and testing will accompany commercial lots.",
            "origin": "Bulk sourcing proposed via Shreevarni Export, Gujarat (batch-specific forest declaration pending COA).",
            "image": "/assets/jar-forest.webp",
            "featured": True,
            "bestseller": True,
            "sort": 2,
        },
        {
            "slug": "acacia",
            "name": "Acacia Honey",
            "variety": "Acacia",
            "tag": "Light and mild",
            "short": "Pale golden and delicate — suited when you prefer gentle sweetness without a strong flavour.",
            "long": "Acacia honey is recognised for its lighter colour and milder sweetness, pairing well with warm tea, fresh fruit, yoghurt and light dressings. Each commercial batch will be documented with lot-specific COA details.",
            "origin": "Bulk sourcing proposed via Shreevarni Export, Gujarat (batch-specific floral evidence pending COA).",
            "image": "/assets/jar-acacia.webp",
            "featured": True,
            "bestseller": True,
            "sort": 3,
        },
        {
            "slug": "smallbee",
            "name": "Small Bee Honey",
            "variety": "Small Bee",
            "tag": "Optional range",
            "short": "Honey from smaller honey bee species with a darker amber hue (proposed future addition).",
            "long": "Small bee honey is gathered by smaller honey bee species. Availability, pricing and batch-level traceability are evaluated separately before commercial release.",
            "origin": "Listed in supplier brochure; subject to sample testing, MOQ and traceability confirmation.",
            "image": "/assets/jar-smallbee.webp",
            "featured": False,
            "bestseller": False,
            "sort": 4,
        },
    ]

    variants_spec = [
        (250, "250 g", Decimal("199.00"), Decimal("199.00"), Decimal("149.00"), 24, 15),
        (500, "500 g", Decimal("349.00"), Decimal("349.00"), Decimal("262.00"), 18, 12),
        (1000, "1 kg", Decimal("599.00"), Decimal("599.00"), Decimal("449.00"), 12, 10),
    ]

    created_variants: dict[str, ProductVariant] = {}
    for pdata in products_data:
        prod = db.query(Product).filter(Product.slug == pdata["slug"]).first()
        if not prod:
            prod = Product(
                slug=pdata["slug"],
                name=pdata["name"],
                variety=pdata["variety"],
                tag=pdata["tag"],
                category_id=cat.id,
                short_description=pdata["short"],
                long_description=pdata["long"],
                origin_info=pdata["origin"],
                hsn_code="0409",
                gst_rate=Decimal("5.00"),
                is_featured=pdata["featured"],
                is_bestseller=pdata["bestseller"],
                image_url=pdata["image"],
                sort_order=pdata["sort"],
            )
            db.add(prod)
            db.flush()
            summary["products"] += 1

        for grams, label, mrp, sell, b2b, moq, reorder in variants_spec:
            sku = f"MLK-{pdata['slug'][:3].upper()}-{grams}"
            var = db.query(ProductVariant).filter(ProductVariant.sku == sku).first()
            if not var:
                var = ProductVariant(
                    product_id=prod.id,
                    sku=sku,
                    size_grams=grams,
                    label=label,
                    mrp=mrp,
                    selling_price=sell,
                    b2b_price=b2b,
                    moq_b2b=moq,
                    reorder_threshold=reorder,
                )
                db.add(var)
                db.flush()
                # Demo pilot stock so storefront checkout works immediately in sandbox
                demo_qty = 40 if pdata["slug"] != "smallbee" else 10
                inv = Inventory(
                    variant_id=var.id,
                    warehouse_location="Bengaluru Main (Pilot)",
                    qty_available=demo_qty,
                    unit_cost=Decimal("105.00") if grams == 250 else Decimal("185.00") if grams == 500 else Decimal("331.00"),
                )
                db.add(inv)
                db.flush()
                db.add(InventoryMovement(
                    inventory_id=inv.id,
                    variant_id=var.id,
                    movement_type="stock_in",
                    quantity=demo_qty,
                    reference_type="seed",
                    reference_id="PILOT-INIT",
                    notes="Illustrative pilot inventory loaded for platform testing.",
                ))
            created_variants[sku] = var
    db.flush()

    # 5. Supplier: Shreevarni Export (from uploaded supplier brochure)
    shreevarni = db.query(Supplier).filter(Supplier.name == "Shreevarni Export").first()
    if not shreevarni:
        shreevarni = Supplier(
            name="Shreevarni Export",
            supplier_type="bulk_honey",
            contact_person="Sales / Export Desk",
            phone="+91 97146 42869",
            email="contact@shreevarniexport.com",
            website="https://shreevarniexport.com",
            address="216, Varni Plaza, Sudama Chowk, Mota Varachha, Surat, Gujarat – 394101",
            payment_terms="Brochure states 100% advance payment prior to dispatch. Negotiate sample/first-lot terms & signed proforma invoice.",
            verification_status="Pending Verification",
            notes="Information extracted from Honey Shreevarni Export.pdf brochure. Request FSSAI licence, batch-specific COA, private-label NOC, GSTIN and freight quotes before ordering.",
        )
        db.add(shreevarni)
        db.flush()
        summary["suppliers"] += 1

        for doc_type, title, status_val in [
            ("FSSAI", "Shreevarni Current FSSAI Licence (scope check)", "Pending"),
            ("COA", "Batch-specific COA (NABL / FSSAI-notified lab)", "Pending"),
            ("NOC", "Private-label & Third-party Repacking NOC", "Pending"),
            ("Quotation", "Written Quotation (Multi-flora, Forest, Acacia + freight)", "Pending"),
        ]:
            db.add(SupplierDocument(supplier_id=shreevarni.id, doc_type=doc_type, title=title, status=status_val))

    packer = db.query(Supplier).filter(Supplier.name == "TBD Contract Packer (Shortlist)").first()
    if not packer:
        packer = Supplier(
            name="TBD Contract Packer (Shortlist)",
            supplier_type="contract_packer",
            address="Bengaluru / Karnataka (shortlist 2–3 licensed packers)",
            verification_status="Pending Verification",
            notes="Placeholder record. Shortlist FSSAI-licensed honey packers who accept customer-supplied bulk honey and support FoSCoS Relabeller linkage.",
        )
        db.add(packer)
        db.flush()

    # Sample raw lot, packing order & finished batch for traceability demo
    lot = db.query(RawMaterialLot).filter(RawMaterialLot.lot_code == "SR-MF-LOT-DEMO-01").first()
    if not lot and shreevarni:
        lot = RawMaterialLot(
            lot_code="SR-MF-LOT-DEMO-01",
            supplier_id=shreevarni.id,
            variety="Multi-flora",
            processing_type="Unheated filtered (demo record)",
            harvest_region="Gujarat / Western India (to be verified)",
            received_date=date.today() - timedelta(days=10),
            quantity_received_kg=Decimal("50.000"),
            quantity_available_kg=Decimal("30.000"),
            coa_reference="COA-DEMO-PENDING",
            qc_status="Pending QC",
            notes="Sample traceability record demonstrating Lot -> Packing Order -> Finished Batch linkage.",
        )
        db.add(lot)
        db.flush()
        target_var = created_variants.get("MLK-MUL-500")
        if target_var:
            po = PackingOrder(
                order_code="PO-PACK-DEMO-01",
                raw_lot_id=lot.id,
                packer_supplier_id=packer.id if packer else None,
                variant_id=target_var.id,
                raw_quantity_kg=Decimal("20.000"),
                planned_units=40,
                actual_units=40,
                packaging_material_batch="JAR-GLASS-500G-DEMO",
                packing_date=date.today() - timedelta(days=5),
                status="QC Pending",
                notes="Illustrative pilot packing order.",
            )
            db.add(po)
            db.flush()
            db.add(FinishedBatch(
                batch_number="MLK-2612-MF500-001",
                raw_lot_id=lot.id,
                packing_order_id=po.id,
                variant_id=target_var.id,
                packing_date=date.today() - timedelta(days=5),
                best_before_date=date.today() + timedelta(days=540),
                units_produced=40,
                retain_sample_ref="RET-MF500-001",
                qc_status="Pending Approval",
                notes="Demo batch linked back to raw lot SR-MF-LOT-DEMO-01.",
            ))

    # 6. Import all 79 real Bengaluru B2B prospects from CSV
    seed_parents = Path(__file__).resolve().parents
    csv_candidates = [
        seed_parents[1] / "seed_data" / "MALKH_Bengaluru_Prospect_Database_Updated.csv",
        Path(settings.SEED_PROSPECTS_CSV),
        Path("MALKH_Bengaluru_Prospect_Database_Updated.csv"),
    ]
    if len(seed_parents) > 3:
        csv_candidates.append(seed_parents[3] / "MALKH_Bengaluru_Prospect_Database_Updated.csv")
    csv_path = next((p for p in csv_candidates if p.exists()), None)
    if csv_path and db.query(Lead).count() == 0:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                lid = (row.get("ID") or "").strip()
                bname = (row.get("Business name") or "").strip()
                if not bname:
                    continue
                code = f"LEAD-{int(lid):03d}" if lid.isdigit() else f"LEAD-{bname[:6].upper()}"
                if db.query(Lead).filter(Lead.lead_code == code).first():
                    continue
                priority = (row.get("Priority") or "B").strip().upper()[:1]
                est_val = Decimal("15000.00") if priority == "A" else Decimal("10000.00") if priority == "B" else Decimal("5000.00")
                raw_status = (row.get("CRM status") or "").strip()
                mapped_status = "New Lead" if raw_status.lower() in ("", "not contacted") else raw_status
                db.add(Lead(
                    lead_code=code,
                    business_name=bname,
                    buyer_category=(row.get("Buyer type") or "Retail Store").strip()[:150],
                    address=(row.get("Address") or "").strip(),
                    phone=(row.get("Public phone") or "").strip()[:80],
                    email=(row.get("Public email") or "").strip()[:255],
                    website=(row.get("Website") or "").strip()[:500],
                    contact_status=(row.get("Contact status") or "").strip()[:150],
                    evidence_note=(row.get("Evidence / source note") or "").strip(),
                    suggested_approach=(row.get("Suggested approach") or "").strip(),
                    priority=priority if priority in ("A", "B", "C") else "B",
                    status=mapped_status,
                    source="Bengaluru Prospect Database (CSV)",
                    estimated_order_value=est_val,
                    notes=(row.get("Outcome / notes") or "").strip(),
                ))
                summary["leads_imported"] += 1

    # 7. Coupons
    if not db.query(Coupon).filter(Coupon.code == "WELCOME10").first():
        db.add(Coupon(
            code="WELCOME10",
            description="10% off your first MALKH order (demo coupon)",
            discount_type="percent",
            discount_value=Decimal("10.00"),
            min_order_amount=Decimal("299.00"),
            max_discount=Decimal("150.00"),
            is_active=True,
        ))
    if not db.query(Coupon).filter(Coupon.code == "FLAT50").first():
        db.add(Coupon(
            code="FLAT50",
            description="Flat ₹50 off orders above ₹499 (demo coupon)",
            discount_type="flat",
            discount_value=Decimal("50.00"),
            min_order_amount=Decimal("499.00"),
            is_active=True,
        ))

    # 8. WhatsApp Templates
    for name, cat_name, body_text in WHATSAPP_TEMPLATES:
        if not db.query(WhatsAppTemplate).filter(WhatsAppTemplate.name == name).first():
            db.add(WhatsAppTemplate(
                name=name,
                category=cat_name,
                language="en",
                body_text=body_text,
                approval_status="Draft",
                is_active=True,
            ))

    # 9. Demo customer profile linked to customer@malkh.me
    cust_user = db.query(User).filter(User.email == "customer@malkh.me").first()
    if cust_user and not db.query(Customer).filter(Customer.email == "customer@malkh.me").first():
        db.add(Customer(
            user_id=cust_user.id,
            customer_code="CUST-0001",
            full_name="Demo Customer",
            customer_type="b2c",
            email="customer@malkh.me",
            phone="+91 98000 00000",
            city="Bengaluru",
            state="Karnataka",
        ))

    db.commit()
    return summary
