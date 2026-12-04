# PROGRESS.md: valac-imports

## Preparacion para main / Heroku (4 dic 2026)

- Gil autoriza integrar y publicar en `main`; el despliegue lo ejecuta el mismo. No se cambian buildpacks, configuracion de Heroku, planes ni cantidad de dynos. El proceso `worker` declarado en `Procfile` no se escala.
- Dependencias de imports declaradas en `requirements.txt`: APScheduler, docxtpl, python-docx, pypdf y google-auth-oauthlib. Se conserva Python 3.12 y el arranque Gunicorn existente.
- Validacion previa a integracion: 263 tests pasan y 1 omitido por LibreOffice; `pip check` sin conflictos en el entorno aislado. Sintaxis Python 3.12 validada en 54 archivos; la ejecucion fue en Python 3.14, no una certificacion del build de Heroku.
- Logging de transporte limitado a WARNING tanto al importar la app Flask como al crear el cliente privado. El arranque ya no configura DEBUG global.
- Rearmar un paquete incompleto muestra los faltantes sin HTTP 500 ni mensaje de exito. Se permite adjuntar una proforma sin usarla para sustituir facturas obligatorias.
- Sin un worker en ejecucion no hay polls ni digest automaticos. Se puede mantener el worker local o usar las acciones manuales del dashboard; no se inicia un scheduler dentro del proceso web.
- Heroku usa `heroku-24` con `heroku/python`: el Dockerfile no se usa en ese despliegue. Generar cartas PDF requiere `soffice`; no se instala ni se da por disponible con este cambio.
- La recuperacion historica compartida llego a descargar 175 correos y reporto un enlace `url_not_allowed`, pero no incluye resumen final. No se puede afirmar que termino ni que recupero todos los PDF. Los dominios no verificados siguen bloqueados.
- No se invalido, roto ni modifico ninguna credencial. La clave expuesta en logs sigue pendiente de revocacion por el propietario; suprimir DEBUG no la invalida.

## Actualización: documentos y dashboard (4 dic 2026)

- El rastreo 17TRACK se validó con una guía real y se publicó en `origin/fecture/CreateDiamondTracker` hasta `9c7cbd7`, por autorización expresa de Gil. No se desplegó Heroku.
- Dashboard: últimos 30 días por fecha del evento de compra (zona horaria configurada), no por fecha de importación; selección automática de estado, origen, periodo o mes, con URL navegable.
- Resumen y gráficas responden a los mismos filtros. El timeline de cada envío muestra solo hitos documentados, nunca pasos inferidos por el estado final.
- Las tarjetas enlazan facturas, certificado, proforma, comprobante y paquete disponibles. Los pendientes antiguos siguen señalados aunque queden fuera del periodo.
- Biblioteca privada de INE/CSF accesible desde Configuración y expediente; la firma solo se muestra como disponible, no se expone para descarga.
- Recuperación documental: `recover_documents` descarga adjuntos PDF y enlaces explícitos admitidos, incluso de correos ya procesados. No repite transiciones, alertas, pagos ni borradores. La ingesta nueva también recupera documentos.
- Descargas limitadas a HTTPS y hosts admitidos, con cada redirección validada, PDF comprobado y límite de 15 MB. Las asociaciones ambiguas y documentos que requieren login se reportan, no se asignan por suposición.
- Los dumps antiguos contienen texto extraído, no los PDF originales: para recuperar esos archivos se necesita Gmail. No se descargan identificaciones personales de correos.
- La validación del agente usa un entorno aislado Python 3.14 en la sesión: el venv Python 3.12 original no arranca dentro del sandbox. No se cambió la versión del proyecto ni se accedió a credenciales o documentos reales para probar.
- Suite integrada: 254 tests en verde y 1 omitido (LibreOffice no disponible), más validación del filtrado JavaScript y revisión visual del HTML con datos dummy. Pendiente repetir en el Python 3.12 local del usuario.
- La última INE subida (PDF o imagen) se selecciona mediante un marcador privado, sin borrar archivos anteriores. Sin marcador se conserva la compatibilidad con los documentos ya existentes.

