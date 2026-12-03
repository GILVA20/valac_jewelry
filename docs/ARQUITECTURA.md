# Sistema de seguimiento de importaciones VALAC: arquitectura

Dec 2, 2026 · @Gilberto Valencia Acosta

## 1. Objetivo y alcance

El sistema sigue cada diamante desde la compra en Nivoda hasta la entrega, arma solo el paquete de documentos para FedEx y avisa a Gil únicamente cuando debe actuar. La meta: cero revisiones manuales de Nivoda, Gmail o el rastreo de FedEx.

**Dentro del alcance**

- Detectar pedidos, pagos, facturas y guías a partir de los correos de Nivoda en Gmail.
- Seguir cada guía con la FedEx Track API hasta su liberación y entrega.
- Reunir los documentos de cada piedra: factura Nivoda, factura comercial, certificado GIA/IGI, comprobantes de pago BBVA, INE y CSF.
- Generar la carta Art. 54 cuando aplique, el .zip y el borrador de correo para FedEx.
- Dashboard con una fila por diamante y alertas push/WhatsApp cuando haya acción pendiente.

**Fuera del alcance (v1)**

- Comprar en Nivoda o pagar desde BBVA: siguen siendo manuales.
- Pagar impuestos de importación a FedEx.
- Contabilidad y CFDI; se puede conectar en una v2.

**Principio human-in-the-loop.** El sistema prepara todo, pero nunca envía nada a FedEx ni a Nivoda sin un clic de Gil. Firmar bajo protesta (carta Art. 54) y responder a la aduana son decisiones con consecuencia legal; la automatización llega hasta el borrador.

**Stack propuesto.** Python 3.12 + Flask (blueprints, igual que VALAC), Supabase (Postgres + Storage + Auth), TailwindCSS para el admin, un worker de jobs programados (APScheduler o cron de Railway/Render) y la Gmail API vía OAuth.

## 2. Proceso actual y puntos de intervención

De los 9 pasos del proceso, 7 dejan rastro en Gmail o en FedEx y se pueden automatizar; Gil solo debe intervenir en los pasos 7 y 8.

| # | Paso | Evidencia hoy | Automatización | Interviene Gil |
| --- | --- | --- | --- | --- |
| 1 | Compra en Nivoda | Correo "Orden de compra de Nivoda: NIV-AAMM-XXXXXXXX" (support@nivoda.com) | Total | No |
| 2 | Proforma | Correo "Factura proforma generada para su pedido de pago anticipado" (invoicing@nivoda.com) | Total | No |
| 3 | Pago | Transferencia BBVA; Nivoda manda "Factura NL-XXXXXXXXX de Nivoda" con "Factura Pagada" y PDF adjunto | Total si BBVA notifica por correo; si no, subir captura | Solo si no hay notificación |
| 4 | Control de calidad | Correo "ACCIÓN REQUERIDA - Confirmación de Control de Calidad…" | Alerta | Sí, si Nivoda pide confirmar |
| 5 | Envío | Correo "Confirmación de envío directo - DD-MM-AAAA \<guía>" y "Actualización de envío de Nivoda - FEDEX \<guía>" | Total | No |
| 6 | Documentos | Factura comercial (COMMERCIAL\_INVOICE\_\*.pdf), certificado, comprobantes, INE, CSF | Casi total | No |
| 7 | Llegada a Toluca | Rastreo FedEx: estado de aduana / retenido | Detecta y arma borrador | **Sí: enviar correo con .zip** |
| 8 | Requerimientos de FedEx | Respuesta de rosalba.martinez@ / lgarcia5@fedex.com en el hilo de la guía | Alerta + sugerencia | **Sí: responder** |
| 9 | Liberación y entrega | Rastreo FedEx: liberado / entregado | Total | No |

El paso 4 es nuevo en la v1: los correos de control de calidad de Nivoda piden acción y hoy se pueden perder entre los demás.

## 3. Arquitectura general

Todo entra por dos puertas, Gmail y la FedEx Track API; un worker convierte esos datos en estados y documentos dentro de Supabase, y solo un borrador de Gmail llega a Gil para su clic.

&#91;embedded content: arquitectura · 3 fuentes, 1 worker, 3 salidas\]

