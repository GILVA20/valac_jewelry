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
| Admin → Contenido Instagram | Botones Copiar y Descargar, Corrige por imagen, checklist "Listo" con barra de progreso, Ejecutar ahora (con el avance en vivo paso por paso: contexto, curaduría, copy, lint, cada imagen con su intento y autochequeo, envío; si recargas la página lo retoma), Resultados, Material, **Catálogo**, Ruta del mes, Historial |
| Admin → Contenido → Catálogo | Fotos de la tienda (solo lectura) con buscador y filtros (tipo, en vitrina, destacados, con foto). Descarga cada foto con el nombre de la pieza (`solitario-aurea-1.jpg`) o todas en .zip, y "Usar en el próximo paquete" para que la curaduría la tome en cuenta (se usa una vez). Link directo a la tabla en Supabase |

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
| `correo` | **Tu método sin Meta** (como la app de cobranza). A las 6:00 te llega un correo con el paquete; "WhatsApp del día" y la respuesta a DMs traen el botón **Enviar por WhatsApp** (`wa.me/?text=…`): das click, eliges el contacto y envías. Los comandos se escriben en **Chat** del admin y las fallas te llegan por correo. Usa el mismo SMTP de la tienda (`MAIL_SERVER`, `MAIL_PORT`, `MAIL_SENDER`, `MAIL_PASSWORD`) más `ESTUDIO_EMAIL_TO` | No |
| `simulado` | Todo queda en **Chat** del admin: ves lo que llegaría y escribes como si fueras tú | No |
| `dry_run` | Imprime en consola (lo usa `--dry-run`) | Sí, igual que cloud |

Los botones **Enviar por WhatsApp** también aparecen en el panel, en cualquier modo.

Para conectar otro canal, crea una clase con `requires_template` y `send(body) -> dict` en [whatsapp.py](whatsapp.py). Opcionalmente agrega `send_package(...)` para mandar el paquete de una vez y `notify(text)` para los avisos. Luego regístrala en `build_transport`.

## Captions de temporada (diciembre y enero)

El objetivo comercial sale de la **fecha del paquete** (no del reloj) en [commercial.py](commercial.py):

- **Diciembre** (1–24 y 27–31): pedida de fin de año, con CTA obligatorio. **25–26 dic**: pausa de Navidad, sin CTA (regla de la ruta).
- **Enero**: planear la pedida del 14 de febrero y consultar tiempos, con CTA obligatorio.
- **Otros meses**: sin objetivo, comportamiento de siempre.

El caption se centra en la pareja y la emoción de la pedida, y cierra con una acción (DM/WhatsApp para consultar disponibilidad y tiempos, o cita privada). Nunca promete disponibilidad, entrega ni fechas: eso no está en el contexto real.

**En todos los meses el caption vende el sueño, no narra ni asusta:** la escena es para la imagen; el caption sigue GANCHO → SUEÑO → LO HACEMOS REALIDAD → CTA (manual `knowledge/2_copy.md`): darle un anillo pensado solo para ella, el momento que van a vivir y lo que un novio es capaz de hacer por ella. El código marca como "caption narrativo" el caption o la versión corta que traen acotación de guion, hora o cuenta regresiva, o 3+ acciones distintas en pretérito ("guardó", "apoyó", "cerró"), y como "vende con miedo" los que hablan de miedo, equivocarse, no llegar, estrés o "dar por perdido"; ambos van a corrección.

**Cómo se valida:** `SeasonalLinter` revisa por código (heurísticas de texto) caption narrativo, foco en la pedida, CTA accionable (también en la versión corta), fecha correcta y promesas no verificadas en todos los textos; lo que falle entra al ciclo de corrección existente y, si no se arregla, queda como aviso en el paquete. Gemini revisa a Claude como vendedor (`checks`: vende_no_narra, sueno_no_miedo, pedida_pareja, cta_concreto, fecha_correcta, suena_humano, sin_promesas); sus reescrituras solo se aplican si pasan el mismo lint. Son filtros, no garantía de calidad: `suena_humano` y la emoción dependen del juicio del modelo y de tu revisión.

**Ruta del mes editable:** `settings('ruta_mes')` (admin `/admin/contenido/ruta` o "Ruta del mes:" por WhatsApp) **reemplaza por completo** a `knowledge/5_ruta_default.md`. Si su encabezado nombra otro mes/año que el del paquete, el panel y el paquete muestran una advertencia. **Acción manual en producción:** revisa la ruta guardada y actualízala (o bórrala para volver a la por defecto) al cambiar de mes; el código no toca ese dato. La ruta por defecto actual es de diciembre 2026: para enero hay que actualizarla.

