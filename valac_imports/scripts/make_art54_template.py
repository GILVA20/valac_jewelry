"""Genera la plantilla propia de la carta Art. 54 (marcadores Jinja para docxtpl).

    python -m valac_imports.scripts.make_art54_template

Si Gil ya tiene su plantilla, reemplaza el .docx manteniendo los mismos
marcadores: {{ lugar }}, {{ fecha }}, {{ customs_port }}, {{ tracking_number }},
{{ importer_name }}, {{ importer_rfc }}, {{ description }}, {{ hs_code }},
{{ invoice_number }}, {{ invoice_date }}, {{ value_usd }}, {{ uso }}, {{ firma }}.
"""
from __future__ import annotations

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from valac_imports.documents.art54 import TEMPLATE_PATH


def build(path=TEMPLATE_PATH) -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(11)

    p = doc.add_paragraph("{{ lugar }}, a {{ fecha }}")
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_paragraph()
    doc.add_paragraph("C. Titular de la Aduana de {{ customs_port }}\nP r e s e n t e")
    p = doc.add_paragraph()
    p.add_run("Asunto: ").bold = True
    p.add_run("Manifestación bajo protesta de decir verdad (artículo 54 de la Ley Aduanera). "
              "Guía FedEx {{ tracking_number }}.")
    doc.add_paragraph(
        "{{ importer_name }}, con RFC {{ importer_rfc }}, por mi propio derecho, manifiesto bajo "
        "protesta de decir verdad, en términos del artículo 54 de la Ley Aduanera, que la mercancía "
        "amparada por la guía {{ tracking_number }} corresponde a lo siguiente:"
    )
    table = doc.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for label, value in (
        ("Descripción de la mercancía", "{{ description }}"),
        ("Fracción arancelaria", "{{ hs_code }}"),
        ("Factura", "{{ invoice_number }}"),
        ("Fecha de la factura", "{{ invoice_date }}"),
        ("Valor de la factura", "USD {{ value_usd }}"),
        ("Uso", "{{ uso }}"),
    ):
        cells = table.add_row().cells
        cells[0].text, cells[1].text = label, value
    doc.add_paragraph()
    doc.add_paragraph(
        "Asimismo, manifiesto que los datos aquí asentados son verdaderos y que la documentación "
        "anexa (factura, certificado y comprobantes de pago) corresponde a la mercancía importada."
    )
    doc.add_paragraph()
    p = doc.add_paragraph("Atentamente")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("{{ firma }}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("{{ importer_name }}\nRFC {{ importer_rfc }}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)


if __name__ == "__main__":
    build()
    print(f"plantilla escrita en {TEMPLATE_PATH}")
