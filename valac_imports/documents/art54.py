"""Carta Art. 54 (arquitectura §8.1): docxtpl + firma PNG + LibreOffice → PDF.

El texto reproduce las cartas que Gil ya envió a FedEx Toluca (nov–dic 2026).
Número, fecha, valor y país de origen salen tal cual de la factura comercial
NL-MX (el documento que la aduana compara). Grados de talla y certificado,
del pedido/factura de Nivoda.

Regla de oro: se firma bajo protesta. Si falta cualquier campo, falla
explícitamente con la lista; nunca pone valores por defecto.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

from valac_imports.documents.commercial_invoice import COUNTRY_NAMES

# Si existe, se usa esta plantilla (Gil puede editarla en Word conservando los {{ marcadores }}).
# Si no, se arma en memoria con build_template().
TEMPLATE_PATH = Path(__file__).parent / "templates" / "carta_art54.docx"
HS_BY_ORIGIN = {"natural": "7102.39.01", "lab_grown": "7104.91.01"}
# Texto de la fracción tal como va en la carta. Solo las confirmadas por Gil; otra fracción → falta.
HS_TEXT = {"7102.39.01": "DIAMANTES NO INDUSTRIALES, TRABAJADOS DE OTRO MODO, SIN MONTAR NI ENGARZAR"}
GOODS_NAME = {
    "natural": "DIAMANTE NATURAL TALLADO Y PULIDO, SIN MONTAR NI ENGARZAR",
    "lab_grown": "DIAMANTE SINTÉTICO (CULTIVADO EN LABORATORIO) TALLADO Y PULIDO, SIN MONTAR NI ENGARZAR",
}
DESC_KIND = {"natural": "DIAMANTE NATURAL", "lab_grown": "DIAMANTE CULTIVADO EN LABORATORIO"}
GOODS_USE = "INSUMO PARA LA FABRICACIÓN Y COMERCIALIZACIÓN DE JOYERÍA (USO NO INDUSTRIAL)"
SUPPLIER = "NIVODA (Países Bajos)"
GRADES = {"EX": "EXCELENTE", "ID": "IDEAL", "VG": "MUY BUENA", "GD": "BUENA", "G": "BUENA",
          "F": "REGULAR", "P": "POBRE"}
SIGNATURE_HEIGHT_MM = 29
_MESES = ("ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO",
          "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE")

LEGAL = ("De conformidad con los artículos 36-A, fracción I, y 54 fracción I de la Ley Aduanera en vigor "
         "y el artículo 103 fracción XX del Código Fiscal de la Federación, declaro bajo protesta de "
         "decir verdad, que la mercancía amparada con la guía aérea No. {{ tracking_number }}, con número "
         "de factura {{ invoice_number }}, emitida por {{ supplier }}, de fecha {{ invoice_date }} tiene "
         "las siguientes características técnicas:")


class Art54MissingFields(Exception):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("No se puede generar la carta Art. 54; faltan: " + ", ".join(missing))


class Art54ConversionError(RuntimeError):
    pass


def fecha_larga(d: date) -> str:
    return f"{d.day} DE {_MESES[d.month - 1]} DE {d.year}"


def grading_text(grading: str | None) -> str | None:
    """'EX VG None' → 'PULIDO EXCELENTE, SIMETRÍA MUY BUENA'; 'EX EX EX None' añade CORTE."""
    if not grading:
        return None
    tokens = grading.split()
    grades = []
    for t in tokens:
        if t.upper() not in GRADES:
            break
        grades.append(GRADES[t.upper()])
    labels = {3: ("CORTE", "PULIDO", "SIMETRÍA"), 2: ("PULIDO", "SIMETRÍA")}.get(len(grades))
    if not labels:
        return None
    return ", ".join(f"{label} {grade}" for label, grade in zip(labels, grades))


def description(stone: dict) -> str | None:
    kind = DESC_KIND.get(stone.get("origin") or "")
    country = COUNTRY_NAMES.get((stone.get("country_origin") or "").upper())
    value = stone.get("commercial_value_usd")
    if not (kind and country and value is not None
            and all(stone.get(k) for k in ("shape", "carat", "color", "clarity", "lab", "cert_number"))):
        return None
    parts = [f"1 PIEZA. {kind}", f"TALLA {stone['shape'].upper()}",
             f"PESO {Decimal(stone['carat']):.2f} QUILATES", f"COLOR {stone['color'].upper()}",
             f"PUREZA {stone['clarity'].upper()}"]
    grades = grading_text(stone.get("grading"))
    if grades:
        parts.append(grades)
    parts.append(f"CERTIFICADO {stone['lab']} No. {stone['cert_number']}")
    return (", ".join(parts) + f". PAÍS DE ORIGEN: {country}. "
            f"VALOR FACTURA: USD {Decimal(value):,.2f}")


def build_template(path: Path | None = None) -> bytes:
    """Plantilla .docx con el formato de las cartas de Gil; la guarda si se da `path`."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(11)

    def para(text: str = "", align=None, bold_label: str | None = None):
        p = doc.add_paragraph()
        if bold_label:
            p.add_run(bold_label).bold = True
        p.add_run(text)
        if align is not None:
            p.alignment = align
        return p

    para("{{ lugar }}, A {{ fecha }}", WD_ALIGN_PARAGRAPH.RIGHT)
    para()
    para("C. Titular de la Aduana de {{ customs_port }}")
    para("PRESENTE:")
    para()
    para(LEGAL, WD_ALIGN_PARAGRAPH.JUSTIFY)
    para("{{ goods_name }}", bold_label="Nombre de la mercancía: ")
    para("{{ uso }}", bold_label="Uso y función específico: ")
    para("{{ description }}", WD_ALIGN_PARAGRAPH.JUSTIFY, bold_label="Descripción: ")
    para("{{ hs_code }} – {{ hs_text }}", bold_label="Fracción: ")
    para("NINGUNA", bold_label="Peligrosidad: ")
    para()
    para("Con conocimiento de las sanciones establecidas por declarar datos inexactos, quedo de usted.")
    para()
    para("{{ firma }}", WD_ALIGN_PARAGRAPH.CENTER)
    para("_____________________________________________", WD_ALIGN_PARAGRAPH.CENTER)
    para("{{ importer_name }}", WD_ALIGN_PARAGRAPH.CENTER)
    para("RFC: {{ importer_rfc }}", WD_ALIGN_PARAGRAPH.CENTER)
    buf = io.BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data


