from pathlib import Path
import csv

import pymupdf

ROOT = Path(__file__).resolve().parents[1] / ".local" / "sample-data"
INVOICE_DIR = ROOT / "invoices"
CSV_DIR = ROOT / "csv"
BUYERS = {
    "11111111-1111-4111-8111-111111111111": "Aster Packaging Works (Synthetic)",
    "22222222-2222-4222-8222-222222222222": "BlueRiver Components (Synthetic)",
    "33333333-3333-4333-8333-333333333333": "Cedar Industrial Services (Synthetic)",
}
INVOICES = [
    {"buyer_id": "11111111-1111-4111-8111-111111111111", "number": "SAMPLE-INV-1001", "issue_date": "2026-01-05", "due_date": "2026-02-04", "total": "200000.00", "po_reference": "SAMPLE-PO-501", "po_total": "200000.00", "description": "Corrugated packaging cartons"},
    {"buyer_id": "22222222-2222-4222-8222-222222222222", "number": "SAMPLE-INV-1002", "issue_date": "2026-02-10", "due_date": "2026-03-12", "total": "87500.00", "po_reference": "SAMPLE-PO-502", "po_total": "90000.00", "description": "Industrial fasteners and fittings"},
    {"buyer_id": "33333333-3333-4333-8333-333333333333", "number": "SAMPLE-INV-1003", "issue_date": "2026-02-15", "due_date": "", "total": "45000.00", "po_reference": "", "po_total": "", "description": "Equipment maintenance service"},
]

def write_pdf(invoice):
    document = pymupdf.open()
    page = document.new_page()
    lines = ["SAMPLE - NOT A REAL BILL", "PAYRECOVER AI TEST INVOICE", "Seller: Demo Manufacturing Services (Synthetic)", "Seller GSTIN: TEST-GSTIN-NOT-REAL", f"Buyer: {BUYERS[invoice['buyer_id']]}", f"Invoice No: {invoice['number']}", f"Issue Date: {invoice['issue_date']}", f"Due Date: {invoice['due_date'] or 'Unknown - review required'}", f"PO Reference: {invoice['po_reference'] or 'Not provided'}", f"PO Total: INR {invoice['po_total'] or 'Not provided'}", f"Description: {invoice['description']}", f"Grand Total: INR {invoice['total']}", "Currency: INR", "This document contains synthetic test data and has no legal or accounting value."]
    for index, line in enumerate(lines):
        page.insert_text((54, 70 + index * 28), line, fontsize=12 if index else 16)
    document.save(INVOICE_DIR / f"{invoice['number']}.pdf")
    document.close()

def write_csv_files():
    fields = ["buyer_id", "number", "issue_date", "due_date", "total", "po_reference", "po_total"]
    with (CSV_DIR / "invoices_valid.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows({field: invoice[field] for field in fields} for invoice in INVOICES)
    with (CSV_DIR / "payments_valid.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["buyer_id", "reference", "received_date", "amount", "invoice_number"])
        writer.writerows([[INVOICES[0]["buyer_id"], "SAMPLE-PAY-001", "2026-02-01", "50000.00", INVOICES[0]["number"]], [INVOICES[1]["buyer_id"], "SAMPLE-PAY-002", "2026-03-20", "25000.00", INVOICES[1]["number"]]])
    with (CSV_DIR / "invoices_with_errors.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow({field: INVOICES[0][field] for field in fields})
        writer.writerow({**{field: INVOICES[0][field] for field in fields}, "number": "SAMPLE-INV-1001"})
        writer.writerow({**{field: INVOICES[2][field] for field in fields}, "total": "not-a-number"})

def main():
    INVOICE_DIR.mkdir(parents=True, exist_ok=True)
    CSV_DIR.mkdir(parents=True, exist_ok=True)
    for invoice in INVOICES:
        write_pdf(invoice)
    write_csv_files()
    print(f"Created {len(INVOICES)} PDFs and 3 CSV files in {ROOT}")

if __name__ == "__main__":
    main()
