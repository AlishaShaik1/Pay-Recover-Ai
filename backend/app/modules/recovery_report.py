from datetime import datetime, timezone
from textwrap import wrap

import pymupdf


def amount(minor, currency):
    sign = "-" if minor < 0 else ""
    whole, fraction = divmod(abs(minor), 100)
    return f"{sign}{currency} {whole:,}.{fraction:02d}"


def recovery_pdf(report, approval):
    invoice = report["invoice"]
    currency = invoice["currency"]
    lines = []

    def section(heading, paragraphs):
        lines.extend([("", False), (heading, True)])
        for paragraph in paragraphs:
            lines.extend((line, False) for line in wrap(" ".join(str(paragraph).split()), width=86))

    section("Case and approval", (
        f"Case {report['case_id']} | Approval {approval.id}",
        f"Approved by {approval.decided_by} on {datetime.fromtimestamp(approval.decided_at, timezone.utc).isoformat()}",
        f"Supplier: {report['supplier']} | Buyer: {report['buyer']}",
        f"Invoice {invoice['number']} | Issued {invoice['issue_date']} | Ledger due {invoice['due_date'] or 'unknown'}",
        f"Invoice total: {amount(invoice['total_minor'], currency)}",
        f"Verified allocated payments: {amount(invoice['paid_minor'], currency)}",
        f"Outstanding principal: {amount(invoice['balance_minor'], currency)}",
        "Statutory interest: requires review. No interest included in the outstanding principal above.",
    ))
    section("Buyer statements and other assertions", (
        f"{row['channel']} / {row['category']} [{row['reference']}]: {row['assertion']}" for row in report["sources"]
    ))
    index = {row["id"]: str(i) for i, row in enumerate(report["evidence"], 1)}
    section("Evidence findings", (
        f"{row['message']} [Evidence {', '.join(index[key] for key in row['citations'])}]"
        for row in report["findings"]
    ))
    section("Payment allocation history", (
        f"{row['date']} | {row['reference']} | {amount(row['amount_minor'], currency)}"
        + (" | Reversed" if row["reversed"] else "") for row in report["allocations"]
    ))
    section("Evidence index", (
        f"{index[row['id']]}. {row['label']} | {row['kind']} | {row['review_state']}"
        + (f" | cited page {row['facts']['page']}" if row["facts"].get("page") else "")
        + f" | ID {row['id']}" + (f" | SHA-256 {row['sha256']}" if row.get("sha256") else "")
        for row in report["evidence"]
    ))
    section("Missing evidence and recommendation", (
        ", ".join(report["missing"] + report["compliance_missing"]) or "No checklist items outstanding.",
        report["recommendation"], report["proposal_note"],
    ))
    section("Compliance flags", (
        f"{row['status']}: {row['message']} [{', '.join('Evidence ' + index[key] if key in index else key for key in row['citations'])}]"
        for row in report["compliance"]["flags"]
    ))
    section("Official sources and limitations", (
        f"Rules version: {report['rule_version']}",
        *(f"[{row['id']}] {row['title']} | {row['version']} | Effective: {row['effective_from'] or 'see source'}"
          f" | Retrieved: {row['retrieved_at']} | {row['url']} | Passage SHA-256: {row['sha256']}"
          for row in report["compliance"]["sources"]),
        report["compliance"]["interest_reason"],
        "Internal preparation report for human review. Buyer statements are assertions. This report is not a legal opinion, award or filing.",
    ))
    font = pymupdf.Font("cjk")
    with pymupdf.open() as pdf:
        for start in range(0, len(lines), 50):
            page = pdf.new_page()
            page.insert_font(fontname="RecoveryText", fontbuffer=font.buffer)
            page.insert_text((42, 50), "ODR Recovery Preparation", fontname="hebo", fontsize=20)
            for index, (line, heading) in enumerate(lines[start:start + 50]):
                page.insert_text((42, 72 + index * 14), line, fontname="RecoveryText",
                                 fontsize=10.5 if heading else 9, color=(0.10, 0.28, 0.23) if heading else (0, 0, 0))
            page.insert_text((42, 814), f"PayRecover | Internal review | Page {start // 50 + 1}", fontsize=9)
        pdf.subset_fonts()
        return pdf.tobytes(garbage=3, deflate=True)

