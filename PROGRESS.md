# PROGRESS.md: valac-imports

## Decisiones globales

- **Dónde vive:** el repo es la app Flask de VALAC → paquete autocontenido `valac_imports/`. Fuera de él solo cambia: registro del blueprint en `valac_jewelry/__init__.py`, `requirements.txt`, `Procfile` (`worker`), `.gitignore` y `migrations/010_imports_schema.sql`.
- **Branch:** `fecture/CreateDiamondTracker` (decisión de Gil), solo commits locales.
- **Arnés:** agente de VS Code (no Claude Code).
- **Seguimiento FedEx:** FedEx no manda correos de rastreo, así que la fuente es la **FedEx Track API** (los mismos datos que fedex.com), no scraping de la página (protección anti-bot y términos de uso). `stones` guarda `last_scan_desc`, `last_scan_location`, `last_scan_at` y `estimated_delivery` para mostrar dónde va cada guía.

## Fase -1: auditoría ✅

- Hecho: `AUDIT.md`. Hallazgo crítico: `.env` en el historial de un repo público, con secretos vigentes.
- Pendiente: Gil rota los secretos (`BLOCKERS.md` §1).

## Fase 0: fundamentos ✅ (con Gmail pendiente)

- Hecho: paquete `valac_imports/` (`config`, `domain/`, `integrations/`, `scripts/`), `migrations/010_imports_schema.sql`, cliente Gmail (lectura; borradores bloqueados salvo `ALLOW_GMAIL_DRAFTS=1`), `scripts/gmail_auth.py` para generar el refresh token, `scripts/check_supabase.py`, `Dockerfile` (sin verificar).
- `list_nivoda`: sin credenciales sale con código 2 y lista las variables faltantes → BLOCKERS §2.
- Decisiones:
  - **Repositorio con dos implementaciones** (`InMemoryRepo` / `SupabaseRepo`): los jobs y tests corren igual en `--dry-run` sin tocar la BD.
  - **Tablas extra** respecto a la arquitectura §5: `alerts` (dedupe 12 h) y `sync_state` (historyId de Gmail). `stones` agrega `commercial_invoice`, `invoice_date`, `commercial_value_usd` (datos de la carta), `invoice_due_date`, `status_changed_at`, `art54_requested`, `fedex_polled_at`, `last_scan_*`, `estimated_delivery` y `warnings`. `stone_events` agrega `event_type` y `occurred_at`. `documents` agrega `filename`.
  - **Datos personales fuera del código:** nombre, RFC y lugar del importador vienen de `IMPORTER_NAME`, `IMPORTER_RFC` e `IMPORTER_PLACE` (el repo es público).
  - Montos: `Decimal` en Python y `numeric(12,2)` en BD; PostgREST → `Decimal(str(x))`.

## Fase 1: parsers y máquina de estados ✅

- Hecho: 10 parsers (`nivoda_order`, `nivoda_proforma`, `nivoda_pay_reminder`, `nivoda_invoice`, `nivoda_qc`, `nivoda_ship_direct`, `nivoda_ship_update`, `nivoda_tracking_change`, `fedex_reply`, `own_docs_sent`) + stub `bbva_transfer`; `domain/states.py` con `TRANSITIONS`; `jobs/engine.py` (advance_states); `scripts/backfill.py`.
- `backfill --dry-run --source fixtures` reconstruye 3 piedras (oval natural, princess lab, round lab con QC y cambio de guía) y reporta el correo roto como error.
- Decisiones:
  - **Fixtures sintéticos** (sin acceso a Gmail) en `tests/imports/fixtures/<parser>/*_synthetic.json`. Los formatos de cuerpo son supuestos a partir de la arquitectura §7.2: **en cuanto haya Gmail, correr el backfill real y ajustar regex contra correos reales**.
  - Se agregó el parser `own_docs_sent` (arquitectura §4.4: detectar `DOCS_SENT` por un mensaje propio con adjuntos en el hilo de la guía).
  - Estados: 11 del flujo (`ORDERED, PAID, SHIPPED, IN_TRANSIT, AT_CUSTOMS, DOCS_PENDING, DOCS_SENT, CUSTOMS_HOLD, RELEASED, OUT_FOR_DELIVERY, DELIVERED`) + `QC_PENDING` y `CANCELLED`. `QC_RESOLVED` (manual) regresa al estado previo según `stone_events`.
  - Origen: `LG…` → laboratorio, GIA → natural; IGI sin `LG` → **sin origen** (advertencia) y sin fracción, lo que bloquea la carta hasta confirmarlo.
  - Resolución de piedra: pedido → factura → guía → certificado → dígitos de la proforma. Si no hay coincidencia, el correo queda en `error`, nunca se adivina.
  - Una factura distinta a la ya registrada en la piedra es `error` (posible pago partido o correo cruzado: lo revisa Gil).

