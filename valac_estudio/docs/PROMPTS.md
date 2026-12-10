# VALAC Estudio WhatsApp — Prompts para tus agentes

## Cómo usarlos
1. Crea una carpeta vacía `valac-estudio-whatsapp` y ábrela en VS Code.
2. Copia ahí `AGENTS.md` (raíz) y la carpeta `knowledge/` completa.
3. Abre tu agente (Claude Code, Copilot agent, Cursor) en esa carpeta.
4. Pega los prompts EN ORDEN, uno por uno. No pases al siguiente hasta que el agente diga que `pytest` pasa y tú veas el criterio de "Listo cuando".
5. Si el agente se desvía, pégale: "Relee AGENTS.md y corrige lo que lo contradiga."

---

## PROMPT 0 · Arranque y plan (no escribe código)
```
Lee AGENTS.md completo y los 5 archivos de knowledge/. No escribas código todavía.
Entrégame:
1. La estructura de carpetas y archivos que vas a crear (paquete `valac/` con: config, db, knowledge loader, prompts, llm (gemini + fake), lint, storage, images, pipeline, whatsapp, commands, jobs, web (webhook + panel), cli, templates; más tests/, requirements.txt, Procfile, .python-version, .env.example, README.md).
2. El esquema de tablas: packages, assets, results, settings, jobs (con columnas y tipos).
3. El flujo del pipeline diario paso a paso y qué llamadas al LLM hace (máximo 4 llamadas de texto + imágenes + chequeo visual).
4. Cualquier contradicción o hueco que veas en AGENTS.md o knowledge/, con tu propuesta.
Espera mi OK antes de escribir código.
```
Listo cuando: el plan respeta la arquitectura de AGENTS.md y no inventa servicios extra.

---

## PROMPT 1 · Esqueleto, config y base de datos
```
Implementa el esqueleto según tu plan aprobado:
- requirements.txt (flask, sqlalchemy>=2, psycopg[binary], google-genai, requests, python-dateutil, gunicorn, pytest), Procfile (`web: gunicorn 'valac.web:create_app()' --workers 1 --threads 4 --timeout 120`), .python-version (3.12), .env.example con TODAS las variables de AGENTS.md (+ PANEL_PASSWORD, SECRET_KEY, BASE_URL, PUBLISH_TIME_DEFAULT=20:30, TZ_NAME=America/Mexico_City).
- valac/config.py: lee variables con defaults seguros; si no hay DATABASE_URL usa sqlite:///valac.db; convierte postgres:// a postgresql+psycopg://.
- valac/db.py: modelos SQLAlchemy 2 (packages, assets, results, settings, jobs), init automático de tablas, helpers get_setting/set_setting.
- valac/knowledge.py: carga los 5 archivos; la ruta activa sale de settings('ruta_mes') y si está vacía del archivo 5_ruta_default.md.
- tests/test_db.py: crea tablas en sqlite temporal, guarda y lee un package, un result y un setting.
Corre pytest y muéstrame el resultado.
```
Listo cuando: `pytest` pasa y `python -c "import valac.db"` no falla.

---

## PROMPT 2 · LLM: Gemini + proveedor falso
```
Implementa valac/llm.py con una interfaz común:
- generate_json(system, user, schema_hint) -> dict  (TEXT_MODEL, response_mime_type json, temperature 0.9; si el JSON viene inválido, 1 reintento pidiendo "solo JSON válido").
- generate_text(system, user) -> str
- generate_image(prompt, aspect_ratio) -> bytes  (IMAGE_MODEL, response_modalities=["IMAGE"], image_config=types.ImageConfig(aspect_ratio=...); si la versión del SDK no acepta image_config, añade el aspect ratio al prompt y reintenta sin él).
- check_image(image_bytes, checklist_text) -> {"pass": bool, "failed_points": [...], "fix_instruction": str}  (VISION_MODEL con types.Part.from_bytes).
- describe_media(bytes, mime) -> str (para material real).
Proveedor GeminiProvider (google-genai, GEMINI_API_KEY) y FakeProvider (LLM_PROVIDER=fake): el fake devuelve JSON válido y completo con la forma exacta que va a usar el pipeline (te paso las formas en el prompt 3; por ahora deja el fake devolviendo lo mínimo y lo completamos), PNG de relleno generado con bytes fijos y check_image que pasa a la segunda vez para probar el reintento.
Maneja errores de cuota (429/RESOURCE_EXHAUSTED) con backoff exponencial de 3 intentos y un error claro.
Tests con el fake.
```
Listo cuando: tests del LLM pasan sin internet.