El ciclo se cierra solo: cuando FedEx responde en el hilo, el correo vuelve a entrar por Gmail y el worker lo convierte en una alerta. Dashboard y alertas leen de Supabase; ninguno escribe en FedEx ni en Nivoda.

## 4. Máquina de estados por diamante

Cada piedra pasa por 11 estados; solo AT\_CUSTOMS, CUSTOMS\_HOLD y DOCS\_PENDING encienden `action_required` y mandan alerta.

&#91;embedded content: estados de una piedra · 11 estados, 3 con acción\]

**Reglas de implementación**

1. Las transiciones viven en un diccionario `TRANSITIONS = {(estado_actual, evento): nuevo_estado}` en `domain/states.py`. Un evento que no tiene transición válida se registra en `stone_events` y no cambia el estado.
2. Los estados solo avanzan: un scan viejo de FedEx que llega tarde no regresa una piedra de `RELEASED` a `IN_TRANSIT`. Excepción: `CUSTOMS_HOLD` puede aparecer desde `IN_TRANSIT`, `AT_CUSTOMS` o `DOCS_SENT`, porque FedEx puede retener antes de que mandes nada.
3. Al entrar a `AT_CUSTOMS` se corre `package_ready()`: si falta algo, la piedra pasa a `DOCS_PENDING`; si todo está, se crea el borrador y se queda en `AT_CUSTOMS` con alerta.
4. `DOCS_SENT` se detecta solo: `poll_gmail` ve un mensaje tuyo en `SENT` dentro del hilo de esa guía con adjuntos.
5. `action_reason` se escribe en cada transición con acción ("Enviar documentos a FedEx", "FedEx pide: comprobante de pago", "Falta certificado") y se borra al salir del estado.
6. Estados laterales fuera del diagrama: `QC_PENDING` (Nivoda pide confirmar control de calidad, con acción) y `CANCELLED` (devolución o pedido cancelado).

## 5. Esquema de base de datos (Supabase)

Cinco tablas bastan: `stones` es la fila del dashboard; las demás cuelgan de ella. Los montos van en `numeric(12,2)` y en USD; las fechas, en `timestamptz`.

```sql
-- 1. Una fila por diamante (= una fila del dashboard)
create table stones (
  id               uuid primary key default gen_random_uuid(),
  nivoda_order     text unique not null,      -- NIV-2611-17472631-1
  nivoda_invoice   text,                      -- NL-306195041
  proforma         text,                      -- PF-17472631
  shape            text,                      -- Oval, Princess, Round
  carat            numeric(5,2),
  color            text,
  clarity          text,
  lab              text check (lab in ('GIA','IGI','HRD')),
  cert_number      text,                      -- 2567717179 / LG844648782
  origin           text check (origin in ('natural','lab_grown')),
  country_origin   text,                      -- IN
  hs_code          text,                      -- 7102.39.01 / 7104.91.01
  price_usd        numeric(12,2),             -- 1164.50
  shipping_usd     numeric(12,2),             -- 24.99
  invoice_total    numeric(12,2),             -- 1189.49
  paid_total       numeric(12,2) default 0,   -- suma de payment_allocations
  tracking_number  text,                      -- 385527340823
  customs_port     text,                      -- Toluca
  status           text not null default 'ORDERED',
  action_required  boolean default false,
  action_reason    text,                      -- texto corto para el dashboard
  fedex_thread_id  text,                      -- hilo de Gmail con FedEx
  created_at       timestamptz default now(),
  updated_at       timestamptz default now()
);

-- 2. Historial de estados (auditoría + línea de tiempo)
create table stone_events (
  id         bigserial primary key,
  stone_id   uuid references stones(id) on delete cascade,
  from_status text,
  to_status   text,
  source     text,      -- gmail | fedex_api | manual | system
  ref_id     text,      -- id del mensaje o del scan de FedEx
  payload    jsonb,
  created_at timestamptz default now()
);

-- 3. Documentos en Supabase Storage
create table documents (
  id          uuid primary key default gen_random_uuid(),
  stone_id    uuid references stones(id) on delete cascade,
  kind        text check (kind in ('nivoda_invoice','commercial_invoice','proforma',
                'certificate','payment_receipt','order_confirmation','art54_letter',
                'ine','csf','zip_package')),
  storage_path text not null,   -- stones/<nivoda_order>/<archivo>
  sha256      text,
  source      text,             -- gmail | upload | generated | lab_site
  gmail_message_id text,
  created_at  timestamptz default now()
);

-- 4. Pagos y su aplicación a pedidos (resuelve el pago partido)
create table payments (
  id          uuid primary key default gen_random_uuid(),
  bank        text default 'BBVA',
  amount_usd  numeric(12,2) not null,
  paid_at     timestamptz,
  beneficiary text,             -- Nivoda Limited
  reference   text,
  receipt_doc uuid references documents(id)
);

create table payment_allocations (
  payment_id uuid references payments(id),
  stone_id   uuid references stones(id),
  amount_usd numeric(12,2) not null,
  note       text,              -- "saldo a favor de pedido anterior"
  primary key (payment_id, stone_id)
);

-- 5. Correos ya procesados (idempotencia)
create table processed_messages (
  gmail_message_id text primary key,
  parser     text,
  stone_id   uuid references stones(id),
  result     text,              -- ok | ignored | error
  error      text,
  processed_at timestamptz default now()
);
```

