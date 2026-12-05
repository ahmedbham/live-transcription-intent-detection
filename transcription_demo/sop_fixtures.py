"""Generate a wholly fictional PDF SOP corpus for retrieval experiments.

Gold expectations identify the matching procedure, not authorization to execute
it or the transitive closure of its references. Retired and restricted documents
are excluded from the gold query population.
"""

import argparse
import io
import json
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


DOCUMENTS = [
    {"id": "member-address", "version": "2.0", "title": "Member address procedures", "filename": "member-address.pdf", "effective_date": "2025-01-01", "retired": False, "scope": "demo"},
    {"id": "identity", "version": "1.0", "title": "Identity verification procedures", "filename": "identity.pdf", "effective_date": "2025-01-01", "retired": False, "scope": "demo"},
    {"id": "member-name", "version": "1.0", "title": "Member name and review procedures", "filename": "member-name.pdf", "effective_date": "2025-02-01", "retired": False, "scope": "demo"},
    {"id": "maple-benefits", "version": "1.0", "title": "Maple benefit procedures", "filename": "maple-benefits-scanned.pdf", "effective_date": "2025-03-01", "retired": False, "scope": "demo"},
    {"id": "address-archive", "version": "1.0", "title": "Retired address procedures", "filename": "address-archive.pdf", "effective_date": "2023-01-01", "retired": True, "scope": "demo"},
    {"id": "internal-controls", "version": "1.0", "title": "Restricted internal controls", "filename": "internal-controls.pdf", "effective_date": "2025-01-01", "retired": False, "scope": "restricted"},
]

PROCEDURES = [
    {"id": "residential-address-update", "document_id": "member-address", "heading": "Residential address update", "title": "Residential address update", "pages": [1, 2], "requires": {}, "references": ["identity-verification"]},
    {"id": "mailing-address-update", "document_id": "member-address", "heading": "Mailing address update", "title": "Mailing address update", "pages": [3], "requires": {}, "references": ["identity-verification"]},
    {"id": "interstate-address-change", "document_id": "member-address", "heading": "Interstate address change", "title": "Interstate address change", "pages": [4], "requires": {}, "references": ["identity-verification", "destination-eligibility-review"]},
    {"id": "identity-verification", "document_id": "identity", "heading": "Identity verification", "title": "Identity verification", "pages": [1], "requires": {}, "references": []},
    {"id": "marriage-name-change", "document_id": "member-name", "heading": "Marriage name change", "title": "Marriage name change", "pages": [1], "requires": {}, "references": ["identity-verification"]},
    {"id": "review-escalation", "document_id": "member-name", "heading": "Review escalation", "title": "Review escalation", "pages": [2], "requires": {}, "references": ["review-handoff"]},
    {"id": "review-handoff", "document_id": "member-name", "heading": "Review handoff", "title": "Review handoff", "pages": [3], "requires": {}, "references": ["review-escalation"]},
    {"id": "acupuncture-benefits", "document_id": "maple-benefits", "heading": "Acupuncture benefits", "title": "Acupuncture benefits", "pages": [1], "requires": {"product": "Maple", "state": "OR"}, "references": []},
    {"id": "retired-address-update", "document_id": "address-archive", "heading": "Retired address update", "title": "Retired address update", "pages": [1], "requires": {}, "references": []},
    {"id": "restricted-control-review", "document_id": "internal-controls", "heading": "Restricted control review", "title": "Restricted control review", "pages": [1], "requires": {}, "references": []},
]