### Recuperar históricos una vez y usar el dashboard

```powershell
.\venv\Scripts\python.exe -m valac_imports.scripts.recover_documents --source gmail --since 2026-11-01 --max 500 --dry-run
.\venv\Scripts\python.exe -m valac_imports.scripts.recover_documents --source gmail --since 2026-11-01 --max 500
.\venv\Scripts\python.exe -m pytest -q tests/imports
$env:IMPORTS_DEMO='0'; .\venv\Scripts\python.exe run_waitress.py
.\venv\Scripts\python.exe -m valac_imports.worker
```

Los dos últimos comandos van en terminales separadas; abre http://localhost:5000/admin/envios/.
INE, CSF y firma se cargan manualmente una sola vez en `/admin/envios/config`.
Un documento disponible no implica que el paquete esté completo: pagos y datos legales siguen validados por `package_ready()`.

## Resumen inicial (2 dic 2026)

1. **Funciona (con mocks y datos sintéticos):** parsers de Nivoda y FedEx, máquina de estados, engine idempotente, backfill `--dry-run`, intake de adjuntos, `package_ready()`, .zip estándar, pago partido, cliente FedEx Track API + reglas, carta Art. 54 (.docx), borrador MIME en el hilo, dashboard `/admin/envios`, worker APScheduler y digest diario.
2. **Tests:** 160 en verde, 1 saltado (PDF real de la carta: falta LibreOffice). `.\venv\Scripts\python.exe -m pytest -q tests/imports`.
3. **Demo local sin credenciales:** `$env:IMPORTS_DEMO='1'; .\venv\Scripts\python.exe run_waitress.py` → http://127.0.0.1:5000/admin/envios/ (login admin).
4. **Falta (credenciales):** Gmail OAuth, `SUPABASE_SERVICE_ROLE_KEY` + migración 010, FedEx Track API. Sin ellas, nada corre contra datos reales.
5. **Falta (validación real):** los regex de los parsers y las reglas de FedEx se basan en ejemplos de la arquitectura; hay que ajustarlos con correos y scans reales.
6. **Falta:** parser `bbva_transfer` (sin correo real), UI para asignar un pago existente a otra piedra, PDF real de la carta (LibreOffice), `docker build`, Tailwind en el dashboard.
7. **🔴 Urgente:** el `.env` con secretos vigentes está en el historial de un repo **público** (`AUDIT.md` §6).
8. **Mañana, primero:** (a) hacer privado el repo y rotar secretos (`BLOCKERS.md` §1);
9. (b) Gmail OAuth + `backfill --dry-run --since 2026-11-01` real y revisar "Correos a revisar" (`BLOCKERS.md` §2);
10. (c) service_role + migración 010 + llaves FedEx; luego `track <guía>` con guías reales (`BLOCKERS.md` §3–4).