INE y CSF se guardan una sola vez en `storage/static/` y se copian al .zip; en `documents` solo se registra la copia del paquete. `payment_allocations` es la tabla clave: una transferencia de USD 1,010.39 puede repartirse entre pedidos y una factura puede cubrirse con dos transferencias.

## 6. Integraciones

Dos APIs hacen el 90% del trabajo, Gmail y FedEx Track; certificados y BBVA se resuelven con descarga o con notificaciones por correo.

### 6.1 Gmail API (fuente principal de eventos)

1. En Google Cloud Console crea un proyecto, habilita **Gmail API** y una pantalla de consentimiento OAuth en modo **"In production"** (sin verificar, uso personal). En modo "Testing" el refresh token caduca a los 7 días y el worker deja de leer Gmail cada semana.
2. Scopes mínimos: `gmail.readonly` (leer correos y adjuntos) y `gmail.compose` (crear borradores). No pidas `gmail.send`: el envío lo haces tú desde Gmail.
3. Guarda el `refresh_token` cifrado en Supabase (tabla `secrets` o Supabase Vault).
4. Consulta incremental: guarda el último `historyId` y usa `users.history.list`; si caduca, vuelve a `users.messages.list` con `q="from:(nivoda.com OR fedex.com) newer_than:3d"`.
5. Para adjuntos: `users.messages.attachments.get` → base64url → bytes → Supabase Storage.
6. Para borradores en el mismo hilo: `users.drafts.create` con `threadId` y los headers `In-Reply-To` y `References` del último mensaje del hilo; los adjuntos van en un MIME multipart.

### 6.2 FedEx Track API

1. Crea una cuenta en el portal de desarrolladores de FedEx y un proyecto con la **Track API** (primero en sandbox, luego producción). Verifica en el portal los límites y el proceso de aprobación vigentes.
2. Autenticación OAuth 2.0 *client credentials*: `POST /oauth/token` → token de unos 60 minutos, cachéalo.
3. Consulta: `POST /track/v1/trackingnumbers` con `includeDetailedScans: true` y hasta 30 guías por llamada.
4. Guarda cada scan nuevo en `stone_events` con `source='fedex_api'` y su `ref_id` (fecha + código de evento) para no duplicar.
5. Mapea los eventos a estados con una tabla de reglas (sección 7.3), no con `if` sueltos: FedEx cambia sus textos.

**Plan B si FedEx tarda en aprobar el acceso:** las notificaciones de rastreo por correo de FedEx (se activan por guía en fedex.com) llegan a Gmail y se parsean como un correo más.

### 6.3 Certificados

| Laboratorio | Cómo obtenerlo | Nota |
| --- | --- | --- |
| GIA | Report Check (reportcheck.gia.edu) con el número; descarga del PDF "facsimile" | GIA entrega la copia digital como facsimile; es la que se usa |
| IGI | Verificación de reporte en igi.org con el número (LG… para laboratorio) | El prefijo LG confirma diamante de laboratorio |
| Nivoda | Botón de certificado en el pedido / enlace en los correos | Fuente más estable si los sitios de laboratorio bloquean descargas |