---

## PROMPT 3 · Prompts del sistema y pipeline de curaduría
```
Implementa valac/prompts.py y valac/pipeline.py.

SYSTEM PROMPT (todas las llamadas): rol de Renata Ocampo (Brand Director de VALAC, 25 años en lujo, español mexicano directo) + el contenido COMPLETO de los 5 archivos de knowledge con su orden de prioridad + "Responde solo JSON válido con la forma pedida".

LLAMADA 1 · CURADURÍA (generate_json). Entrada: fecha y día de la semana, fase de la ruta, historial de 7 días (pilar, formato de caption, escena, palabra clave, puntaje), resultados reales de 14 días, lista de material real sin usar (id + descripción), si es domingo. Pide hacer el proceso completo de knowledge/4_proceso (5 conceptos, jurado, 3–4 rondas, red team) y devolver:
{"phase","candidates":[{"concept","pillar","scores":{"scroll","relevancia","dm","emocion","marca","factibilidad"},"total"}],
 "winner":{"concept","pillar","scene","caption_format","keyword","material":{"type":"real|screen_recording|ai","asset_id":null},"rounds":[int],"final_score","red_team":[{"risk","fix"}],"why_won","metric_48h","publish_time"}}
Valida en código la regla anti-repetición exacta de AGENTS.md y el puntaje ≥85; si falla, reintenta 1 vez diciéndole al LLM qué falló.

LLAMADA 2 · PAQUETE (generate_json). Entrada: el winner. Pide aplicar el Manual de copy (3 captions en 3 formatos, 4 rondas, entregar ganador) y la Biblia visual, y devolver:
{"post":{"format","publish_time","on_screen_text","on_screen_seconds","music","caption","caption_short","hashtags","alt_text"},
 "stories":[{"n":1,"text","sticker","visual"},...3],
 "whatsapp_message","dm_reply","why_line",
 "briefs":[{"slot":"feed|story1|story2|story3","aspect_ratio":"4:5|9:16","source":"ai|real|screen_recording","asset_id":null,"brief_en":"300-500 palabras con las 14 secciones","video_brief_en":null}],
 "screen_recording_steps":null,
 "weekly":null}
Si es domingo, la llamada 2 también llena "weekly" con: {"summary","winner_of_week","adjustment","juan_piece":{"package_date","caption","keyword"},"focus_next_week"}.

LINT (valac/lint.py, código, sin LLM): sobre caption, caption_short, textos de stories, whatsapp_message y dm_reply detecta: signos de exclamación, más de 1 emoji, palabras de precio/descuento (precio, $, %, descuento, promo, oferta, MSI, kilates, quilates, gramos, 10k, 14k, 18k, bañado), y TODAS las frases de la lista negra de knowledge/2_copy (cárgalas parseando ese archivo, no las copies a mano). Si hay violaciones, LLAMADA 3 · CORRECCIÓN: manda solo los campos con violaciones y la lista exacta, pide reescribir respetando el manual; vuelve a correr el lint; máximo 2 intentos; si sigue fallando, marca el paquete con warning visible.

Guarda todo en packages (data JSON, pillar, caption_format, scene, keyword, score, status). Completa el FakeProvider para que devuelva estas formas exactas y escribe tests: anti-repetición, lint (casos que deben fallar y pasar), pipeline completo con fake.
```
Listo cuando: `python -m valac.cli daily --dry-run` (créalo mínimo si hace falta) imprime un paquete completo con el fake y los tests pasan.

---