**Ejemplos editoriales de referencia** (escritos a mano; NO son salida validada de Gemini ni de Claude, no se ejecutó ningún proveedor real):

- Diciembre: «Tenía la caja en el saco desde las cuatro y ensayó cuatro veces cómo pedirle que se case con él. Ella todavía no sabe que esta noche cambia todo. Si vas a dar el paso este diciembre, escríbenos por DM y consulta disponibilidad y tiempos.»
- Enero: «Febrero todavía parece lejos, pero la pedida del 14 se prepara ahora. Escríbenos por WhatsApp, consulta tiempos o agenda una cita privada para diseñar su anillo.»
- Diciembre (cita): «Hay una pregunta que lleva meses esperando salir. Si este fin de año es el momento, escríbenos PEDIDA y te contamos qué piezas puedes ver y en qué tiempos.»

Segunda opinión comercial de Gemini: no se solicitó (requiere autorización y modelo de pago).

## Pruebas

El panel usa un CSS compilado propio (`valac_estudio/web/static/estudio.css`, mismos colores y tipografías que valacjoyas.com) en vez de Tailwind por CDN. Si cambias clases en los templates, recompílalo y commitéalo (Heroku no corre Node):

```powershell
npm run build-css-estudio
```

```powershell
.\venv\Scripts\python.exe -m pytest -q tests/estudio                        # 270 pruebas, sin red
.\venv\Scripts\python.exe -m pytest -q tests/estudio -m e2e                 # unit | contract | integration | e2e
.\venv\Scripts\python.exe -m pip install pytest-cov                         # una vez
.\venv\Scripts\python.exe -m pytest -q tests/estudio --cov=valac_estudio --cov-branch --cov-report=term-missing
```

- **Dobles** ([tests/estudio/fakes.py](../tests/estudio/fakes.py)):
  - `FakeSupabase` emula PostgREST y lee el esquema de `migrations/012_estudio_schema.sql` más los `alter table … add column` de las migraciones `0??_estudio_*.sql` posteriores (`parse_migration_without(...)` simula producción sin una migración). Falla con el mismo código que la base real si el código usa una columna inexistente o viola unique/PK/NOT NULL/CHECK/identity, y serializa como httpx.
  - `FakeHTTP` emula Storage, la Graph API de Meta (mensajes, errores como 131047, descarga de media) y las fotos del catálogo.
  - `FakeSMTP` registra conexión, TLS, login y cada correo ya decodificado (asunto, HTML y texto).
- **contract:** el mismo set de pruebas corre contra `MemoryRepo` y contra `SupabaseRepo` sobre el doble.
- **e2e:**
  - una semana completa simulada: rotación de pilares/formatos/escenas, domingo con revisión semanal, catálogo, resultados desde el chat del admin, reintentos del cron sin duplicados, caída de Gemini con aviso y recuperación, y reanudación de imágenes;
  - el flujo Cloud: plantilla → `VER` → material por WhatsApp → ventana de 24 h → error de Meta, con webhooks firmados y reintentos de Meta;
  - la semana por **correo**: un correo por día con 2 botones wa.me, comandos desde el chat sin correos de más, reintentos del cron sin duplicar y aviso de falla por correo.
- **Mutation testing manual:** se inyectaron 10 bugs y la suite detectó los 10:
  - pipeline y datos: anti-repetición, columna inexistente, dedup de webhooks, editar fotos reales, tope de descripciones;
  - canal: regla de 24 h, paquete sin correo, wa.me en todos los textos, avisos sin correo, wa.me sin codificar.
  - Segunda ronda (progreso, catálogo, URLs, clientes por hilo): 13 mutantes, 11 detectados. Los 2 que sobrevivieron eran chequeos redundantes y se quitaron del código.
  - Tercera ronda (revisión de Gemini, videos manuales, puntos 11 y 12 del autochequeo): 11 de 11 detectados.
- Cada prueba lleva exactamente un marcador: unit 185 · contract 53 · integration 24 · e2e 8.

## Puesta en marcha (una sola vez)

1. **Supabase**
   1. Corre `migrations/012_estudio_schema.sql` y después `migrations/013_estudio_progreso.sql` en el SQL Editor. Sin la 013 todo funciona, pero el panel solo muestra el paso actual en vez de la lista de pasos.
   2. Ve a Project Settings → Data API → Exposed schemas y agrega `estudio`.
   3. Copia la service role key (Settings → API) y ponla en `SUPABASE_SERVICE_ROLE_KEY`. Es la misma que necesita valac_imports.