Empieza con descarga manual asistida: el sistema muestra el enlace exacto y un botón "subir certificado". Automatiza la descarga solo si los términos del sitio lo permiten y resulta estable.

### 6.4 BBVA (comprobantes de pago)

BBVA México no tiene API pública para personas físicas. Dos opciones:

1. **Recomendada:** activa en la app de BBVA las notificaciones por correo de transferencias internacionales. Un parser lee monto, beneficiario y fecha.
2. **Respaldo:** subida manual de la captura desde el dashboard (móvil), con OCR (Tesseract o un LLM) para extraer monto, fecha y beneficiario y proponer la asignación al pedido.

### 6.5 Alertas

- **Push:** ntfy.sh o Pushover (lo más simple; una petición HTTP).
- **WhatsApp:** WhatsApp Cloud API de Meta con una plantilla aprobada; solo para estados con acción requerida.

## 7. Parsers de correos

Cada tipo de correo tiene un parser propio que se elige por remitente + asunto, extrae campos con regex y emite un evento; nunca cambia el estado directamente. Los asuntos de abajo son los reales de tu buzón (nov–dic 2026).

### 7.1 Registro de parsers

| Parser | Remitente | Patrón de asunto (regex) | Extrae | Evento |
| --- | --- | --- | --- | --- |
| `nivoda_order` | support@nivoda.com | `^Orden de compra de Nivoda: (NIV-\d{4}-\d+)` | pedido, forma, ct, color, pureza, lab + número, precio, envío, total | `ORDER_CREATED` |
| `nivoda_proforma` | invoicing@nivoda.com | `^Factura proforma generada` | PF-XXXXXXXX, monto, PDF | `PROFORMA_ISSUED` |
| `nivoda_pay_reminder` | invoicing@nivoda.com | `^Atención — pague la factura` | factura, monto pendiente | `PAYMENT_REMINDER` |
| `nivoda_invoice` | invoicing@nivoda.com | `^Factura (NL-\d+) de Nivoda` | NL-XXXXXXXXX, "Factura Pagada" sí/no, PDF | `INVOICE_PAID` / `INVOICE_ISSUED` |
| `nivoda_qc` | support@nivoda.com | `^ACCIÓN REQUERIDA - Confirmación de Control de Calidad.*?(LG\d+\|\d{9,10})` | número de certificado | `QC_ACTION` |
| `nivoda_ship_direct` | support@nivoda.com | `^Confirmación de envío directo - [\d-]+ (\d{12})` | guía FedEx | `SHIPPED` |
| `nivoda_ship_update` | support@nivoda.com | `^Actualización de envío de Nivoda - FEDEX (\d{12})` | guía, pedido | `SHIPPED` |
| `nivoda_tracking_change` | support@nivoda.com | `^Cambio de número de seguimiento - (\S+) a (\S+)` | guía vieja → nueva | `TRACKING_CHANGED` |
| `fedex_reply` | \*@fedex.com | hilo cuyo asunto contiene una guía conocida | texto del requerimiento, adjuntos | `FEDEX_REQUEST` |
| `bbva_transfer` | notificaciones BBVA | por definir con el primer correo real | monto USD, beneficiario, fecha, referencia | `PAYMENT_SENT` |

### 7.2 Reglas de los parsers

1. **Idempotencia:** antes de parsear, busca el `gmail_message_id` en `processed_messages`; si ya existe, salta.
2. **Llave de unión:** el pedido `NIV-…` une orden, QC y envío; la factura `NL-…` y el número de certificado sirven de respaldo cuando el correo no trae el pedido.
3. **Campos del cuerpo:** usa el `plaintextBody`. Ejemplo real de orden: `Oval 0.80ct G VS2 - EX VG None`, `GIA 2567717179`, `Precio total … USD 1164.50`, `Gastos de envio: | USD 24.99`, `Total: | USD 1189.49`.
4. **Origen natural vs. laboratorio:** certificado que empieza con `LG` → `lab_grown`; GIA sin prefijo de laboratorio → `natural`. Confírmalo con el texto de la factura comercial ("Polished Natural Diamond" vs "Lab Grown").
5. **Fallo de parseo:** guarda `result='error'` y crea una alerta "revisar correo" con el enlace; no adivines campos.
6. **Pruebas:** guarda los cuerpos de 3–5 correos reales por tipo como fixtures (`tests/fixtures/`) y prueba cada parser contra ellos con pytest.