## PROMPT 4 · Imágenes con autochequeo y material real
```
Implementa valac/storage.py y valac/images.py.
- storage: upload(bytes, path, content_type) -> url pública. Supabase Storage REST (POST {SUPABASE_URL}/storage/v1/object/{bucket}/{path} con Authorization Bearer SUPABASE_SERVICE_KEY, x-upsert true; URL pública {SUPABASE_URL}/storage/v1/object/public/{bucket}/{path}). Sin Supabase: carpeta media/ y URL {BASE_URL}/media/{path}.
- images.render_package(package): por cada brief:
  - source "real": usa la URL del asset, márcalo como usado (assets.used_on).
  - source "screen_recording": no genera nada; deja los pasos para Gil.
  - source "ai": generate_image(brief_en + "\n\nAPPLY THE VALAC VISUAL BIBLE.", aspect_ratio) → check_image con la sección 13 (autochequeo de 10 puntos) de knowledge/3_biblia → si no pasa, regenera agregando fix_instruction; máximo 3 intentos; si ninguno pasa, guarda el mejor intento con warning "revisar: [puntos fallidos]".
  - Guarda URL, intentos y warnings dentro de package.data["images"].
- regenerate(package, slot_index, correction) para el comando "Corrige N: …": mismo brief + "CHANGE ONLY THIS, KEEP EVERYTHING ELSE IDENTICAL: {correction}", con el mismo autochequeo.
- Material real: ingest_asset(bytes, mime, user_description) → storage + describe_media → assets.
Tests con fake (incluye el caso de reintento del chequeo).
```
Listo cuando: el paquete fake trae 4 URLs de imagen y un test prueba el reintento.

---

## PROMPT 5 · WhatsApp Cloud API
```
Implementa valac/whatsapp.py según AGENTS.md:
- send_text(body), send_image(url, caption), send_template(name, lang, params); todos con WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, GRAPH_VERSION, destino GIL_WHATSAPP; en dry-run imprimen.
- download_media(media_id) -> (bytes, mime) (GET /{media_id} → url → GET con token).
- package_to_messages(package) -> lista ordenada de mensajes según "Formato del paquete" de AGENTS.md: encabezado con link a {BASE_URL}/p/{fecha}; luego imágenes con caption "Feed", "Story 1"...; luego cada texto a copiar como mensaje propio precedido por un mensaje corto que diga qué es y dónde va (ej. "Caption · pégalo en el post"); partir textos >4000 caracteres por párrafo.
- deliver(package): si last_inbound_at < 24 h manda todo; si no, manda la plantilla valac_paquete_listo con la fecha y guarda pending_delivery = fecha.
- verify_signature(raw_body, header) con HMAC SHA256 y WHATSAPP_APP_SECRET (comparación en tiempo constante).
Tests: package_to_messages (orden, partición de textos largos), verify_signature, deliver con y sin ventana de 24 h.
```
Listo cuando: los tests pasan y el dry-run imprime los mensajes en el orden correcto.

---

## PROMPT 6 · Comandos, webhook, trabajos en segundo plano y cron
```
Implementa valac/commands.py, valac/jobs.py, valac/cli.py y el webhook en valac/web.py.
- commands.parse(text) → (comando, argumentos) para TODOS los comandos de AGENTS.md; fechas en español ("11 de diciembre", "mañana", "hoy"); "Resultados:" extrae vistas, DMs, citas y nota con regex tolerante (mayúsculas, sin acentos, orden libre).
- commands.handle(...) ejecuta cada comando y responde por WhatsApp. "VER" envía el pending_delivery o el último paquete. Los comandos de texto libre (Caption para, Responde este DM, Prepara mi cita con, Revisión semanal) usan generate_text con el system prompt completo y pasan el lint antes de enviar.
- jobs.submit(fn, *args) con ThreadPoolExecutor(max_workers=1) y registro en la tabla jobs (queued/running/done/error + mensaje); si un job falla, avisa a Gil por WhatsApp con el error resumido.
- Webhook: GET /webhook (verificación), POST /webhook (firma, solo GIL_WHATSAPP, actualiza last_inbound_at, dedup por message id, texto → comando; imagen/video con "Material:" → ingest_asset; responde 200 en <1 s y procesa en jobs).
- cli: `python -m valac.cli daily [--date YYYY-MM-DD] [--dry-run]` corre pipeline + imágenes + deliver de forma síncrona; `python -m valac.cli command "Resultados: vistas 10, DMs 1, citas 0"` para probar comandos sin WhatsApp.
- Si el daily ya existe para la fecha, no lo duplica (salvo --force).
Tests: parser con 15 frases reales, webhook con firma válida e inválida y número ajeno, dedup.
```
Listo cuando: `python -m valac.cli command "Paquete de hoy"` produce el paquete en dry-run y los tests pasan.

