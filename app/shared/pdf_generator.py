from io import BytesIO
from typing import Any

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def _draw_header(c: canvas.Canvas, width: float, height: float, title: str, subtitle: str) -> float:
    c.setFillColor(colors.HexColor("#111F3A"))
    c.rect(0, height - 28 * mm, width, 28 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(16 * mm, height - 14 * mm, title)
    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#A8B6CC"))
    c.drawString(16 * mm, height - 21 * mm, subtitle)
    return height - 36 * mm


def generate_payslip_pdf(data: dict[str, Any]) -> bytes:
    """Generate an enterprise Indian payslip PDF with earnings, deductions, PF & ESI details."""
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    y = _draw_header(
        c,
        width,
        height,
        data.get("organization_name", "Manpower Agency ERP"),
        f"PAYSLIP FOR {data.get('period_label', '')}",
    )

    c.setFillColor(colors.HexColor("#172B4D"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(16 * mm, y, "Employee Details")
    y -= 6 * mm

    c.setFont("Helvetica", 9.5)
    left_fields = [
        ("Employee Name", data.get("employee_name", "")),
        ("Employee ID", data.get("employee_code", "")),
        ("Designation", data.get("designation", "")),
        ("Client / Worksite", f"{data.get('client_name', '-')} / {data.get('worksite_name', '-')}"),
    ]
    right_fields = [
        ("UAN", data.get("uan", "-") or "-"),
        ("ESIC IP", data.get("esic_number", "-") or "-"),
        ("Payable / Present Days", f"{data.get('payable_days', 0)} / {data.get('present_days', 0)}"),
        ("Overtime Hours", str(data.get("overtime_hours", 0))),
    ]

    for idx, (label, val) in enumerate(left_fields):
        row_y = y - idx * 5.5 * mm
        c.setFillColor(colors.HexColor("#64748B"))
        c.drawString(16 * mm, row_y, f"{label}:")
        c.setFillColor(colors.HexColor("#172B4D"))
        c.drawString(52 * mm, row_y, str(val))

        r_label, r_val = right_fields[idx]
        c.setFillColor(colors.HexColor("#64748B"))
        c.drawString(112 * mm, row_y, f"{r_label}:")
        c.setFillColor(colors.HexColor("#172B4D"))
        c.drawString(154 * mm, row_y, str(r_val))

    y -= 28 * mm
    c.setStrokeColor(colors.HexColor("#E2E8F0"))
    c.line(16 * mm, y, width - 16 * mm, y)
    y -= 8 * mm

    # Earnings & Deductions side-by-side table
    c.setFont("Helvetica-Bold", 10.5)
    c.setFillColor(colors.HexColor("#172B4D"))
    c.drawString(16 * mm, y, "Earnings (INR)")
    c.drawString(112 * mm, y, "Deductions (INR)")
    y -= 6 * mm

    earnings: list[tuple[str, Any]] = data.get("earnings", [])
    deductions: list[tuple[str, Any]] = data.get("deductions", [])
    max_rows = max(len(earnings), len(deductions), 1)
    c.setFont("Helvetica", 9.5)
    for idx in range(max_rows):
        row_y = y - idx * 5.5 * mm
        if idx < len(earnings):
            c.drawString(16 * mm, row_y, str(earnings[idx][0]))
            c.drawRightString(98 * mm, row_y, f"{float(earnings[idx][1]):,.2f}")
        if idx < len(deductions):
            c.drawString(112 * mm, row_y, str(deductions[idx][0]))
            c.drawRightString(width - 16 * mm, row_y, f"{float(deductions[idx][1]):,.2f}")

    y -= max_rows * 5.5 * mm + 6 * mm
    c.line(16 * mm, y, width - 16 * mm, y)
    y -= 7 * mm

    c.setFont("Helvetica-Bold", 10)
    c.drawString(16 * mm, y, "Gross Earnings")
    c.drawRightString(98 * mm, y, f"INR {float(data.get('gross_salary', 0)):,.2f}")
    c.drawString(112 * mm, y, "Total Deductions")
    c.drawRightString(width - 16 * mm, y, f"INR {float(data.get('total_deductions', 0)):,.2f}")
    y -= 10 * mm

    # Net Pay Banner
    c.setFillColor(colors.HexColor("#EFF6FF"))
    c.roundRect(16 * mm, y - 12 * mm, width - 32 * mm, 14 * mm, 3 * mm, fill=1, stroke=1)
    c.setFillColor(colors.HexColor("#2563EB"))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, y - 7 * mm, f"NET SALARY PAYABLE: INR {float(data.get('net_salary', 0)):,.2f}")

    y -= 24 * mm
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 8.5)
    c.drawString(
        16 * mm,
        y,
        f"Employer PF: INR {float(data.get('employer_pf', 0)):,.2f} | Employer ESI: INR {float(data.get('employer_esi', 0)):,.2f}",
    )
    c.drawString(16 * mm, y - 5 * mm, "System-generated payslip. Confidential employee payroll record.")

    c.showPage()
    c.save()
    return buffer.getvalue()


def generate_employee_id_card_pdf(data: dict[str, Any]) -> bytes:
    """Generate printable Employee ID card PDF with verification QR code."""
    buffer = BytesIO()
    card_w, card_h = 90 * mm, 130 * mm
    c = canvas.Canvas(buffer, pagesize=(card_w, card_h))

    c.setFillColor(colors.HexColor("#111F3A"))
    c.rect(0, card_h - 24 * mm, card_w, 24 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(card_w / 2, card_h - 11 * mm, data.get("organization_name", "TamilNex HRMS"))
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#38BDF8"))
    c.drawCentredString(card_w / 2, card_h - 17 * mm, "AUTHORIZED WORKFORCE ID CARD")

    c.setFillColor(colors.HexColor("#172B4D"))
    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(card_w / 2, card_h - 38 * mm, data.get("full_name", ""))
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.HexColor("#2563EB"))
    c.drawCentredString(card_w / 2, card_h - 44 * mm, data.get("designation", ""))

    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 8.5)
    c.drawCentredString(card_w / 2, card_h - 53 * mm, f"ID: {data.get('employee_code', '')}")
    c.drawCentredString(card_w / 2, card_h - 59 * mm, f"Site: {data.get('worksite_name', 'Unassigned')}")

    qr = qrcode.make(data.get("qr_payload", data.get("employee_code", "EMP")))
    qr_buf = BytesIO()
    qr.save(qr_buf, format="PNG")
    qr_buf.seek(0)
    c.drawImage(ImageReader(qr_buf), (card_w - 38 * mm) / 2, 20 * mm, width=38 * mm, height=38 * mm)

    c.setFont("Helvetica", 7.5)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawCentredString(card_w / 2, 10 * mm, f"Emergency: {data.get('emergency_contact', '-')}")

    c.showPage()
    c.save()
    return buffer.getvalue()