### 7.3 Mapeo de eventos FedEx a estados

Tabla de reglas en código (`fedex_rules.py`): código o texto del evento → estado. Empieza con estos y agrega conforme aparezcan:

| Evento FedEx (aprox.) | Estado del sistema |
| --- | --- |
| Picked up / Left FedEx origin facility | `IN_TRANSIT` |
| Arrived at FedEx location, Toluca / at destination sort facility | `AT_CUSTOMS` |
| Clearance delay / International shipment release – import pending / Importer ID required | `CUSTOMS_HOLD` |
| International shipment release – Import / Released | `RELEASED` |
| On FedEx vehicle for delivery | `OUT_FOR_DELIVERY` |
| Delivered | `DELIVERED` |

Los textos exactos de FedEx se confirman con las primeras respuestas reales de la API; guárdalas todas en `stone_events.payload` para afinar las reglas.

## 8. Generación de documentos

El sistema produce tres cosas por piedra: la carta Art. 54 (solo si FedEx o la aduana la piden, o si es natural), el .zip con nombre estándar y el borrador de correo en el hilo de FedEx.

### 8.1 Carta Art. 54

1. Plantilla `.docx` con marcadores Jinja (`{{ tracking_number }}`, `{{ invoice_number }}`, `{{ invoice_date }}`, `{{ description }}`, `{{ hs_code }}`) renderizada con `docxtpl`.
2. La firma es un PNG con fondo transparente guardado una sola vez en `storage/static/firma.png`; `docxtpl.InlineImage` la inserta a unos 2.9 cm de alto.
3. Conversión a PDF con LibreOffice headless (`soffice --headless --convert-to pdf`) dentro del contenedor del worker.
4. Textos por tipo de piedra:

| Campo | Natural | Laboratorio |
| --- | --- | --- |
| Nombre de la mercancía | Diamante natural tallado y pulido, sin montar ni engarzar | Diamante sintético (cultivado en laboratorio) tallado y pulido, sin montar ni engarzar |
| Fracción | 7102.39.01 | 7104.91.01 |
| Uso | Insumo para la fabricación y comercialización de joyería (uso no industrial) | Igual |
| Lugar | Progreso de Obregón, Hidalgo (domicilio fiscal de la CSF) | Igual |
| Destinatario | C. Titular de la Aduana de `{{ customs_port }}` | Igual |

5. Regla de seguridad: la carta se genera como borrador y en el dashboard dice "revisar antes de enviar". Se firma bajo protesta, así que Gil la abre al menos una vez por piedra.

### 8.2 Paquete .zip

Nombre: `<guía>_<Forma>_<ct>ct_<LAB>-<certificado>.zip` (ej. `385753121814_Princess_1.60ct_IGI-LG844648782.zip`). Contenido:

| Archivo | Origen | Obligatorio |
| --- | --- | --- |
| `Factura_<NL>_Nivoda.pdf` | Adjunto de Gmail (`nivoda_invoice`) | Sí |
| `Factura_Comercial_<NL-MX>.pdf` | Adjunto de Gmail o descarga en Nivoda | Sí |
| `Certificado_<LAB>_<num>.pdf` | Sección 6.3 | Sí |
| `Comprobante_Pago.pdf` | Comprobantes BBVA de `payment_allocations`, unidos con `pypdf` | Sí |
| `INE_Gilberto_Valencia_Acosta.jpg` | `storage/static/` | Sí |
| `CSF_Gilberto_Valencia_Acosta.pdf` | `storage/static/` (actualizar cada mes) | Sí |
| `Carta_Art54.pdf` | 8.1 | Solo natural o si la piden |
| `DESCRIPCION.txt` | Generado desde `stones` | Sí |

