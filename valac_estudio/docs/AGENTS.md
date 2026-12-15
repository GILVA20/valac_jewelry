# AGENTS.md — VALAC Estudio WhatsApp
Contexto permanente para cualquier agente de código (Claude Code, Copilot, Cursor). Léelo completo antes de escribir código. Si algo aquí choca con un prompt de fase, gana este archivo, salvo que el prompt diga explícitamente que lo cambia.

## Integración en valac_jewelry (decidido por Gil, gana sobre "Arquitectura")
- Vive como paquete `valac_estudio/` dentro de la app de la tienda, con el mismo patrón que `valac_imports/`. No es un repo ni un dyno aparte.
- Panel en `/admin/contenido` con el login del admin (Flask-Login, `current_user.is_admin`) y link "Contenido Instagram" en Flask-Admin. Sin contraseña propia.
- Webhook público en `/webhook/whatsapp`. En Meta se configura `https://www.valacjoyas.com/webhook/whatsapp`, con www, porque la tienda redirige sin www y Meta no sigue redirects en POST.
- Persistencia con supabase-py en el schema `estudio` (migración `migrations/012_estudio_schema.sql`, service role), no SQLAlchemy: la tienda solo usa supabase-py. `ESTUDIO_DEMO=1` usa un repo en memoria.
- Archivos en el bucket existente `CatalogoJoyasValacJoyas` bajo `estudio/`; URL pública de Supabase (`/storage/v1/object/public/...`). No usar `CDN_BASE_URL`: el Worker solo sirve `products/` y responde 400 para `estudio/` (15 dic 2026). `fix_legacy_url` corrige al mostrar los paquetes guardados antes con la URL del CDN.
- Supabase en el dyno web: un cliente por hilo (`supabase_safe.ThreadLocalClient`) y reintento de `execute()` si se cae la conexión. El cliente httpx de supabase-py no aguanta el hilo del trabajo y una página del panel a la vez (`RemoteProtocolError`, 15 dic 2026).
- Catálogo en el panel (`/admin/contenido/catalogo`, solo lectura): filtros, descarga de fotos con nombre de la pieza (solo URLs del producto, nunca una URL arbitraria), .zip, y "Usar en el próximo paquete" (setting `catalogo_preferidos`; llega a la curaduría como `piezas_pedidas_por_gil` y se borra al guardar el paquete).
- IA (decidido por Gil el 10 dic 2026): curaduría y copy con **Claude Opus 5.5** (`ANTHROPIC_API_KEY`, `ESTUDIO_CLAUDE_MODEL`). Imágenes, chequeo visual y descripciones con Gemini (`GOOGLE_GENAI_API_KEY`). Si Claude falla, el texto cae a Gemini 4 Neon y el paquete lo avisa. `ESTUDIO_LLM_PROVIDER` = claude|gemini|fake.
- Criterio de Gil (15 dic 2026, skill `.github/skills/valac-visual-review` y `knowledge/6_criterio_gil.md`): que nada se vea IA (hiperrealista), la emoción primero y que venda.
  - **Gemini revisa a Claude** ("Claude es analítico y frío, no sabe vender; Gemini sí"): después del paquete, `gemini-4-neon` (`ESTUDIO_TEXT_MODEL`) califica realismo, emoción, venta y Biblia. Si alguna es < 8, sus correcciones se aplican solas (textos al cliente, briefs y prompts de video). Un texto suyo que rompe el Manual de copy no se aplica, y lo que escribió Claude queda en `review.before`. Si Neon falla, sigue la versión de Claude con aviso. Nunca hay respaldo a Claude para revisar (no se revisa a sí mismo).
  - El autochequeo de imagen suma los puntos (11) no se ve IA y (12) la emoción se lee en la imagen.
  - **Videos nunca se generan**: `source=video_manual`, Claude escribe un prompt en inglés de 1,200+ palabras (si sale corto, lo amplía una vez) y el panel/correo lo muestran con Copiar y "Abrir Gemini".
