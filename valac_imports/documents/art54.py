"""Carta Art. 54 (arquitectura §8.1): docxtpl + firma PNG + LibreOffice → PDF.

Regla de oro: se firma bajo protesta. Si falta cualquier campo, falla
explícitamente con la lista; nunca pone valores por defecto.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable

from valac_imports.domain.rules import GOODS_USE, describe

TEMPLATE_PATH = Path(__file__).parent / "templates" / "carta_art54.docx"
HS_BY_ORIGIN = {"natural": "7102.39.01", "lab_grown": "7104.91.01"}
SIGNATURE_HEIGHT_MM = 29
_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
          "septiembre", "octubre", "noviembre", "diciembre")


class Art54MissingFields(Exception):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("No se puede generar la carta Art. 54; faltan: " + ", ".join(missing))


class Art54ConversionError(RuntimeError):
    pass


def fecha_larga(d: date) -> str:
    return f"{d.day} de {_MESES[d.month - 1]} de {d.year}"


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
                 template: Path = TEMPLATE_PATH) -> None:
        self.importer_name = importer_name
        self.importer_rfc = importer_rfc
        self.importer_place = importer_place
        self.signature = signature
        self.today = today
        self.converter = converter
        self.template = template

    def missing_fields(self, stone: dict) -> list[str]:
        missing = []
        checks = (
            (stone.get("tracking_number"), "guía"),
            (stone.get("commercial_invoice"), "número de factura comercial"),
            (stone.get("invoice_date"), "fecha de factura comercial"),
            (stone.get("commercial_value_usd"), "valor de factura comercial"),
            (describe(stone), "descripción (origen, forma, quilates o certificado)"),
            (stone.get("hs_code"), "fracción arancelaria"),
            (stone.get("customs_port"), "aduana"),
            (self.importer_name, "nombre del importador (IMPORTER_NAME)"),
            (self.importer_rfc, "RFC del importador (IMPORTER_RFC)"),
            (self.importer_place, "lugar (IMPORTER_PLACE)"),
        )
        missing = [label for value, label in checks if not value]
        origin, hs = stone.get("origin"), stone.get("hs_code")
        if origin and hs and HS_BY_ORIGIN.get(origin) != hs:
            missing.append(f"fracción {hs} no corresponde a origen {origin}")
        value = stone.get("commercial_value_usd")
        if value is not None and Decimal(value) <= 0:
            missing.append("valor de factura comercial debe ser mayor a 0")
        if not self.signature():
            missing.append("firma (static/firma.png)")
        return missing

    def context(self, stone: dict) -> dict:
        return {
            "lugar": self.importer_place, "fecha": fecha_larga(self.today()),
            "customs_port": stone["customs_port"], "tracking_number": stone["tracking_number"],
            "importer_name": self.importer_name, "importer_rfc": self.importer_rfc,
            "description": describe(stone), "hs_code": stone["hs_code"],
            "invoice_number": stone["commercial_invoice"],
            "invoice_date": fecha_larga(stone["invoice_date"]),
            "value_usd": f"{Decimal(stone['commercial_value_usd']):,.2f}", "uso": GOODS_USE,
        }

    def render_docx(self, stone: dict) -> bytes:
        missing = self.missing_fields(stone)
        if missing:
            raise Art54MissingFields(missing)
        from docx.shared import Mm
        from docxtpl import DocxTemplate, InlineImage

        tpl = DocxTemplate(str(self.template))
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