def find_soffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                      r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if os.path.isfile(candidate):
            return candidate
    return None


def docx_to_pdf(docx: bytes, timeout: int = 120) -> bytes:
    soffice = find_soffice()
    if not soffice:
        raise Art54ConversionError("LibreOffice (soffice) no está instalado")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "carta.docx"
        src.write_bytes(docx)
        profile = Path(tmp, "profile").as_uri()
        proc = subprocess.run(
            [soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
             "--outdir", tmp, str(src)],
            capture_output=True, timeout=timeout, check=False)
        out = Path(tmp) / "carta.pdf"
        if proc.returncode != 0 or not out.is_file():
            raise Art54ConversionError(f"soffice falló (código {proc.returncode})")
        return out.read_bytes()


class Art54Generator:
    def __init__(self, *, importer_name: str | None, importer_rfc: str | None, importer_place: str | None,
                 signature: Callable[[], bytes | None], today: Callable[[], date] = date.today,
                 converter: Callable[[bytes], bytes] = docx_to_pdf,
                 template: Path | None = None) -> None:
        self.importer_name = importer_name
        self.importer_rfc = importer_rfc
        self.importer_place = importer_place
        self.signature = signature
        self.today = today
        self.converter = converter
        self.template = template

    def missing_fields(self, stone: dict) -> list[str]:
        origin, hs = stone.get("origin"), stone.get("hs_code")
        country = (stone.get("country_origin") or "").upper()
        checks = (
            (stone.get("tracking_number"), "guía"),
            (stone.get("commercial_invoice"), "número de factura comercial (NL-MX)"),
            (stone.get("invoice_date"), "fecha de factura comercial"),
            (stone.get("commercial_value_usd"), "valor de factura comercial"),
            (country, "país de origen (factura comercial)"),
            (origin, "origen natural/laboratorio"),
            (all(stone.get(k) for k in ("shape", "carat", "color", "clarity", "lab", "cert_number")),
             "datos de la piedra (forma, quilates, color, pureza o certificado)"),
            (hs, "fracción arancelaria"),
            (stone.get("customs_port"), "aduana"),
            (self.importer_name, "nombre del importador (IMPORTER_NAME)"),
            (self.importer_rfc, "RFC del importador (IMPORTER_RFC)"),
            (self.importer_place, "lugar (IMPORTER_PLACE)"),
        )
        missing = [label for value, label in checks if not value]
        if country and country not in COUNTRY_NAMES:
            missing.append(f"nombre del país de origen para el código {country}")
        if origin and hs and HS_BY_ORIGIN.get(origin) != hs:
            missing.append(f"fracción {hs} no corresponde a origen {origin}")
        if hs and hs not in HS_TEXT:
            missing.append(f"texto de la fracción {hs} (confírmalo y agrégalo a HS_TEXT)")
        value = stone.get("commercial_value_usd")
        if value is not None and Decimal(value) <= 0:
            missing.append("valor de factura comercial debe ser mayor a 0")
        if not self.signature():
            missing.append("firma (static/firma.png)")
        return missing

    def context(self, stone: dict) -> dict:
        return {
            "lugar": self.importer_place.upper(), "fecha": fecha_larga(self.today()),
            "customs_port": stone["customs_port"], "tracking_number": stone["tracking_number"],
            "invoice_number": stone["commercial_invoice"], "supplier": SUPPLIER,
            "invoice_date": fecha_larga(stone["invoice_date"]),
            "goods_name": GOODS_NAME[stone["origin"]], "uso": GOODS_USE,
            "description": description(stone), "hs_code": stone["hs_code"],
            "hs_text": HS_TEXT[stone["hs_code"]],
            "importer_name": self.importer_name.upper(), "importer_rfc": self.importer_rfc.upper(),
        }

    def _template_source(self):
        path = self.template or TEMPLATE_PATH
        return str(path) if path.is_file() else io.BytesIO(build_template())

    def render_docx(self, stone: dict) -> bytes:
        missing = self.missing_fields(stone)
        if missing:
            raise Art54MissingFields(missing)
        from docx.shared import Mm
        from docxtpl import DocxTemplate, InlineImage

        tpl = DocxTemplate(self._template_source())
        ctx = self.context(stone)
        ctx["firma"] = InlineImage(tpl, io.BytesIO(self.signature()), height=Mm(SIGNATURE_HEIGHT_MM))
        leftover = set(tpl.get_undeclared_template_variables()) - set(ctx)
        if leftover:
            raise Art54MissingFields(sorted(leftover))
        tpl.render(ctx, autoescape=True)
        buf = io.BytesIO()
        tpl.save(buf)
        return buf.getvalue()

    def render_pdf(self, stone: dict) -> bytes:
        return self.converter(self.render_docx(stone))

    def fingerprint(self, stone: dict) -> str:
        """Huella del contenido de la carta: el PDF lleva fecha de creación, así que el builder
        reutiliza la carta ya generada si la huella no cambió (mismo .zip, sin borradores repetidos)."""
        sig = self.signature() or b""
        raw = json.dumps(self.context(stone), sort_keys=True, default=str).encode() + hashlib.sha256(sig).digest()
        return hashlib.sha256(raw).hexdigest()[:32]