- Catálogo de la tienda (solo lectura) como material real: `products` + `product_images`. Los nombres de archivo no sirven; cada foto se describe una vez con `VISION_MODEL` y se guarda en `estudio.product_notes`. Material `catalog` solo para los pilares Pieza y Web/Vitrina. Nunca se edita la foto ni cuenta como Prueba social. Prioridad de material: real de clientas > catálogo > grabación de pantalla > IA.
- Cron: Heroku Scheduler en la misma app con `python -m valac_estudio.cli daily` a las 12:00 UTC.
- Canal de WhatsApp intercambiable (`WHATSAPP_MODE`):
  - `cloud`: Meta.
  - `correo`: el método de Gil, igual que cobranza. Un autocorreo diario con botones `wa.me/?text=` para enviar con un click; comandos en el chat del admin; fallas por correo.
  - `simulado`: bandeja `estudio.outbox` + chat en `/admin/contenido/whatsapp`.
  - `dry_run`: consola.

  Solo `cloud` y `dry_run` aplican la ventana de 24 h. Un canal nuevo implementa `requires_template` y `send(body)`; opcionalmente `send_package` y `notify`.

## Qué es
Servicio para Gil, fundador y único operador de VALAC Joyas (joyería fina mexicana, lujo silencioso, valacjoyas.com). Cada día a las 6:00 am (America/Mexico_City, UTC-6 todo el año, sin horario de verano) genera el paquete de contenido de Instagram, lo cura, genera imágenes, y se lo manda por WhatsApp listo para copiar y subir. Gil publica a mano en Instagram (texto, música y stickers se ponen al publicar). Gil tiene máximo 40 minutos diarios.

## Reglas de negocio (no negociables)
- Las reglas de marca, copy, arte, proceso y campaña viven en `knowledge/` y se inyectan COMPLETAS en el system prompt de cada llamada al LLM. Orden de prioridad si chocan: `5_ruta` (campaña del mes) > `2_copy` > `3_biblia` > `4_proceso` > `1_marca`.
- Nunca proponer Canva, CapCut ni sesiones de fotos.
- Copy al cliente: nunca precio, descuento, "promo", "oferta", kilates, gramos ni comparación de materiales; cero signos de exclamación; 0 o 1 emoji; cero frases de la lista negra de `2_copy`.
- Prioridad de material visual: (1) material real subido por Gil, (2) grabación de pantalla de valacjoyas.com que hace Gil, (3) imagen de IA. El pilar "Prueba social" solo con material real. Nunca alterar fotos reales de clientes.
- La IA no genera video automáticamente (cuota cara y resultados menos confiables). Si un concepto pide video: se entrega el brief de video como referencia y SIEMPRE se genera la alternativa en imagen.
- Anti-repetición (regla exacta, resuelve que 5 pilares no caben en 7 días): pilar distinto al de ayer y usado como máximo 1 vez en los 6 días previos; formato de caption y escena NO usados en los últimos 7 días.

## Arquitectura (decidida, no cambiar sin preguntar)
- Python 3.12, Flask, SQLAlchemy 2.x, gunicorn. Un solo repo, un solo dyno web en Heroku (Basic) + Heroku Scheduler (gratis) que corre `python -m valac.cli daily` a las 12:00 UTC.
- Base de datos: Postgres de Supabase vía `DATABASE_URL` (usar el pooler, puerto 6543, `sslmode=require`). En local: SQLite automático si no hay `DATABASE_URL`.
- Archivos: Supabase Storage (bucket público `valac`) vía REST con `requests` (sin SDK). En local: carpeta `media/` servida por Flask en `/media/<path>`.
- LLM e imágenes: Google Gemini API con el SDK `google-genai`. Modelos por variable de entorno (los nombres cambian; nunca hardcodear): `ESTUDIO_TEXT_MODEL` (default `gemini-4-neon`), `ESTUDIO_VISION_MODEL` (default `gemini-4-hydrogen`), `ESTUDIO_IMAGE_MODEL` (default `gemini-nano-banana-3`); revisados el 10 dic 2026, la familia 2.5 ya se retiró. Texto con `response_mime_type="application/json"`. Imagen con `response_modalities=["IMAGE"]` y `image_config=types.ImageConfig(aspect_ratio=...)`; leer bytes de `part.inline_data.data`.
- Proveedor falso `LLM_PROVIDER=fake` que devuelve JSON e imágenes PNG de relleno deterministas, para probar todo sin gastar tokens.
- WhatsApp: WhatsApp Cloud API oficial de Meta (Graph API, versión en `GRAPH_VERSION`, default `v21.0`). NO usar Baileys/Evolution (no oficiales, riesgo de bloqueo del número). `WHATSAPP_DRY_RUN=1` imprime los mensajes en consola en vez de enviarlos.
- Trabajos largos (el pipeline tarda minutos; Heroku corta requests a los 30 s): el webhook responde 200 de inmediato y ejecuta en un `ThreadPoolExecutor(max_workers=1)`; estado del trabajo en la tabla `jobs`. El cron corre síncrono en su propio proceso.
- Progreso en vivo: el pipeline llama `progress.step/done/warn/skip` (no hacen nada fuera de un trabajo). Los pasos se guardan en `jobs.progress` (migración 013); sin esa columna se degrada a mostrar el paso actual en `jobs.message`. El panel consulta `/admin/contenido/job/<id>` cada 3 s y, al recargar, retoma el último trabajo del día (`JobRunner.latest_for`).