## Cómo correrlo (5 comandos)

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/imports                                  # tests
.\venv\Scripts\python.exe -m valac_imports.scripts.backfill --dry-run --source fixtures # demo backfill
.\venv\Scripts\python.exe -m valac_imports.scripts.track 385527340823                  # dónde va una guía (FedEx)
$env:IMPORTS_DEMO='1'; .\venv\Scripts\python.exe run_waitress.py                        # dashboard demo /admin/envios
.\venv\Scripts\python.exe -m valac_imports.worker --once                               # jobs una vez (requiere Supabase)
```

## Decisiones globales

- **Dónde vive:** el repo es la app Flask de VALAC → paquete autocontenido `valac_imports/`. Fuera de él solo cambia: registro del blueprint en `valac_jewelry/__init__.py`, `requirements.txt`, `Procfile` (`worker`), `.gitignore` y `migrations/010_imports_schema.sql`.
- **Branch:** desarrollo en `fecture/CreateDiamondTracker`. El 4 dic Gil autorizo integrar y publicar en `main`; el mismo hara el despliegue. No hacer push al remoto de Heroku ni activar dynos.
- **Arnés:** agente de VS Code (no Claude Code).
- **Seguimiento FedEx:** FedEx no manda correos de rastreo. La Track API oficial exige un número de cuenta de envío FedEx (Gil no tiene) y fedex.com bloquea navegadores automatizados (Akamai → falso "can't find that tracking number"; probado con Playwright y Chrome real). Por eso, por defecto (`FEDEX_TRACKER=17track`), `integrations/track17.py` usa la API de 17TRACK (carrier FedEx = 100003): registra cada guía una vez y lee sus eventos, que traen el texto original de FedEx, así que `fedex_rules` aplica igual. 17TRACK refresca cada 6–12 h (aceptado por Gil); el poll local lee cada 20 min de la aduana a la entrega (2 h antes) sin gastar cupo. `FEDEX_TRACKER=api` vuelve a la API oficial sin cambiar nada más. `stones` guarda `last_scan_desc`, `last_scan_location`, `last_scan_at` y `estimated_delivery` para mostrar dónde va cada guía.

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
  - **Factura Nivoda (formato real, captura del 3 dic):** el cuerpo solo dice "Factura Pagada" + número NL-; el pedido, el certificado y el total vienen **en el PDF adjunto** (`NL-<n>.pdf`). `nivoda_invoice` y `nivoda_proforma` tienen `wants_attachments=True`: el engine baja los PDF por la API de Gmail antes de parsear y lee cuerpo + texto del PDF (`pypdf`). El monto es opcional (si no aparece no se inventa; solo no se compara). Si el PDF no trae pedido ni certificado, el correo queda en `error` para revisión. El enlace "ver en línea" no se usa: el adjunto basta y evita depender de la sesión de Nivoda. La API GraphQL de Nivoda (inventario, holds y pedidos) no documenta descarga de facturas.

## Ajuste con correos reales (4 dic 2026)

Con Gmail conectado, `dump_emails` guardó 121 correos reales en `tmp_imports/real_emails/` (ignorado por git; tiene datos personales). Hallazgos y cambios:
- **Identidad de la piedra:** referencia de artículo `NIV-AAMM-XXXXXXXX-N` (los correos mezclan pedido con y sin `-N`; `Engine.find_order` resuelve ambos sin adivinar si hay varias piedras).
- **Alta de piedras:** además de "Orden de compra", llegan "Solicitud de pedido de pago anticipado recibida" y "NIV-… - Confirmación". Los PDF de proforma/factura traen el detalle y el origen ("Natural Diamond" / "CVD Labgrown Diamond"), que confirma o completa el origen del certificado (IGI sin `LG` ya no queda sin origen).
- **Nuevos parsers:** `nivoda_payment_received` (PAID), `nivoda_unavailable` (CANCELLED), `nivoda_ship_international` y `nivoda_hub_arrival` (tramo a Amsterdam con Ferrari/Malca-Amit: **no es guía FedEx**, solo historial y "dónde va").
- **Cambio de número de seguimiento:** solo reemplaza la guía si la vieja era la guía FedEx de la piedra (Nivoda también cambia códigos del tramo a Amsterdam).
- **Rastreo sin API:** "Actualización de envío … FEDEX" trae el estatus de FedEx entre comillas ("awaiting customs clearance") → se clasifica con `fedex_rules`. El correo de FedEx "FDX AWB R /// <guía>" con "arribo de la guía a Toluca" → `AT_CUSTOMS` (dispara el paquete) + requerimiento.
- **Recordatorio de pago:** refiere la proforma `PF-…`, no la factura.
- **Acción tras responder:** si Gil responde con adjuntos en el hilo después de un requerimiento de FedEx, se limpia la acción.
- **Gmail:** throttle 0.2 s + reintentos (cuota por minuto); `backfill` muestra avance por correo y acepta `--source dump` (sin llamar a Gmail).
- Tests con formato real anonimizado en `tests/imports/fixtures_real/`.
## Carta Art. 54 igual a las cartas reales (4 dic 2026)

- El texto reproduce las cartas que Gil mandó a FedEx Toluca (guías 384986162778 y 385527340823): fundamento legal (arts. 36-A I y 54 I Ley Aduanera, 103 XX CFF), nombre, uso, descripción, fracción con su texto, peligrosidad, firma y RFC, todo en mayúsculas.
- **Número, fecha, valor y país de origen salen tal cual de la factura comercial NL-MX** (no de la proforma ni de la factura Nivoda): es el documento que la aduana compara. El valor es el de la mercancía (p. ej. USD 1,164.50), no el total con envío.
- La factura comercial se lee sola del PDF que FedEx adjunta al aviso de arribo (`showWindowAwbCi_<guía>.pdf`) o de los correos que Gil manda con `COMMERCIAL_INVOICE_*.pdf` (evento `COMMERCIAL_INVOICE`). Si difiere del pedido (valor, quilates, fracción), deja aviso.
- Pulido/simetría (y corte en redondos) salen de "EX VG None" del pedido → columna nueva `grading` (`migrations/011_imports_grading.sql`).
- Texto de fracción solo para 7102.39.01 (confirmado en cartas reales); para 7104.91.01 la carta queda pendiente hasta confirmar el texto.
- Plantilla: se arma en memoria; `scripts/make_art54_template.py` la escribe a .docx si Gil quiere editarla en Word.
- `backfill --reprocess` relee correos ya procesados para completar datos nuevos sin duplicar eventos.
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

## Fase 5: dashboard, worker y digest ✅

- Hecho: blueprint `imports_dashboard` en `/admin/envios` (lista con contadores y filtros, detalle con checklist, pagos, documentos, línea de tiempo de scans y acciones, configuración de INE/CSF/firma); `services.py` (wiring producción/demo); `jobs/poll_gmail.py`; `jobs/daily.py` (digest 8:30, recordatorio de más de 48 h en `CUSTOMS_HOLD`, factura por vencer, límite del despacho simplificado); `worker.py` (APScheduler); `Procfile` con `worker:`; blueprint registrado en `valac_jewelry/__init__.py`.
- Verificado: la app real (`create_app()` + waitress) levanta; `/admin/envios/` responde 302 a login para anónimos y 200 para el admin, con las 3 piedras del backfill. Test del pago partido NL-306195041 (1,010.39 + 179.10 = 1,189.49) en `test_package.py`.
- Decisiones:
  - **Auth:** `@login_required` + `is_admin` en un `before_request` del blueprint; CSRF propio en sesión para los POST (la app no tiene CSRF global).
  - **Runtime diferido:** el dashboard arma su conexión al primer request. Si falta `SUPABASE_SERVICE_ROLE_KEY` responde 503 con la lista de variables; la tienda no se ve afectada.
  - **CSS propio inline**, no Tailwind: `output.css` no escanea `valac_imports/` y cambiar `tailwind.config.js` está fuera de lo permitido. Para migrar: agregar `./valac_imports/web/templates/**/*.html` al `content` y `npm run build-css`.
  - **Jobs:** 4 programados (`poll_gmail` cada 10 min de 6 a 23 h, `poll_fedex` cada 30 min con frecuencia por piedra, `build_package` cada hora para `DOCS_PENDING`, `daily_digest` 8:30); `advance_states` corre dentro de cada poll. Job store en memoria (no hay connection string de Postgres); la idempotencia evita duplicados al reiniciar.
  - `poll_gmail` usa `messages.list` con ventana de 3 días + `processed_messages`, en vez de `history.list`: más simple, igual de idempotente.
  - El botón "Rearmar paquete" puede generar la carta en el proceso web (que ya usa service_role según §4.1). Si se quiere que la firma solo la lea el worker, mover el armado a una cola del worker.
  - Pendiente: UI para asignar un pago existente a otra piedra (el engine ya lo soporta: `Engine.allocate_payment`).

## Pasada final

- Suite completa: 160 en verde, 1 saltado (LibreOffice).
- Seguridad (arquitectura §12.1): bucket privado y URLs firmadas de 10 min ✓; secretos solo por env ✓ (`gmail_auth` imprime el token a propósito para pegarlo en `.env`); scopes `readonly` + `compose`, sin `send` ✓; RLS sin políticas ✓; autoescape sin `|safe` ✓; uploads con lista de extensiones y 15 MB ✓; queries sin concatenar ✓.
- `docker build`: no verificado (Docker no instalado) → `BLOCKERS.md`.
