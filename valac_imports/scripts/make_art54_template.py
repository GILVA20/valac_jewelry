"""Escribe la plantilla de la carta Art. 54 para editarla en Word.

    python -m valac_imports.scripts.make_art54_template

Si existe valac_imports/documents/templates/carta_art54.docx, el sistema la usa;
si no, arma la misma plantilla en memoria. Al editarla conserva los marcadores:
{{ lugar }}, {{ fecha }}, {{ customs_port }}, {{ tracking_number }}, {{ invoice_number }},
{{ supplier }}, {{ invoice_date }}, {{ goods_name }}, {{ uso }}, {{ description }},
{{ hs_code }}, {{ hs_text }}, {{ firma }}, {{ importer_name }}, {{ importer_rfc }}.
"""
from __future__ import annotations

from valac_imports.documents.art54 import TEMPLATE_PATH, build_template

if __name__ == "__main__":
    build_template(TEMPLATE_PATH)
    print(f"plantilla escrita en {TEMPLATE_PATH}")