Antes de armarlo, una validación (`package_ready()`) revisa que estén todos los obligatorios y que `paid_total == invoice_total`. Si falta algo, el estado se queda en `DOCS_PENDING` con la lista exacta de faltantes.

### 8.3 Borrador de correo a FedEx

Plantilla Jinja corta (la que ya usas), creada con `users.drafts.create` en el hilo de la guía si ya existe. Si no, se crea uno nuevo a `rosalba.martinez@fedex.com` con asunto = número de guía. El cuerpo menciona guía, descripción, valor, factura, lista de adjuntos, el RFC VAAG980220GY9 y la petición de despacho simplificado. El .zip va adjunto; si pasa de 20 MB, se adjuntan los PDF sueltos.

## 9. Jobs y orquestación

Cinco jobs programados mueven todo el sistema; cada uno es idempotente, así que repetirlo no duplica nada.

| Job | Frecuencia | Qué hace | Escribe en |
| --- | --- | --- | --- |
| `poll_gmail` | Cada 10 min (6:00–23:00) | Lee correos nuevos de nivoda.com, fedex.com y BBVA; corre el parser que toca; baja adjuntos | `processed_messages`, `documents`, `stone_events` |
| `poll_fedex` | Cada 2 h por guía activa (cada 30 min en `AT_CUSTOMS`/`CUSTOMS_HOLD`) | Consulta la Track API y guarda los scans nuevos | `stone_events` |
| `advance_states` | Tras cada poll | Aplica la máquina de estados (sección 4) a los eventos nuevos, recalcula `action_required` y dispara alertas | `stones`, `stone_events` |
| `build_package` | Al entrar a `AT_CUSTOMS` o con un clic | Corre `package_ready()`, genera la carta si aplica, arma el .zip y crea el borrador en Gmail | `documents`, Storage, Gmail |
| `daily_digest` | 8:30 todos los días | Resumen push: piedras por estado, acciones pendientes, días en aduana | — |

**Flujo de un evento, paso a paso**

1. `poll_gmail` encuentra "Confirmación de envío directo - 30-11-2026 385527340823".
2. El parser `nivoda_ship_direct` emite `SHIPPED {tracking: 385527340823}` y busca la piedra por el pedido en el cuerpo.
3. `advance_states` cambia la piedra de `PAID` a `SHIPPED` y la agrega a la lista de `poll_fedex`.
4. `poll_fedex` ve "Arrived at FedEx location – Toluca" → evento → estado `AT_CUSTOMS`.
5. `build_package` arma el .zip y el borrador; `action_required=true`, motivo "Enviar documentos a FedEx" → push al celular.
6. Gil abre el borrador en Gmail y lo envía. `poll_gmail` ve el mensaje en `SENT` dentro del hilo → `DOCS_SENT`.
7. FedEx contesta pidiendo algo → `fedex_reply` → `FEDEX_REQUEST` → alerta con el texto del requerimiento.
8. La Track API marca "Released" → `RELEASED`, y luego "Delivered" → `DELIVERED`.

**Infraestructura mínima.** Un solo servicio en Railway o Render con dos procesos: `web` (Flask) y `worker` (APScheduler con un job store en Postgres para no repetir ejecuciones si se reinicia). El contenedor del worker necesita LibreOffice para la carta. Supabase hospeda la base, Storage y Auth. Costo esperado: plan gratuito o de unos pocos dólares al mes.

## 10. Dashboard y alertas

Una sola pantalla, ordenada para que lo que necesita a Gil quede arriba: primero las piedras con acción pendiente, luego las que están en camino y al final las cerradas.

### 10.1 Vista principal (`/envios`)

- **Barra superior:** tres contadores: "Requieren acción", "En tránsito", "Entregadas este mes".
- **Tabla, una fila por piedra:** foto/forma · ct · color/pureza · lab + número · natural/lab · guía (enlace a FedEx) · estado (chip de color) · días en el estado actual · motivo de acción · botones.
- **Colores de estado:** gris = esperando a terceros; azul = en movimiento; rojo = acción de Gil; verde = entregado.
- **Botones por fila:** "Ver documentos" · "Abrir borrador en Gmail" · "Descargar .zip" · "Subir comprobante" · "Marcar como enviado" (por si mandaste el correo desde otra cuenta).
- **Filtros:** estado, natural/lab, mes de compra.