def _queries():
    cases = [
        ("How do I update my residential address?", {}, ["residential-address-update"], "ready"),
        ("Change my home address after a local move", {}, ["residential-address-update"], "ready"),
        ("What fields are needed for a residential address update?", {}, ["residential-address-update"], "ready"),
        ("How do I confirm a new home address?", {}, ["residential-address-update"], "ready"),
        ("How do I change only my mailing address?", {}, ["mailing-address-update"], "ready"),
        ("Update my correspondence address without moving home", {}, ["mailing-address-update"], "ready"),
        ("Where should letters be sent after a mailing address change?", {}, ["mailing-address-update"], "ready"),
        ("I moved interstate. What is the address process?", {}, ["interstate-address-change"], "ready"),
        ("How do I record a move to a different state?", {}, ["interstate-address-change"], "ready"),
        ("What review is needed when moving across state lines?", {}, ["interstate-address-change"], "ready"),
        ("How do I verify a caller's identity?", {}, ["identity-verification"], "ready"),
        ("What identity checks precede member changes?", {}, ["identity-verification"], "ready"),
        ("How do I change my name after marriage?", {}, ["marriage-name-change"], "ready"),
        ("What evidence is needed for a married name update?", {}, ["marriage-name-change"], "ready"),
        ("How is a marriage name change confirmed?", {}, ["marriage-name-change"], "ready"),
        ("What does Maple cover for acupuncture in Oregon?", {"product": "Maple", "state": "OR"}, ["acupuncture-benefits"], "ready"),
        ("What is the Maple Oregon acupuncture visit limit?", {"product": "Maple", "state": "OR"}, ["acupuncture-benefits"], "ready"),
        ("What is the fictional acupuncture copay for Maple in OR?", {"product": "Maple", "state": "OR"}, ["acupuncture-benefits"], "ready"),
        ("Does Maple Oregon acupuncture need a referral?", {"product": "Maple", "state": "OR"}, ["acupuncture-benefits"], "ready"),
        ("How do I start a review escalation?", {}, ["review-escalation"], "ready"),
        ("What happens during a review handoff?", {}, ["review-handoff"], "ready"),
        ("Change my address", {}, [], "needs_context"),
        ("I need an address update but haven't said which address", {}, [], "needs_context"),
        ("Does acupuncture have a visit limit?", {}, [], "needs_context"),
        ("Is acupuncture covered by Maple?", {"product": "Maple"}, [], "needs_context"),
        ("Is acupuncture covered in Oregon?", {"state": "OR"}, [], "needs_context"),
        ("What is the acupuncture benefit for Maple in California?", {"product": "Maple", "state": "CA"}, [], "no_match"),
        ("How do I update a dental claim?", {}, [], "no_match"),
        ("How do I reset a password?", {}, [], "no_match"),
        ("What is the restricted control review procedure?", {}, [], "no_match"),
        ("Show the retired address update procedure", {}, [], "no_match"),
        ("What is the current residential address procedure?", {}, ["residential-address-update"], "ready"),
    ]
    return [
        {"id": f"query-{index:02d}", "query": query, "context": context,
         "expected": expected, "expected_status": status}
        for index, (query, context, expected, status) in enumerate(cases, 1)
    ]


def _page_header(pdf, document, procedure, number):
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(48, 754, "FICTIONAL DEMO ONLY - NOT A REAL POLICY")
    pdf.setFont("Helvetica", 9)
    pdf.drawString(48, 737, f"{document['title']} | version {document['version']} | {document['effective_date']}")
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(48, 706, f"{number}. {procedure['heading']}")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(48, 687, f"Procedure ID: {procedure['id']}")


def _lines(pdf, lines, y=658):
    pdf.setFont("Helvetica", 11)
    for line in lines:
        for part in textwrap.wrap(line, width=88) or [""]:
            pdf.drawString(48, y, part)
            y -= 18
    return y


def _table(pdf, rows, y):
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(56, y, "Field")
    pdf.drawString(230, y, "Fictional requirement")
    pdf.drawString(495, y, "Unit")
    pdf.line(48, y - 5, 564, y - 5)
    pdf.setFont("Helvetica", 10)
    for field, value, unit in rows:
        y -= 25
        pdf.drawString(56, y, field)
        pdf.drawString(230, y, value)
        pdf.drawString(495, y, unit)
    pdf.line(48, y - 8, 564, y - 8)


def _normal_pdf(document, procedures):
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=letter, pageCompression=0, invariant=1)
    pdf.setTitle(document["title"])
    for number, procedure in enumerate(procedures, 1):
        _page_header(pdf, document, procedure, number)
        proc_id = procedure["id"]
        if proc_id == "residential-address-update":
            _lines(pdf, [
                "Prerequisite: complete SOP identity-verification before changing member data.",
                "Confirm the member's new physical home address; do not substitute the mailing address.",
                "Record the fields in Table 1 and repeat them to the member for confirmation.",
                "Table 1: Residential address fields (continues on the next page).",
            ])
            _table(pdf, [("Street", "Record the physical street", "text"),
                         ("City", "Record the new city", "text"),
                         ("State", "Record the two-letter state", "code")], 555)
            _lines(pdf, ["Footnote 1: All Table 1 rows are fictional examples and requirements."], 445)
            pdf.showPage()
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(48, 754, "FICTIONAL DEMO ONLY - NOT A REAL POLICY")
            pdf.drawString(48, 720, "Table 1: Residential address fields (continued)")
            _table(pdf, [("ZIP", "Record the postal code", "code"),
                         ("Effective date", "Record the requested date", "date")], 690)
            _lines(pdf, ["Footnote 1: All Table 1 rows are fictional examples and requirements.",
                         "Confirm the complete address and issue a mock confirmation.",
                         "End of residential-address-update."], 590)
        else:
            lines = {
                "mailing-address-update": [
                    "Prerequisite: complete SOP identity-verification before changing member data.",
                    "Confirm the mailing address and whether the residential address stays unchanged.",
                    "Record the new mailing address and issue a mock confirmation.",
                ],
                "interstate-address-change": [
                    "Prerequisite: complete SOP identity-verification.",
                    "Record the destination state and the move date.",
                    "Refer to SOP destination-eligibility-review for the destination review.",
                    "The destination review procedure is deliberately unavailable in this corpus.",
                ],
                "identity-verification": [
                    "Ask for the fictional member identifier and a second matching account detail.",
                    "If either detail does not match, stop and refer the caller to a mock supervisor.",
                    "Record only that verification passed; do not record sensitive details.",
                ],
                "marriage-name-change": [
                    "Prerequisite: complete SOP identity-verification.",
                    "Ask for a fictional marriage document and confirm the requested legal name.",
                    "Update the demo record and send a mock confirmation.",
                ],
                "review-escalation": [
                    "Record the fictional review question and refer to SOP review-handoff.",
                    "This demonstration reference intentionally forms a cycle.",
                ],
                "review-handoff": [
                    "Record the fictional handoff and refer to SOP review-escalation.",
                    "This demonstration reference intentionally forms a cycle.",
                ],
                "retired-address-update": [
                    "RETIRED: This older fictional procedure must not be used.",
                    "For historical comparison only, record the old address on a paper form.",
                ],
                "restricted-control-review": [
                    "RESTRICTED: This fictional control is outside the demo retrieval scope.",
                    "Record a mock internal control review without member details.",
                ],
            }[proc_id]
            _lines(pdf, lines)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


