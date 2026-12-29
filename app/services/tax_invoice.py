from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from sqlalchemy.orm import Session

from app.models import BusinessSetting, Invoice, InvoiceItem, Order


def D(val) -> Decimal:
    return Decimal(str(val or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def get_setting(db: Session, key: str, default: str = "") -> str:
    row = db.query(BusinessSetting).filter(BusinessSetting.key == key).first()
    return row.value if row and row.value is not None else default


def amount_to_words_inr(amount: Decimal) -> str:
    ones = [
        "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
        "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
        "Seventeen", "Eighteen", "Nineteen",
    ]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]

    def two_digits(n: int) -> str:
        if n < 20:
            return ones[n]
        return tens[n // 10] + (" " + ones[n % 10] if n % 10 else "")

    def three_digits(n: int) -> str:
        if n >= 100:
            return ones[n // 100] + " Hundred" + (" " + two_digits(n % 100) if n % 100 else "")
        return two_digits(n)

    def convert_int(n: int) -> str:
        if n == 0:
            return "Zero"
        parts = []
        crore = n // 10_000_000
        n %= 10_000_000
        lakh = n // 100_000
        n %= 100_000
        thousand = n // 1_000
        n %= 1_000
        if crore:
            parts.append(two_digits(crore) + " Crore")
        if lakh:
            parts.append(two_digits(lakh) + " Lakh")
        if thousand:
            parts.append(two_digits(thousand) + " Thousand")
        if n:
            parts.append(three_digits(n))
        return " ".join(parts)

    total = D(amount)
    rupees = int(total)
    paise = int((total - rupees) * 100)
    text = f"Indian Rupees {convert_int(rupees)}"
    if paise:
        text += f" and {two_digits(paise)} Paise"
    return text + " Only"


def calculate_gst_breakdown(
    taxable_amount: Decimal,
    gst_rate: Decimal,
    seller_state: str,
    customer_state: str,
    is_gst_registered: bool,
) -> dict[str, Decimal]:
    if not is_gst_registered or gst_rate <= Decimal("0.00"):
        return {
            "cgst": Decimal("0.00"),
            "sgst": Decimal("0.00"),
            "igst": Decimal("0.00"),
            "total_tax": Decimal("0.00"),
        }
    total_tax = (taxable_amount * gst_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if (seller_state or "").strip().lower() == (customer_state or "").strip().lower():
        half = (total_tax / Decimal("2")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        other_half = total_tax - half
        return {"cgst": half, "sgst": other_half, "igst": Decimal("0.00"), "total_tax": total_tax}
    return {"cgst": Decimal("0.00"), "sgst": Decimal("0.00"), "igst": total_tax, "total_tax": total_tax}


def next_invoice_number(db: Session, prefix_override: str | None = None) -> str:
    prefix = prefix_override or get_setting(db, "invoice_prefix", "MALKH/2026-27/")
    count = db.query(Invoice).filter(Invoice.invoice_number.like(f"{prefix}%")).count()
    seq = count + 1
    while db.query(Invoice).filter(Invoice.invoice_number == f"{prefix}{seq:04d}").first():
        seq += 1
    return f"{prefix}{seq:04d}"


def generate_invoice_from_order(db: Session, order: Order, invoice_type: str = "invoice") -> Invoice:
    existing = db.query(Invoice).filter(Invoice.order_id == order.id, Invoice.status != "Cancelled").first()
    if existing:
        return existing

    is_gst_reg = get_setting(db, "is_gst_registered", "false").lower() == "true"
    seller_name = get_setting(db, "legal_business_name", "MALKH (Legal entity to be finalised)")
    seller_address = get_setting(db, "registered_address", "Bengaluru, Karnataka, India")
    seller_gstin = get_setting(db, "gstin", "") if is_gst_reg else ""
    seller_state = get_setting(db, "business_state", "Karnataka")
    fy = get_setting(db, "financial_year", "2026-27")

    inv_type = "tax_invoice" if is_gst_reg and invoice_type == "invoice" else invoice_type
    inv_no = next_invoice_number(db)

    inv = Invoice(
        invoice_number=inv_no,
        invoice_type=inv_type,
        financial_year=fy,
        order_id=order.id,
        customer_id=order.customer_id,
        issue_date=date.today(),
        due_date=date.today(),
        seller_name=seller_name,
        seller_address=seller_address,
        seller_gstin=seller_gstin,
        seller_state=seller_state,
        is_gst_registered=is_gst_reg,
        customer_name=order.customer_name,
        customer_address=order.billing_address or order.shipping_address,
        customer_state=order.state,
        customer_gstin=order.customer_gstin,
        subtotal=D(order.subtotal),
        discount_amount=D(order.discount_amount),
        taxable_amount=D(order.taxable_amount),
        cgst_amount=D(order.cgst_amount),
        sgst_amount=D(order.sgst_amount),
        igst_amount=D(order.igst_amount),
        shipping_amount=D(order.shipping_amount),
        grand_total=D(order.grand_total),
        amount_in_words=amount_to_words_inr(D(order.grand_total)),
        status="Paid" if order.payment_status == "Paid" else "Issued",
    )
    db.add(inv)
    db.flush()

    for oi in order.items:
        taxable = D(oi.unit_price) * oi.quantity - D(oi.discount_amount)
        gst = calculate_gst_breakdown(taxable, D(oi.gst_rate), seller_state, order.state, is_gst_reg)
        db.add(InvoiceItem(
            invoice_id=inv.id,
            description=f"{oi.product_name} — {oi.variant_label}",
            hsn_code=oi.hsn_code,
            quantity=oi.quantity,
            unit_price=D(oi.unit_price),
            discount_amount=D(oi.discount_amount),
            taxable_value=taxable,
            gst_rate=D(oi.gst_rate) if is_gst_reg else Decimal("0.00"),
            cgst_amount=gst["cgst"],
            sgst_amount=gst["sgst"],
            igst_amount=gst["igst"],
            line_total=taxable + gst["total_tax"],
        ))
    db.flush()
    return inv


def render_invoice_pdf(inv: Invoice) -> bytes:
    """Render an invoice as PDF using ReportLab if installed; otherwise raises RuntimeError."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    story = []

    heading = "TAX INVOICE" if inv.is_gst_registered and inv.invoice_type == "tax_invoice" else "BILL OF SUPPLY / INVOICE"
    story.append(Paragraph(f"<font color='#23402f' size='18'><b>MALKH</b></font> &nbsp;&nbsp; <font size='11'>{heading}</font>", styles["Normal"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"<b>{inv.seller_name}</b><br/>{inv.seller_address}<br/>"
                           + (f"GSTIN: {inv.seller_gstin}<br/>" if inv.is_gst_registered and inv.seller_gstin else "GST Status: Not Registered (no GST charged)<br/>")
                           + f"State: {inv.seller_state}", styles["Normal"]))
    story.append(Spacer(1, 12))

    meta_data = [
        ["Invoice No:", inv.invoice_number, "Issue Date:", str(inv.issue_date)],
        ["Bill To:", inv.customer_name, "Status:", inv.status],
        ["Address:", inv.customer_address, "Customer State:", inv.customer_state],
    ]
    if inv.customer_gstin:
        meta_data.append(["Customer GSTIN:", inv.customer_gstin, "FY:", inv.financial_year])
    meta_tbl = Table(meta_data, colWidths=[95, 210, 95, 120])
    meta_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f5eee1")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#ddcfb5")),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(meta_tbl)
    story.append(Spacer(1, 14))

    rows = [["Item Description", "HSN", "Qty", "Rate (INR)", "Taxable", "Tax", "Total"]]
    for item in inv.items:
        tax_sum = D(item.cgst_amount) + D(item.sgst_amount) + D(item.igst_amount)
        rows.append([
            item.description,
            item.hsn_code or "-",
            str(item.quantity),
            f"{D(item.unit_price):.2f}",
            f"{D(item.taxable_value):.2f}",
            f"{tax_sum:.2f}" if inv.is_gst_registered else "0.00",
            f"{D(item.line_total):.2f}",
        ])
    item_tbl = Table(rows, colWidths=[195, 50, 35, 65, 60, 50, 65])
    item_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#23402f")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#ddcfb5")),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(item_tbl)
    story.append(Spacer(1, 12))

    totals = [
        ["Subtotal", f"INR {D(inv.subtotal):.2f}"],
        ["Discount", f"- INR {D(inv.discount_amount):.2f}"],
        ["Taxable Value", f"INR {D(inv.taxable_amount):.2f}"],
    ]
    if inv.is_gst_registered:
        totals.extend([
            ["CGST", f"INR {D(inv.cgst_amount):.2f}"],
            ["SGST", f"INR {D(inv.sgst_amount):.2f}"],
            ["IGST", f"INR {D(inv.igst_amount):.2f}"],
        ])
    totals.extend([
        ["Shipping", f"INR {D(inv.shipping_amount):.2f}"],
        ["Grand Total", f"INR {D(inv.grand_total):.2f}"],
    ])
    tot_tbl = Table(totals, colWidths=[140, 120], hAlign="RIGHT")
    tot_tbl.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#ddcfb5")),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#efe5d3")),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tot_tbl)
    story.append(Spacer(1, 12))
    story.append(Paragraph(f"<b>Amount in words:</b> {inv.amount_in_words}", styles["Normal"]))
    story.append(Spacer(1, 10))
    story.append(Paragraph(f"<font size='8' color='#555555'><b>Terms:</b> {inv.terms}</font>", styles["Normal"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph("<font size='8' color='#777777'>Note: This system generates GST-aware invoices based on configured settings. It does not file GST returns directly or generate government e-invoices (IRP).</font>", styles["Normal"]))
    doc.build(story)
    return buf.getvalue()