---

## PROMPT 7 · Panel web a prueba de dummies
```
Implementa el panel en valac/web.py + templates (Jinja + Tailwind por CDN, móvil primero, paleta azul medianoche #0f1830, hueso #f4efe6, oro #8f6c35, títulos Cormorant Garamond, cuerpo Inter).
- /login con PANEL_PASSWORD (sesión de 30 días, cookie segura).
- / y /p/<fecha>: el paquete del día en el MISMO orden que WhatsApp, cada texto en una caja con botón "Copiar" (navigator.clipboard + fallback), imágenes con botón "Descargar", warnings visibles, botón "Corrige" por imagen (campo de texto), y checkboxes "Listo" por paso con barra de progreso (localStorage por fecha).
- Botón grande "Ejecutar ahora" (POST /run con fecha opcional) que lanza el job y muestra su estado con polling a /job/<id>.
- /resultados: formulario rápido vistas/DMs/citas/nota por fecha + tabla de los últimos 14 días.
- /material: subir fotos/videos reales con descripción; lista con estado usado/sin usar.
- /ruta: textarea para pegar la Ruta del mes (settings) con botón "Restaurar default".
- /historial: últimos 30 paquetes (pilar, formato, escena, palabra, puntaje, resultados).
- /media/<path> solo en modo local.
Todo POST con protección CSRF simple (token en sesión). Tests de login requerido y de /run.
```
Listo cuando: en local ves el paquete fake en el celular (misma red) y copias textos con un toque.

---

## PROMPT 8 · README, despliegue y prueba real
```
Escribe README.md en español, a prueba de dummies, con pasos numerados exactos:
1. Correr en local con fake (venv, pip install, .env desde .env.example, LLM_PROVIDER=fake, WHATSAPP_DRY_RUN=1, `python -m valac.cli daily --dry-run`, `flask --app valac.web:create_app run --host 0.0.0.0`).
2. Gemini: crear API key en Google AI Studio, poner GEMINI_API_KEY, probar `python -m valac.cli daily --dry-run` con LLM_PROVIDER=gemini, y cómo verificar nombres de modelos vigentes.
3. Supabase: proyecto, cadena del pooler (6543, sslmode=require) en DATABASE_URL, bucket público "valac", SUPABASE_URL y SUPABASE_SERVICE_KEY.
4. Heroku: crear app, config vars, `git push heroku main`, `heroku ps:scale web=1`, add-on Heroku Scheduler con `python -m valac.cli daily` a las 12:00 UTC (= 6:00 am Monterrey/CDMX).
5. Meta/WhatsApp: app en developers.facebook.com, producto WhatsApp, número, token permanente con usuario de sistema, PHONE_NUMBER_ID, webhook {BASE_URL}/webhook con WHATSAPP_VERIFY_TOKEN, suscribir "messages", APP_SECRET, crear y esperar aprobación de la plantilla valac_paquete_listo (texto exacto de AGENTS.md).
6. Prueba de punta a punta: mandar "Ayuda" al número, luego "Paquete de hoy", luego "VER", luego "Resultados: vistas 100, DMs 1, citas 0".
7. Costos mensuales esperados (Heroku Basic, Scheduler, Supabase free, Gemini por uso, WhatsApp: conversaciones de utilidad iniciadas por la empresa con costo, de servicio gratis) y cómo ver el consumo.
8. Problemas comunes y su solución (webhook no verifica, plantilla rechazada, 429 de Gemini, imágenes que no pasan el chequeo, dyno dormido).
Después corre TODOS los tests y dame un resumen final: qué quedó, qué probaste, qué falta configurar de mi lado.
```
Listo cuando: sigues el README y recibes el paquete en tu WhatsApp.

---

## Prompts de mantenimiento (cuando ya funcione)
Cambiar la campaña del mes:
```
Actualiza knowledge/5_ruta_default.md con la ruta que te pego abajo, respetando el mismo formato, y corre los tests. [pega la ruta]
```
Ajustar el estilo cuando algo no te guste:
```
En los últimos paquetes pasó esto: [qué no te gustó, con ejemplo]. Encuentra en knowledge/ o en valac/prompts.py la regla que lo permitió, propón el cambio mínimo, aplícalo y agrega un caso al lint o un test que lo detecte.
```