### 10.2 Vista de detalle (`/envios/<id>`)

- Línea de tiempo con cada `stone_event`: fecha, fuente (Gmail/FedEx/manual) y texto.
- Checklist de documentos de `package_ready()` con ✓ / ✗ y un botón de subir por cada faltante.
- Pagos asignados: lista de transferencias con monto y nota, y el total contra la factura (en verde si cuadra).
- Enlaces directos: pedido en Nivoda, hilo en Gmail, rastreo FedEx, verificación del certificado.

### 10.3 Reglas de alerta

| Condición | Canal | Mensaje de ejemplo |
| --- | --- | --- |
| Entra a `AT_CUSTOMS` con paquete listo | Push + WhatsApp | "385527340823 (Oval 0.80ct) llegó a Toluca. Borrador listo en Gmail." |
| Entra a `AT_CUSTOMS` y falta un documento | Push | "Falta comprobante de pago para 385866802913." |
| `FEDEX_REQUEST` | Push + WhatsApp | "FedEx pide: comprobante de pago. Hilo 385527340823." |
| `QC_ACTION` de Nivoda | Push | "Nivoda pide confirmar control de calidad de LG847630089." |
| Más de 48 h en `CUSTOMS_HOLD` sin respuesta tuya | Push (recordatorio diario) | "Día 3 en aduana; el almacenaje ya corre." |
| Factura no pagada a 2 días del vencimiento | Push | "NL-306195975 vence el 30/11." |

Las alertas se deduplican por piedra + motivo: el mismo motivo no se repite en menos de 12 h.

### 10.4 Acceso

Supabase Auth con tu correo (magic link) y Row Level Security activado aunque seas el único usuario. La vista móvil es la prioridad: casi todo lo vas a revisar desde el celular.

## 11. Reglas de negocio y casos borde

Cada caso de abajo ya pasó en noviembre de 2026; el sistema debe tratarlos como normales, no como errores.

| Caso | Ejemplo real | Regla del sistema |
| --- | --- | --- |
| Pago partido entre transferencias | Factura NL-306195041 de USD 1,189.49 = USD 1,010.39 (9 nov) + USD 179.10 (23 nov) | `payment_allocations` admite N pagos por piedra; `paid_total` es la suma; la nota explica el saldo a favor |
| Transferencia anterior al pedido | USD 1,010.39 del 9 nov para un pedido del 20 nov | Permitir asignar un pago a un pedido posterior; mostrar la nota en el comprobante |
| Total de factura ≠ precio de la piedra | USD 1,164.50 + USD 24.99 de envío = USD 1,189.49 | Guardar `price_usd`, `shipping_usd` e `invoice_total` por separado; la carta usa el valor de la factura comercial |
| Factura comercial sin RFC | "Tax ID#: pending" en NL-MX26112602253 | El RFC siempre va en el cuerpo del correo a FedEx; registrar un aviso en la piedra |
| Proforma vs. factura final | PF-17472631 → NL-306195041 | La proforma nunca entra al .zip; si no hay factura final, la piedra no pasa de `PAID` |
| Diamante de laboratorio | IGI LG844648782 | `origin='lab_grown'`, fracción 7104.91.01, sin carta Art. 54 salvo que la pidan |
| Diamante natural | GIA 2567717179 | `origin='natural'`, fracción 7102.39.01, la carta Art. 54 va en el paquete por defecto |
| Cambio de guía | "Cambio de número de seguimiento - 72490807780 a 22348922" | Actualizar `tracking_number`, conservar la anterior en `stone_events` |
| FedEx propone agente externo | Carta de tránsito y formato DICEX para despacho con agente | Alerta especial "FedEx propone agente externo"; nunca generar esas cartas sin que Gil lo decida |
| Varias piedras llegan juntas | Princesa y redondo con guías distintas el mismo día | Un .zip y un correo por guía; nunca juntar guías en un solo correo |
| Valor cerca del límite del despacho simplificado | Envíos de USD 1,000–2,500 | Mostrar el valor contra el límite vigente; alertar si una compra se acerca o lo pasa |
| Correo no reconocido de Nivoda | Formato nuevo | `processed_messages.result='ignored'` + listado semanal para crear su parser |