## Fase 2: documentos y paquete ✅

- Hecho: `documents/intake.py` (clasifica adjuntos por nombre, guarda en Storage `stones/<pedido>/<tipo>/…` y registra en `documents`), `domain/rules.py` (`package_ready()`, `describe()`), `documents/package.py` (.zip determinista + `DESCRIPCION.txt` + comprobantes unidos con `pypdf`), `jobs/build_package.py`.
- Test: el oval natural con pago partido genera `385527340823_Oval_0.80ct_GIA-2567717179.zip` con los 8 archivos. Si falta algo → `DOCS_PENDING` con la lista exacta ("Falta: certificado"); el botón "rearmar" lo regresa a `AT_CUSTOMS`.
- Decisiones:
  - INE, CSF y firma viven en Storage `static/` (`static/ine.<ext>`, `static/csf.pdf`, `static/firma.png`); no son filas de `documents`. Dummies en `tests/imports/assets/`.
  - El .zip usa fecha fija en sus entradas: mismo contenido → mismo sha256 → no se duplica.
  - El número de la factura comercial (`NL-MX…`) se toma del nombre del adjunto `COMMERCIAL_INVOICE_<NL-MX…>.pdf`.

## Fase 3: FedEx ✅ (con credenciales pendientes)

- Hecho: `integrations/fedex_client.py` (OAuth client credentials con token cacheado, `POST /track/v1/trackingnumbers` con `includeDetailedScans`, lotes de 30), `domain/fedex_rules.py` (tabla de reglas por código + texto, en inglés y español), `jobs/poll_fedex.py`, `scripts/track.py`.
- Test: una piedra pasa por `SHIPPED → IN_TRANSIT → AT_CUSTOMS → DOCS_SENT → CUSTOMS_HOLD → RELEASED → OUT_FOR_DELIVERY → DELIVERED`; un scan tardío queda registrado sin regresar el estado; los scans no se duplican.
- **Dónde va cada guía:** cada poll guarda `last_scan_desc`, `last_scan_location`, `last_scan_at` y `estimated_delivery` en la piedra, y cada scan en `stone_events` (línea de tiempo). `python -m valac_imports.scripts.track <guía>` lo muestra al momento.
- Decisiones:
  - `AT_CUSTOMS` se detecta por un scan de llegada (`AR/AF/FD/SF/PL`) **en la ciudad de la aduana** (`IMPORTS_CUSTOMS_PORT`, default Toluca), por "at destination sort facility" o por `CP` (despacho en proceso). Una llegada a Memphis no cuenta.
  - Los códigos y textos son aproximados (arquitectura §7.3). Al tener credenciales, correr `track` con guías reales y ajustar `RULES`; los scans quedan en `stone_events.payload` para afinar.

## Fase 4: carta Art. 54 y borrador ✅ (PDF real sin verificar)

- Hecho: `documents/art54.py` (docxtpl + firma a 29 mm + `soffice` → PDF), plantilla propia `documents/templates/carta_art54.docx` (se regenera con `scripts/make_art54_template.py`), `documents/email_draft.py` (MIME de respuesta en el hilo, con `In-Reply-To`/`References`; .zip adjunto o PDFs sueltos si pasa de 20 MB). `fedex_reply` ya estaba desde la Fase 1.
- Tests: carta .docx del caso natural; **falla con la lista exacta si falta cualquiera de 13 campos** (no depende de LibreOffice); MIME validado; un solo borrador por .zip; sin LibreOffice → `DOCS_PENDING` con el motivo.
- Decisiones:
  - **La carta usa la factura comercial** (`NL-MX…`): número, fecha (`invoice_date`) y valor (`commercial_value_usd`). Fecha y valor **no se infieren** de la factura Nivoda: Gil los captura en el dashboard al revisar la factura comercial. Sin ellos, la piedra queda en `DOCS_PENDING`.
  - La fracción se valida contra el origen (natural 7102.39.01, laboratorio 7104.91.01).
  - El texto de la plantilla es un borrador mío: **Gil debe revisarlo o reemplazarlo por su plantilla** manteniendo los marcadores.
  - Borradores: solo con `ALLOW_GMAIL_DRAFTS=1` (default 0). Sin eso se arma el .zip y la alerta dice "Paquete .zip listo en el dashboard".