2. **IA:** el texto va con Claude Opus 5.5 (`ANTHROPIC_API_KEY`, ya existe) y las imágenes con Gemini (`GOOGLE_GENAI_API_KEY`, ya existe). Gemini está en **prepago**: en AI Studio → Billing → "Available credits" activa el **auto-reload**; si no, se detiene al llegar a $0 (error 402). Revisa en Google AI Studio que los modelos `gemini-4-neon`, `gemini-4-hydrogen` y `gemini-nano-banana-3` estén vigentes. Si cambian, ajusta `ESTUDIO_TEXT_MODEL`, `ESTUDIO_VISION_MODEL` y `ESTUDIO_IMAGE_MODEL`.
3. **Meta / WhatsApp Cloud API** (sáltate este paso si usas `WHATSAPP_MODE=correo`; ahí solo agrega `ESTUDIO_EMAIL_TO`)
   1. En developers.facebook.com crea una app, agrega el producto WhatsApp y registra el número que va a enviar.
   2. Crea un token permanente con un usuario de sistema → `WHATSAPP_TOKEN`. El Phone number ID va en `WHATSAPP_PHONE_NUMBER_ID` y el App secret en `WHATSAPP_APP_SECRET`.
   3. Webhook: callback `https://www.valacjoyas.com/webhook/whatsapp` (con www). Inventa un texto para `WHATSAPP_VERIFY_TOKEN` y úsalo como verify token. Suscribe el campo `messages`.
   4. Crea la plantilla `valac_paquete_listo` (categoría UTILITY, idioma `es_MX`) con este cuerpo exacto: `Tu paquete VALAC del {{1}} está listo. Responde VER para recibirlo aquí.` Espera a que la aprueben.
   5. Pon tu número personal en `GIL_WHATSAPP`, solo dígitos con lada (ej. `5281XXXXXXXX`).
4. **Heroku** (misma app de la tienda)
   1. Agrega las config vars de arriba, más `WHATSAPP_MODE=correo` (tu método) o `cloud` si un día usas Meta. `ESTUDIO_LLM_PROVIDER` ya es `claude` por default.
   2. Agrega el add-on Heroku Scheduler con el job `python -m valac_estudio.cli daily`, diario a las 12:00 UTC (6:00 am CDMX).
   3. Verifica con `heroku run python -m valac_estudio.cli check`.
5. **Prueba de punta a punta:** desde tu WhatsApp manda `Ayuda`, luego `Paquete de hoy`, luego `VER` y luego `Resultados: vistas 100, DMs 1, citas 0`.

## Variables

| Variable | Default | Notas |
|---|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | — | schema `estudio` y subida al bucket |
| `GOOGLE_GENAI_API_KEY` | — | ya existe en la tienda |
| `ESTUDIO_LLM_PROVIDER` | `claude` | `claude` = texto con Claude e imágenes con Gemini (si Claude falla, el texto cae a Gemini con aviso); `gemini` = todo Gemini; `fake` = sin costo |
| `ANTHROPIC_API_KEY`, `ESTUDIO_CLAUDE_MODEL` | — / `claude-opus-5-5` | la llave ya existe en la tienda |
| `ESTUDIO_TEXT_MODEL` / `ESTUDIO_VISION_MODEL` / `ESTUDIO_IMAGE_MODEL` | `gemini-4-neon` / `gemini-4-hydrogen` / `gemini-nano-banana-3` | |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `GIL_WHATSAPP` | — | |
| `WHATSAPP_MODE` | `cloud` | `correo` = autocorreo + botones wa.me; `simulado` = chat en el admin; `dry_run` = consola. `WHATSAPP_DRY_RUN=1` equivale a `dry_run` si no hay modo |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_SENDER`, `MAIL_PASSWORD` | ya existen | SMTP de la tienda (cobranza); solo en modo `correo` |
| `ESTUDIO_EMAIL_TO` | `MAIL_SENDER` | a quién le llega el paquete |
| `WHATSAPP_TEMPLATE_NAME` / `WHATSAPP_TEMPLATE_LANG` / `GRAPH_VERSION` | `valac_paquete_listo` / `es_MX` / `v21.0` | |
| `CDN_BASE_URL` | — | ya existe; lo usa la tienda. El Worker solo sirve `products/`, así que las imágenes del Estudio se sirven con la URL pública de Supabase (los paquetes viejos guardados con la URL del CDN se corrigen al mostrarse) |
| `ESTUDIO_STORAGE_BUCKET` / `ESTUDIO_STORAGE_PREFIX` | `CatalogoJoyasValacJoyas` / `estudio` | |
| `ESTUDIO_BASE_URL` | `https://www.valacjoyas.com` | link al panel en el WhatsApp |
| `ESTUDIO_PUBLISH_TIME` / `ESTUDIO_DM_CHECK_TIMES` | `20:30` / `13:00 y 21:00` | los horarios de DMs también se editan en Ruta |
| `ESTUDIO_DEMO` | `0` | `1` = repo en memoria y archivos en `instance/estudio_media` |

