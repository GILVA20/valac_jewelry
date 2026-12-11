# valac_estudio — Contenido de Instagram por WhatsApp

Todos los días a las 6:00 am (CDMX/Monterrey) arma el paquete de Instagram con curaduría, copy revisado e imágenes con autochequeo. Te avisa por WhatsApp; respondes `VER` y te llega cada texto en su propio mensaje para copiarlo. El mismo paquete está en el admin, en **Contenido Instagram** (`/admin/contenido`).

Reglas de negocio y decisiones: [docs/AGENTS.md](docs/AGENTS.md). Las reglas de marca viven en [knowledge/](knowledge/).

## Uso diario

| Dónde | Qué haces |
|---|---|
| WhatsApp (6:00 am) | Responde `VER` y copia cada mensaje en orden |
| WhatsApp | `Resultados: vistas 1200, DMs 3, citas 1, nota: ...` (por defecto se guarda como el paquete de ayer) |
| WhatsApp | `Corrige 2: los dedos` (solo imágenes de IA; las fotos reales y las del catálogo no se tocan) |
| WhatsApp | `Paquete de hoy`, `Paquete de mañana`, `Rehaz el paquete de hoy`, `Revisión semanal`, `Caption para: …`, `Responde este DM: …`, `Prepara mi cita con: …`, `Ruta del mes: …`, foto o video con `Material: descripción`, `Ayuda` |
| Admin → Contenido Instagram | Botones Copiar y Descargar, Corrige por imagen, checklist "Listo" con barra de progreso, Ejecutar ahora, Resultados, Material, Ruta del mes, Historial |

## Probar en local sin gastar nada

```powershell
$env:ESTUDIO_DEMO='1'; $env:ESTUDIO_LLM_PROVIDER='fake'; $env:WHATSAPP_MODE='simulado'
.\venv\Scripts\python.exe run_waitress.py   # entra al admin → Contenido Instagram → WhatsApp
.\venv\Scripts\python.exe -m valac_estudio.cli daily --date 2026-12-11 --dry-run   # imprime los mensajes
```

En modo demo los datos viven en memoria, así que cada proceso tiene los suyos.

## Modos de WhatsApp (`WHATSAPP_MODE`)

| Modo | Qué hace | Ventana de 24 h |
|---|---|---|
| `cloud` (default) | WhatsApp Cloud API de Meta + webhook `/webhook/whatsapp` | Sí: fuera de ella manda la plantilla y espera `VER` |
| `simulado` | Guarda los mensajes en `estudio.outbox`; en el admin aparece **WhatsApp**, un chat donde ves lo que llegaría y escribes como si fueras tú | No: entrega directo |
| `dry_run` | Imprime en consola (lo usa `--dry-run`) | Sí, igual que cloud |

Para conectar otro canal (tu método propio sin la API de Meta), crea una clase con `requires_template` y `send(body) -> dict` en [whatsapp.py](whatsapp.py), con la misma interfaz que `SimulatedTransport`, y regístrala en `build_transport`. El resto del sistema no cambia. Si ese canal no puede recibir mensajes, los comandos se escriben en el chat del admin.

## Pruebas

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/estudio                        # 215 pruebas, ~5 s, sin red
.\venv\Scripts\python.exe -m pytest -q tests/estudio -m e2e                 # unit | contract | integration | e2e
.\venv\Scripts\python.exe -m pip install pytest-cov                         # una vez
.\venv\Scripts\python.exe -m pytest -q tests/estudio --cov=valac_estudio --cov-branch --cov-report=term-missing
```

- **Dobles** ([tests/estudio/fakes.py](../tests/estudio/fakes.py)):
  - `FakeSupabase` emula PostgREST y lee el esquema de `migrations/012_estudio_schema.sql`. Falla con el mismo código que la base real si el código usa una columna inexistente o viola unique/PK/NOT NULL/CHECK/identity, y serializa como httpx.
  - `FakeHTTP` emula Storage, la Graph API de Meta (mensajes, errores como 131047, descarga de media) y las fotos del catálogo.
- **contract:** el mismo set de pruebas corre contra `MemoryRepo` y contra `SupabaseRepo` sobre el doble.
- **e2e:**
  - una semana completa simulada: rotación de pilares/formatos/escenas, domingo con revisión semanal, catálogo, resultados desde el chat del admin, reintentos del cron sin duplicados, caída de Gemini con aviso y recuperación, y reanudación de imágenes;
  - el flujo Cloud: plantilla → `VER` → material por WhatsApp → ventana de 24 h → error de Meta, con webhooks firmados y reintentos de Meta.
- **Mutation testing manual:** se inyectaron 6 bugs (anti-repetición, columna inexistente, regla de 24 h, dedup de webhooks, editar fotos reales, tope de descripciones) y la suite detectó los 6.

## Puesta en marcha (una sola vez)

1. **Supabase**
   1. Corre `migrations/012_estudio_schema.sql` en el SQL Editor.
   2. Ve a Project Settings → Data API → Exposed schemas y agrega `estudio`.
   3. Copia la service role key (Settings → API) y ponla en `SUPABASE_SERVICE_ROLE_KEY`. Es la misma que necesita valac_imports.
2. **Gemini:** ya existe `GOOGLE_GENAI_API_KEY`. Revisa en Google AI Studio que los modelos `gemini-2.5-pro`, `gemini-2.5-flash` y `gemini-2.5-flash-image` estén vigentes. Si cambian, ajusta `ESTUDIO_TEXT_MODEL`, `ESTUDIO_VISION_MODEL` y `ESTUDIO_IMAGE_MODEL`.
3. **Meta / WhatsApp Cloud API**
   1. En developers.facebook.com crea una app, agrega el producto WhatsApp y registra el número que va a enviar.
   2. Crea un token permanente con un usuario de sistema → `WHATSAPP_TOKEN`. El Phone number ID va en `WHATSAPP_PHONE_NUMBER_ID` y el App secret en `WHATSAPP_APP_SECRET`.
   3. Webhook: callback `https://www.valacjoyas.com/webhook/whatsapp` (con www). Inventa un texto para `WHATSAPP_VERIFY_TOKEN` y úsalo como verify token. Suscribe el campo `messages`.
   4. Crea la plantilla `valac_paquete_listo` (categoría UTILITY, idioma `es_MX`) con este cuerpo exacto: `Tu paquete VALAC del {{1}} está listo. Responde VER para recibirlo aquí.` Espera a que la aprueben.
   5. Pon tu número personal en `GIL_WHATSAPP`, solo dígitos con lada (ej. `5281XXXXXXXX`).
