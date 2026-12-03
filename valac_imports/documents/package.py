"""Armado del .zip por guía (arquitectura §8.2). Una guía = un .zip."""
from __future__ import annotations

import io
import zipfile
from decimal import Decimal

from valac_imports.domain.rules import describe, needs_art54
from valac_imports.documents.intake import STATIC_PATHS, static_ine_path
from valac_imports.integrations.storage import Storage

ZIP_DATE = (2026, 1, 1, 0, 0, 0)  # fijo: mismo contenido → mismo sha256 (idempotencia)


class PackageError(Exception):
    pass


def _carat(stone: dict) -> str:
    return f"{Decimal(stone['carat']):.2f}"


def zip_name(stone: dict) -> str:
    missing = [k for k in ("tracking_number", "shape", "carat", "lab", "cert_number") if not stone.get(k)]
    if missing:
        raise PackageError(f"no puedo nombrar el .zip, faltan: {', '.join(missing)}")
    shape = stone["shape"].replace(" ", "")
    return f"{stone['tracking_number']}_{shape}_{_carat(stone)}ct_{stone['lab']}-{stone['cert_number']}.zip"


def _person(name: str) -> str:
    return "_".join(name.split())


def _latest(documents: list[dict], kind: str) -> dict | None:
    docs = [d for d in documents if d["kind"] == kind]
    return sorted(docs, key=lambda d: d["created_at"])[-1] if docs else None


def merge_receipts(files: list[tuple[str, bytes]]) -> bytes:
    """Une comprobantes (PDF o imagen) en un solo PDF, en el orden recibido."""
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for name, data in files:
        if name.lower().endswith(".pdf") or data[:4] == b"%PDF":
            for page in PdfReader(io.BytesIO(data)).pages:
                writer.add_page(page)
        else:
            buf = io.BytesIO()
            Image.open(io.BytesIO(data)).convert("RGB").save(buf, format="PDF")
            for page in PdfReader(io.BytesIO(buf.getvalue())).pages:
                writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def description_txt(stone: dict, allocations: list[dict]) -> str:
    desc = describe(stone)
    if desc is None:
        raise PackageError("no hay descripción: falta origen, forma, quilates o certificado")
    lines = [
        f"Guía FedEx: {stone['tracking_number']}",
        f"Pedido Nivoda: {stone['nivoda_order']}",
        f"Factura Nivoda: {stone.get('nivoda_invoice') or '-'}",
        f"Factura comercial: {stone.get('commercial_invoice') or '-'}",
        f"Mercancía: {desc}",
        f"Color / pureza: {stone.get('color') or '-'} / {stone.get('clarity') or '-'}",
        f"Origen: {'natural' if stone['origin'] == 'natural' else 'laboratorio'}",
        f"Fracción arancelaria: {stone.get('hs_code') or '-'}",
        f"Precio: USD {stone.get('price_usd')}  Envío: USD {stone.get('shipping_usd')}  "
        f"Total factura: USD {stone.get('invoice_total')}",
        f"Pagado: USD {stone.get('paid_total')}",
    ]
    for a in allocations:
        p = a["payment"]
        when = p["paid_at"].date().isoformat() if p.get("paid_at") else "s/f"
        note = f" ({a['note']})" if a.get("note") else ""
        lines.append(f"  - {when}: USD {a['amount_usd']}{note}")
    lines.append(f"Aduana: {stone.get('customs_port') or '-'}")
    return "\n".join(lines) + "\n"


def build_zip(stone: dict, documents: list[dict], allocations: list[dict], storage: Storage,
              importer_name: str, art54_pdf: bytes | None) -> tuple[str, bytes, list[str]]:
    """(nombre, bytes, lista de archivos). Asume package_ready() ok."""
    if not importer_name:
        raise PackageError("falta IMPORTER_NAME para nombrar INE/CSF")
    files: list[tuple[str, bytes]] = []
    inv = _latest(documents, "nivoda_invoice")
    com = _latest(documents, "commercial_invoice")
    cert = _latest(documents, "certificate")
    if not (inv and com and cert):
        raise PackageError("faltan documentos obligatorios")
    files.append((f"Factura_{stone['nivoda_invoice']}_Nivoda.pdf", storage.get(inv["storage_path"])))
    com_num = stone.get("commercial_invoice") or "comercial"
    files.append((f"Factura_Comercial_{com_num}.pdf", storage.get(com["storage_path"])))
    files.append((f"Certificado_{stone['lab']}_{stone['cert_number']}.pdf", storage.get(cert["storage_path"])))

    receipt_ids = [a["payment"].get("receipt_doc") for a in allocations if a["payment"].get("receipt_doc")]
    by_id = {d["id"]: d for d in documents}
    receipts = [by_id[r] for r in dict.fromkeys(receipt_ids) if r in by_id]
    receipts += [d for d in documents if d["kind"] == "payment_receipt" and d not in receipts]
    if not receipts:
        raise PackageError("falta comprobante de pago")
    files.append(("Comprobante_Pago.pdf",
                  merge_receipts([(d["filename"], storage.get(d["storage_path"])) for d in receipts])))

    ine_path = static_ine_path(storage)
    if not ine_path or not storage.exists(STATIC_PATHS["csf"]):
        raise PackageError("faltan INE o CSF en storage/static")
    person = _person(importer_name)
    files.append((f"INE_{person}{ine_path[ine_path.rfind('.'):]}", storage.get(ine_path)))
    files.append((f"CSF_{person}.pdf", storage.get(STATIC_PATHS["csf"])))
    if needs_art54(stone):
        if art54_pdf is None:
            raise PackageError("falta la carta Art. 54")
        files.append(("Carta_Art54.pdf", art54_pdf))
    files.append(("DESCRIPCION.txt", description_txt(stone, allocations).encode("utf-8")))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files:
            info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return zip_name(stone), buf.getvalue(), [n for n, _ in files]