## Límites de WhatsApp y cómo se resuelven
- Fuera de la ventana de 24 h solo se puede iniciar con plantilla aprobada. A las 6:00 am se manda la plantilla `valac_paquete_listo` (categoría UTILITY, idioma `es_MX`, cuerpo: "Tu paquete VALAC del {{1}} está listo. Responde VER para recibirlo aquí."). Si Gil escribió en las últimas 24 h (guardar `last_inbound_at`), se manda el paquete directo sin plantilla.
- Al responder VER se mandan los bloques como mensajes separados, en orden de ejecución: cada texto que Gil debe copiar es UN mensaje solo (para copiarlo con presión larga), máximo 4,000 caracteres por mensaje (partir por párrafo si excede), imágenes como mensaje `image` con `link` público y `caption` corto. Primer mensaje: encabezado + link al panel del día.
- Seguridad: validar `X-Hub-Signature-256` con `WHATSAPP_APP_SECRET`; ignorar mensajes de cualquier número distinto a `GIL_WHATSAPP`; verificación GET del webhook con `WHATSAPP_VERIFY_TOKEN`.

## Comandos (por WhatsApp y por el panel)
- `Paquete de hoy` / `Ejecutar ahora` / `Paquete del 11 de diciembre` → corre el pipeline para esa fecha (parsear fechas en español).
- `VER` → reenvía el último paquete.
- `Resultados: vistas 1200, DMs 3, citas 1, nota: ...` → guarda resultados del paquete de ayer (o de la fecha si se indica). Responde "Registrado" + ajuste de 1 línea si aplica.
- `Revisión semanal` → análisis de 7 paquetes + resultados: qué ganó, 1 ajuste, pieza para Juan (mejor reel por DMs/vistas + caption + palabra clave), foco de la semana.
- `Caption para: …`, `Responde este DM: …`, `Prepara mi cita con: …` → una llamada al LLM con todo el knowledge; respuesta en un solo mensaje listo para copiar.
- `Corrige 2: los dedos` → regenera la imagen 2 del paquete actual con esa corrección (mismo brief + corrección).
- `Ruta del mes:` + texto → reemplaza la ruta activa (tabla `settings`).
- Foto o video con texto `Material: descripción` → se descarga de WhatsApp, se sube a storage y se guarda como material real (`assets`), con descripción automática por `VISION_MODEL`.
- `Ayuda` → lista de comandos.

## Formato del paquete (lo que ve Gil, en este orden)
`HOY · [fecha] · [fase] · palabra clave: [PALABRA] · [puntaje]/100 · [minutos] min`
1. Imágenes (Feed 4:5, Story 1–3 9:16) o instrucción de material real/grabación de pantalla.
2. Instagram post: hora de publicación, texto en pantalla con segundos, tipo de música, caption, caption corta, hashtags, texto alternativo.
3. Stories 1–3: texto para Instagram + sticker (la 3 con palabra clave + sticker de WhatsApp).
4. WhatsApp del día para clientes/referidos (con `[Nombre]`).
5. Respuesta guardada para DMs con la palabra clave (2 horarios editables).
6. Línea: `Resultados: vistas __, DMs __, citas __`.
7. Una línea: por qué ganó y qué número revisar en 48 h.
Domingos además: revisión semanal + pieza para Juan.

## Calidad
- Todo módulo con lógica tiene prueba en `tests/` que corre con `LLM_PROVIDER=fake` y `WHATSAPP_DRY_RUN=1`. `pytest` debe pasar antes de dar una fase por terminada.
- Nada de `TODO`, `pass` de relleno ni "aquí va la lógica". Si algo no se puede hacer, dilo y propone alternativa.
- Secrets solo por variables de entorno; `.env.example` completo; nunca commitear `.env`.