**Regla de oro:** si falta un dato, el sistema lo pide; nunca rellena un campo que vaya en una carta firmada bajo protesta.

## 12. Seguridad, repo y plan de implementación

### 12.1 Seguridad

- El sistema guarda INE, CSF, RFC y firma: Supabase Storage en un bucket **privado**, con URLs firmadas de 10 minutos y nunca públicas.
- La firma (`firma.png`) solo la lee el worker al generar la carta; la carta se queda como borrador hasta que la revises.
- Secretos (OAuth de Gmail, credenciales de FedEx, token de WhatsApp) en variables de entorno del host o en Supabase Vault, nunca en el repo.
- Scopes de Gmail mínimos (`readonly` + `compose`); sin `send`.
- RLS activado en todas las tablas; la `service_role` key solo la usa el worker.
- Respaldo semanal de la base y de Storage (export de Supabase o `pg_dump` programado).

### 12.2 Estructura del repo

```
valac-imports/
├── app/
│   ├── __init__.py            # create_app()
│   ├── config.py
│   ├── blueprints/
│   │   ├── dashboard/         # /envios, /envios/<id>
│   │   ├── uploads/           # comprobantes, certificados
│   │   └── auth/
│   ├── domain/
│   │   ├── states.py          # máquina de estados (sección 4)
│   │   ├── rules.py           # package_ready(), reglas de alerta
│   │   └── fedex_rules.py     # evento FedEx → estado
│   ├── integrations/
│   │   ├── gmail_client.py
│   │   ├── fedex_client.py
│   │   ├── storage.py
│   │   └── notify.py          # ntfy / WhatsApp
│   ├── parsers/
│   │   ├── base.py            # registro + interfaz Parser
│   │   ├── nivoda_order.py
│   │   ├── nivoda_invoice.py
│   │   ├── nivoda_shipping.py
│   │   ├── nivoda_qc.py
│   │   ├── fedex_reply.py
│   │   └── bbva_transfer.py
│   ├── documents/
│   │   ├── art54.py           # docxtpl + soffice
│   │   ├── package.py         # zip
│   │   └── email_draft.py
│   └── templates/             # Jinja: dashboard, carta, correo
├── worker/
│   └── scheduler.py           # APScheduler: poll_gmail, poll_fedex, …
├── migrations/                # SQL de Supabase
├── tests/
│   ├── fixtures/              # correos reales anonimizados
│   └── test_parsers.py
├── Dockerfile                 # incluye LibreOffice
└── pyproject.toml
```

### 12.3 Plan por fases

| Fase | Entregable | Hecho cuando | Esfuerzo |
| --- | --- | --- | --- |
| 0. Fundamentos | Repo, Supabase con las tablas, Flask con login, OAuth de Gmail funcionando | Puedes listar tus correos de Nivoda desde un script | 1 tarde |
| 1. Lectura de Nivoda | Parsers de orden, factura y envío; tabla `stones` llenándose sola | Las piedras de noviembre aparecen con su estado correcto | 1 fin de semana |
| 2. Documentos | Descarga de adjuntos, subida de certificados y comprobantes, `package_ready()`, .zip | El .zip del oval 0.80 ct sale idéntico al que armamos a mano | 1 fin de semana |
| 3. FedEx | Track API (o plan B por correo), reglas de estado, alerta de llegada a Toluca | Te llega el push cuando una guía entra a aduana | 1 fin de semana |
| 4. Borrador y carta | Carta Art. 54 con firma, borrador en el hilo de Gmail, detección de respuestas de FedEx | Un clic en Gmail envía todo y el estado pasa a `DOCS_SENT` | 2–3 tardes |
| 5. Pulido | Pagos partidos, digest diario, WhatsApp, vista móvil | Una semana entera sin abrir Nivoda ni el rastreo | Continuo |

**Cómo se usa este documento:** es la especificación completa. `CLAUDE.md` en la raíz del repo resume las reglas y el orden de trabajo y apunta aquí para el detalle de cada fase.