4. **Heroku** (misma app de la tienda)
   1. Agrega las config vars de arriba, más `ESTUDIO_LLM_PROVIDER=gemini` y `WHATSAPP_MODE=cloud` (o `simulado` mientras no tengas Meta).
   2. Agrega el add-on Heroku Scheduler con el job `python -m valac_estudio.cli daily`, diario a las 12:00 UTC (6:00 am CDMX).
   3. Verifica con `heroku run python -m valac_estudio.cli check`.
5. **Prueba de punta a punta:** desde tu WhatsApp manda `Ayuda`, luego `Paquete de hoy`, luego `VER` y luego `Resultados: vistas 100, DMs 1, citas 0`.

## Variables

| Variable | Default | Notas |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | — | schema `estudio` y subida al bucket |
| `GOOGLE_GENAI_API_KEY` | — | ya existe en la tienda |
| `ESTUDIO_LLM_PROVIDER` | `gemini` | `fake` para probar sin costo |
| `ESTUDIO_TEXT_MODEL` / `ESTUDIO_VISION_MODEL` / `ESTUDIO_IMAGE_MODEL` | `gemini-2.5-pro` / `gemini-2.5-flash` / `gemini-2.5-flash-image` | |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `GIL_WHATSAPP` | — | |
| `WHATSAPP_MODE` | `cloud` | `simulado` = chat en el admin sin Meta; `dry_run` = consola. `WHATSAPP_DRY_RUN=1` equivale a `dry_run` si no hay modo |
| `WHATSAPP_TEMPLATE_NAME` / `WHATSAPP_TEMPLATE_LANG` / `GRAPH_VERSION` | `valac_paquete_listo` / `es_MX` / `v21.0` | |
| `CDN_BASE_URL` | — | ya existe; URLs públicas de las imágenes |
| `ESTUDIO_STORAGE_BUCKET` / `ESTUDIO_STORAGE_PREFIX` | `CatalogoJoyasValacJoyas` / `estudio` | |
| `ESTUDIO_BASE_URL` | `https://www.valacjoyas.com` | link al panel en el WhatsApp |
| `ESTUDIO_PUBLISH_TIME` / `ESTUDIO_DM_CHECK_TIMES` | `20:30` / `13:00 y 21:00` | los horarios de DMs también se editan en Ruta |
| `ESTUDIO_DEMO` | `0` | `1` = repo en memoria y archivos en `instance/estudio_media` |

## Costos esperados

- **Heroku:** $0 extra. Usa el mismo dyno; Scheduler es gratis y cobra solo los minutos del job (~3–6 min/día).
- **Supabase:** dentro del plan actual (unas cuantas filas al día; ~4 imágenes/día en el bucket).
- **Gemini:** cada día son 2–4 llamadas de texto con `gemini-2.5-pro` (el knowledge completo va en cada una), 4–12 imágenes y sus chequeos de visión, y hasta 5 descripciones de fotos del catálogo mientras se llena el caché. Mira el consumo en Google AI Studio → Usage.
- **WhatsApp:** la plantilla de las 6:00 es una conversación de utilidad iniciada por la empresa y tiene costo por mensaje (ver tarifas de Meta para México). Las respuestas dentro de las 24 h después de que escribes son de servicio y son gratis.

## Problemas comunes

- **El webhook no verifica:** revisa que la URL tenga www y que el verify token sea idéntico. Prueba con `/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=…&hub.challenge=1`.
- **Llega la plantilla pero `VER` no responde:** revisa que `GIL_WHATSAPP` sea tu número y que `WHATSAPP_APP_SECRET` sea el de la app (si no coinciden, la firma da 403).
- **Error 131047 de Meta:** pasaron más de 24 h desde tu último mensaje. El paquete llega por plantilla; responde `VER`.
- **Error 429 de Gemini:** se reintenta 3 veces con espera. Si sigue, te llega un WhatsApp con el error; espera a que se renueve la cuota o sube de plan.
- **Una imagen dice "revisar: …":** no pasó el autochequeo en 3 intentos. Usa `Corrige N: …` o descarta esa imagen.
- **El paquete trae "Copy con reglas incumplidas":** el lint encontró algo prohibido después de 2 correcciones. Corrígelo a mano antes de publicar.