## Costos esperados

- **Heroku:** $0 extra. Usa el mismo dyno; Scheduler es gratis y cobra solo los minutos del job (~3–6 min/día).
- **Supabase:** dentro del plan actual (unas cuantas filas al día; ~4 imágenes/día en el bucket).
- **Claude (texto):** medido el 10 dic con el paquete real del 11 dic: 2 llamadas, 34.8K tokens de entrada y 14.6K de salida = **$0.43 por paquete** (~$13/mes); tarda unos 2.5 min. Si la idea es un video, el prompt de 1,200+ palabras es otra llamada con un system corto (Biblia + criterio): ~$0.10–0.15 más.
- **Gemini 4 Neon (revisión de marketing):** 1 llamada por paquete, ~$0.01–0.03.
- **Gemini (imágenes):** `gemini-nano-banana-3` a ~$0.05 por imagen 2K (4–12 por día con reintentos del autochequeo), más los chequeos de visión y hasta 5 descripciones de fotos del catálogo mientras se llena el caché. Los slots de video no generan imagen. Mira el consumo en Google AI Studio → Usage.
- **WhatsApp:** la plantilla de las 6:00 es una conversación de utilidad iniciada por la empresa y tiene costo por mensaje (ver tarifas de Meta para México). Las respuestas dentro de las 24 h después de que escribes son de servicio y son gratis.

## Problemas comunes

- **Recargar saldo de los modelos (si el paquete dice "Claude no respondió… credit balance is too low" o Gemini da error de cuota o pago):**
  - **Claude (Anthropic):** [platform.claude.com/settings/billing](https://platform.claude.com/settings/billing) → *Buy credits* o activa *Auto-reload*. Recarga la misma organización a la que pertenece `ANTHROPIC_API_KEY`; si no, el saldo no le llega al Estudio.
  - **Gemini (Google):** [aistudio.google.com/billing](https://aistudio.google.com/billing) → *Buy credits* (mínimo 5 USD, prepago). Debe ser el proyecto de `GEMINI_API_KEY`/`GOOGLE_GENAI_API_KEY`.
  - Para usar solo Gemini (sin Claude): `heroku config:set ESTUDIO_LLM_PROVIDER=gemini -a valacjoyas`. Para volver: `ESTUDIO_LLM_PROVIDER=claude`.
- **El webhook no verifica:** revisa que la URL tenga www y que el verify token sea idéntico. Prueba con `/webhook/whatsapp?hub.mode=subscribe&hub.verify_token=…&hub.challenge=1`.
- **Llega la plantilla pero `VER` no responde:** revisa que `GIL_WHATSAPP` sea tu número y que `WHATSAPP_APP_SECRET` sea el de la app (si no coinciden, la firma da 403).
- **Error 131047 de Meta:** pasaron más de 24 h desde tu último mensaje. El paquete llega por plantilla; responde `VER`.
- **Error 429 de Gemini:** se reintenta 3 veces con espera. Si sigue, te llega un WhatsApp con el error; espera a que se renueve la cuota o sube de plan.
- **Una imagen dice "revisar: …":** no pasó el autochequeo en 3 intentos (Biblia + "no se ve IA" + "se lee la emoción"). Usa `Corrige N: …` o descarta esa imagen.
- **La tarjeta "Revisión de marketing · Gemini" dice que corrigió:** Gemini 4 Neon reprobó lo que escribió Claude (realismo, emoción, venta o Biblia < 8) y su versión ya está aplicada. Si un cambio suyo rompía el Manual de copy, se queda el de Claude y aparece un aviso "Gemini no aplicó …".
- **Un slot dice "video: pega este prompt en Gemini chat":** la idea pedía video. No se genera; copia el prompt (1,200+ palabras, en inglés) y pégalo en gemini.google.com.
- **El paquete trae "Copy con reglas incumplidas":** el lint encontró algo prohibido después de 2 correcciones. Corrígelo a mano antes de publicar.
- **Las imágenes salen rotas en el panel:** abre la URL de la imagen. Si es `…workers.dev/products/estudio/…` y responde 400, es el Worker del CDN (solo sirve fotos de productos); el panel ya las reescribe a la URL de Supabase. Si la URL de Supabase da 404, el archivo no se subió: usa "Rehacer".
- **`httpx.RemoteProtocolError: Server disconnected` en los logs:** Supabase cerró una conexión o dos hilos usaron el mismo cliente. Cada hilo tiene su propio cliente y la consulta se reintenta sola (`supabase_safe.py`); si sigue, revisa el estado de Supabase.