def generate_invoice_pdf(data: dict[str, Any]) -> bytes:
    """Generate professional GST-ready Client Tax Invoice PDF."""
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    y = _draw_header(
        c,
        width,
        height,
        data.get("organization_name", "Manpower Agency"),
        f"TAX INVOICE #{data.get('invoice_number', '')}",
    )

    c.setFillColor(colors.HexColor("#172B4D"))
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(16 * mm, y, f"Bill To: {data.get('client_name', '')}")
    c.setFont("Helvetica", 9.5)
    c.drawString(16 * mm, y - 5.5 * mm, f"GSTIN: {data.get('client_gstin', 'N/A')}")
    c.drawString(16 * mm, y - 11 * mm, f"Billing Period: {data.get('billing_period', '')}")
    c.drawRightString(width - 16 * mm, y, f"Invoice Date: {data.get('invoice_date', '')}")
    c.drawRightString(width - 16 * mm, y - 5.5 * mm, f"Due Date: {data.get('due_date', '')}")
    c.drawRightString(width - 16 * mm, y - 11 * mm, f"Status: {data.get('status', '')}")

    y -= 22 * mm
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.rect(16 * mm, y - 7 * mm, width - 32 * mm, 8 * mm, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#172B4D"))
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(18 * mm, y - 4.5 * mm, "Description")
    c.drawRightString(125 * mm, y - 4.5 * mm, "Qty / Days")
    c.drawRightString(155 * mm, y - 4.5 * mm, "Rate (INR)")
    c.drawRightString(width - 18 * mm, y - 4.5 * mm, "Amount (INR)")

    y -= 13 * mm
    c.setFont("Helvetica", 9.5)
    for item in data.get("items", []):
        c.drawString(18 * mm, y, str(item.get("description", ""))[:52])
        c.drawRightString(125 * mm, y, str(item.get("quantity", 0)))
        c.drawRightString(155 * mm, y, f"{float(item.get('unit_rate', 0)):,.2f}")
        c.drawRightString(width - 18 * mm, y, f"{float(item.get('amount', 0)):,.2f}")
        y -= 6 * mm

    y -= 6 * mm
    c.line(110 * mm, y, width - 16 * mm, y)
    y -= 6 * mm
    c.drawString(115 * mm, y, "Subtotal:")
    c.drawRightString(width - 18 * mm, y, f"INR {float(data.get('subtotal', 0)):,.2f}")
    y -= 5.5 * mm
    c.drawString(115 * mm, y, f"GST ({data.get('tax_rate', 18)}%):")
    c.drawRightString(width - 18 * mm, y, f"INR {float(data.get('tax_amount', 0)):,.2f}")
    y -= 7 * mm
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(colors.HexColor("#2563EB"))
    c.drawString(115 * mm, y, "Total Payable:")
    c.drawRightString(width - 18 * mm, y, f"INR {float(data.get('total_amount', 0)):,.2f}")

    c.showPage()
    c.save()
    return buffer.getvalue()