def _scanned_pdf(document, procedure):
    # A full-page image, with no hidden text layer, deliberately requires OCR.
    image = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(image)
    regular = ImageFont.load_default(size=31)
    bold = ImageFont.load_default(size=42)
    small = ImageFont.load_default(size=26)
    draw.text((120, 115), "FICTIONAL DEMO ONLY - NOT A REAL POLICY", fill="black", font=regular)
    draw.text((120, 185), f"{document['title']} | version {document['version']}", fill="black", font=small)
    draw.text((120, 270), f"1. {procedure['heading']}", fill="black", font=bold)
    draw.text((120, 340), f"Procedure ID: {procedure['id']}", fill="black", font=regular)
    for y, line in enumerate([
        "Applies only to fictional product Maple in state OR.",
        "Explain the following fictional in-network acupuncture benefit.",
        "Check the mock member record for remaining visits.",
        "Table 1: Acupuncture benefit",
    ], 1):
        draw.text((120, 390 + y * 60), line, fill="black", font=regular)
    x_positions = (140, 540, 1290)
    rows = [
        ("Benefit", "Fictional value", "Unit"),
        ("Visit limit", "12 per calendar year", "visits"),
        ("Copay", "20 per visit", "USD"),
        ("Referral", "Not required", "status"),
    ]
    for row_index, row in enumerate(rows):
        y = 735 + row_index * 75
        draw.line((120, y - 10, 1580, y - 10), fill="black", width=2)
        for x, value in zip(x_positions, row):
            draw.text((x, y), value, fill="black", font=regular)
    draw.line((120, 1025, 1580, 1025), fill="black", width=2)
    draw.text((120, 1080), "Footnote 1: All Table 1 values are entirely fictional.", fill="black", font=regular)
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=letter, invariant=1)
    pdf.setTitle(document["title"])
    pdf.drawImage(ImageReader(image), 0, 0, width=letter[0], height=letter[1])
    pdf.showPage()
    pdf.save()
    return output.getvalue()


def generate(output):
    """Write six PDFs and a manifest without replacing an existing corpus."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "manifest.json"
    created = []
    with manifest_path.open("x", encoding="utf-8") as manifest_file:
        try:
            for document in DOCUMENTS:
                procedures = [p for p in PROCEDURES if p["document_id"] == document["id"]]
                content = (_scanned_pdf(document, procedures[0]) if document["id"] == "maple-benefits"
                           else _normal_pdf(document, procedures))
                path = output / document["filename"]
                with path.open("xb") as pdf_file:
                    created.append(path)
                    pdf_file.write(content)
            manifest = {"synthetic_only": True, "documents": DOCUMENTS,
                        "procedures": PROCEDURES, "gold_queries": _queries()}
            json.dump(manifest, manifest_file, indent=2, ensure_ascii=True)
            manifest_file.write("\n")
        except BaseException:
            for path in created:
                path.unlink(missing_ok=True)
            manifest_file.close()
            manifest_path.unlink(missing_ok=True)
            raise
    return manifest_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="Directory for the fictional corpus")
    args = parser.parse_args(argv)
    generate(args.output)


if __name__ == "__main__":
    main()
