# CLAUDE.md — valac-imports

Sistema que sigue cada diamante importado de Nivoda (compra → pago → envío FedEx → aduana de Toluca → entrega), arma solo el paquete de documentos para FedEx y avisa a Gil únicamente cuando debe actuar.

**La especificación completa está en `docs/ARQUITECTURA.md`.** Léela entera antes de escribir código. Este archivo define las reglas, los límites y el orden de trabajo; si algo aquí contradice a la arquitectura, gana este archivo.

---

## 1. Reglas de oro (no negociables)

1. **Human-in-the-loop.** El sistema nunca envía nada a FedEx, Nivoda ni a nadie. Llega hasta el borrador. No pidas ni uses el scope `gmail.send`.
2. **Nunca inventes datos legales.** La carta Art. 54 se firma bajo protesta. Si falta un campo (factura, fecha, valor, fracción, descripción), el código **falla explícitamente** y lo reporta; jamás pone un valor por defecto, un placeholder ni una suposición.
3. **No adivines al parsear.** Si un regex no encuentra un campo, `result='error'` en `processed_messages` y alerta "revisar correo". Nada de `or ''`, `or 0` para rellenar.
4. **Los estados solo avanzan** (excepto `CUSTOMS_HOLD`, ver arquitectura §4). Toda transición pasa por `TRANSITIONS` en `domain/states.py`.
5. **Idempotencia en todo.** Correr cualquier job dos veces no duplica filas, documentos, alertas ni borradores.
6. **Montos en `Decimal`**, nunca `float`. En BD, `numeric(12,2)`.
7. **Una guía = un .zip = un correo.** Nunca juntar guías.

## 2. Límites de esta sesión autónoma

Trabajas sin supervisión. Estos límites protegen datos reales:

- **Git:** solo en la branch `fecture/CreateDiamondTracker` (decisión de Gil: no se crea `feat/valac-imports`). Solo commits locales: **prohibido cualquier `git push`** (de cualquier branch), merge, rebase, `reset --hard`, `push --force`, borrar branches o tocar los `stash` existentes.
- **Supabase:** todas las tablas nuevas van en el schema `imports`. Prohibido `DROP`, `ALTER`, `TRUNCATE`, `DELETE` o `UPDATE` sobre cualquier tabla o schema que ya exista. Todo DDL vive en `migrations/` como archivos numerados. **No apliques migraciones** (no hay connection string de la BD): escríbelas y deja en `BLOCKERS.md` el paso para que Gil las corra en el SQL Editor.
- **Storage:** solo un bucket nuevo y privado `imports-docs`. No toques buckets existentes.
- **Gmail:** solo lectura. **No crees borradores reales** esta noche: `users.drafts.create` se prueba con mocks.
- **FedEx:** solo sandbox. Si no hay credenciales, mocks.
- **WhatsApp / push:** no envíes notificaciones reales; usa un `notify` en modo `dry_run` que solo loguea.
- **Datos personales:** INE, CSF y `firma.png` son **dummies** generados por ti (`tests/assets/`). No busques, copies ni subas los reales.
- **Secretos:** nunca imprimas, loguees ni commitees valores de `.env`. Si encuentras secretos commiteados, **no los muevas tú**: anótalo en `AUDIT.md` como crítico.
- **Dependencias:** puedes instalar paquetes de PyPI en el `venv/` del repo. La máquina es Windows: no hay `apt`, Docker ni LibreOffice instalados (ver §4.1).

Si una tarea choca con un límite: no la hagas, anótala en `BLOCKERS.md` y sigue con la siguiente.

## 3. Cómo trabajar

- **Fase -1 primero (auditoría).** Antes de escribir código del sistema, audita el repo y escribe `AUDIT.md` (ver §5).
- Una fase a la vez, en el orden de §6. Antes de cada fase, relee las secciones de la arquitectura que cita.
- **Pruebas primero** donde se pueda: parsers contra fixtures, máquina de estados contra tablas de casos, `package_ready()` contra combinaciones de documentos.
- `pytest` en verde antes de cada commit. Un commit (o pocos) por fase, con mensaje `fase N: <resumen>`.
- Mantén al día dos archivos en la raíz:
  - `PROGRESS.md` — por fase: hecho / pendiente / decisiones tomadas y por qué.
  - `BLOCKERS.md` — lo que necesita a Gil, con el paso exacto que debe hacer.
- Si te atoras más de ~20 min en algo, documéntalo en `BLOCKERS.md`, deja un mock o un `NotImplementedError` claro y avanza.
- Prefiere lo simple: funciones puras en `domain/`, I/O solo en `integrations/`.

## 4. Dónde vive el código

Primero detecta qué es este repo:

- **Si es la app Flask de VALAC (valacjoyas.com):** construye el sistema como paquete autocontenido `valac_imports/` con la estructura de la arquitectura §12.2, registra el blueprint del dashboard bajo `/admin/envios`, reutiliza el cliente de Supabase, la config y el auth existentes, y no modifiques el comportamiento de la tienda. Los únicos cambios fuera de `valac_imports/` permitidos: registrar el blueprint, agregar dependencias, agregar el proceso `worker`.
- **Si es un repo vacío o dedicado:** usa la estructura de §12.2 tal cual.

Anota la decisión en `PROGRESS.md`.

### 4.1 Hechos verificados de este repo (2 dic 2026)

Es la app Flask de VALAC. Estos hechos ganan sobre la arquitectura:

- **Python 3.12** (`.python-version`), venv en `venv/`. Arranque: `create_app()` en `valac_jewelry/__init__.py`; prod con Gunicorn (`Procfile` solo tiene `web`).
- **Migraciones:** `migrations/001`–`009` ya existen. La tuya es **`migrations/010_imports_schema.sql`**. Debe incluir `create schema if not exists imports`, RLS activado en cada tabla y `grant usage on schema imports` + `grant all on all tables/sequences in schema imports to service_role`.
- **Cliente Supabase:** `app.supabase` usa `SUPABASE_KEY`, que es la key **anon**. Con RLS sin políticas, anon no puede leer ni escribir en `imports`. El worker usa un cliente propio con `SUPABASE_SERVICE_ROLE_KEY` (aún no existe en `.env` → BLOCKERS), y el web solo lee mediante ese cliente desde vistas admin protegidas. Usa `client.schema("imports").table(...)`; Gil debe agregar `imports` en Supabase → Settings → API → *Exposed schemas* (→ BLOCKERS).
- **Auth:** no hay Supabase Auth. Se usa Flask-Login con un único `AdminUser` (`auth` blueprint). Ignora arquitectura §10.4 (magic link): protege el dashboard con `@login_required` + `current_user.is_admin`.
- **Rutas:** Flask-Admin ya ocupa `/admin` (endpoint `admin`, vistas `supabase_products`, `sales`, `payments`, `reports`, `analytics`). Registra un blueprint `imports_dashboard` con `url_prefix="/admin/envios"`; no uses `envios` como endpoint de Flask-Admin. En todo este documento `/envios` = `/admin/envios`.
- **Credenciales:** en `.env` **no existen** variables de Gmail, FedEx, ntfy/Pushover ni WhatsApp. Usa estos nombres: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`, `FEDEX_API_KEY`, `FEDEX_SECRET_KEY`, `FEDEX_ENV=sandbox`, `NTFY_TOPIC`, `NOTIFY_DRY_RUN=1`, `SUPABASE_SERVICE_ROLE_KEY`. Si faltan, mocks + BLOCKERS. No leas `.env` con herramientas de lectura; carga variables con `python-dotenv` en código.
- **Tests:** `tests/` está vacío y no hay `pytest.ini`. Pon los tuyos en `tests/imports/`, con un `conftest.py` que **no** llame `create_app()` contra Supabase real ni haga red (usa mocks). Para el blueprint, crea una app Flask mínima de prueba.
- **Docker / LibreOffice:** no están instalados. Escribe el `Dockerfile`, pero no lo verifiques (→ BLOCKERS). Los tests que necesitan `soffice` usan `pytest.mark.skipif(shutil.which("soffice") is None)`. El test "falla si falta un campo" **no** depende de `soffice` y debe correr siempre.
- **Carpetas ajenas** en la raíz (`valacstudio/`, `valac-cobranza-joyas/`, `elo-design-studio/`, `gem-vault-control-main/`, `spa/`, etc.): no las toques; solo menciónalas en `AUDIT.md` si representan un riesgo.

## 5. Fase -1: auditoría del repo → `AUDIT.md`

Sin modificar nada, revisa y escribe `AUDIT.md` con estas secciones:

1. **Qué es este repo:** stack, versión de Python, cómo arranca, estructura, cómo se despliega (Heroku/Railway/Render), tests existentes.
2. **Credenciales disponibles** (solo nombres de variables, nunca valores): Supabase (URL, anon, service_role), Gmail OAuth (client id/secret, refresh token, scopes concedidos), FedEx, ntfy/Pushover, WhatsApp. Para Gmail, verifica qué scopes trae el token y si funciona con una llamada de solo lectura (`users.getProfile`).
3. **Qué se reutiliza:** cliente de Supabase, auth/login, layout Tailwind, helpers, config.
4. **Qué falta** para cada fase (0–5), en tabla: falta · lo hago yo · lo debe dar Gil.
5. **Lo que Gil debe dar** (lista accionable): credenciales faltantes, archivos reales (INE, CSF, firma, plantilla .docx de la carta si ya existe), activar notificaciones BBVA, cuenta FedEx Developer, cambiar OAuth a "In production", etc.
6. **Lo que Gil debería quitar o arreglar:** secretos commiteados, `.env` fuera de `.gitignore`, dependencias muertas, keys de producción expuestas al frontend, `service_role` usada en el web process, buckets públicos, cualquier riesgo de seguridad. Marca cada uno: 🔴 crítico / 🟡 importante / ⚪ menor.
7. **Riesgos para el sistema nuevo** (ej. colisión de nombres de tablas, versión de Python incompatible, plan de Supabase y límites de Storage).

Commit: `fase -1: auditoría del repo`.

## 6. Fases y criterio de "hecho"

| Fase | Entregable | Hecho cuando |
|---|---|---|
| -1 | `AUDIT.md` | Auditoría completa y commiteada |
| 0 | Estructura, `migrations/010_imports_schema.sql` (schema `imports`, arquitectura §5, con RLS y grants, ver §4.1), config, cliente Gmail de solo lectura, Dockerfile con LibreOffice | `python -m valac_imports.scripts.list_nivoda` lista asuntos de correos de nivoda.com (solo asuntos en la salida). Si no hay credenciales de Gmail: el script falla con un mensaje claro de qué variable falta, queda en BLOCKERS y sigues con fixtures `synthetic` |
| 1 | Fixtures + parsers de §7.1 (menos `bbva_transfer`, que queda como stub), registro de parsers, máquina de estados, `processed_messages` | pytest en verde para cada parser; un script de backfill en modo `--dry-run` reconstruye las piedras de nov 2026 y muestra su estado sin escribir |
| 2 | Descarga de adjuntos (a Storage o, en dry-run, a disco local), `package_ready()`, armado del .zip con nombre estándar §8.2, `DESCRIPCION.txt` | Con fixtures y dummies, se genera `385527340823_Oval_0.80ct_GIA-2567717179.zip` con todos los archivos; tests de faltantes (`DOCS_PENDING`) |
| 3 | `fedex_client.py` (OAuth client credentials, sandbox), `fedex_rules.py` §7.3, `poll_fedex`, alertas en dry-run | Tests con respuestas de FedEx simuladas que llevan una piedra de `SHIPPED` a `DELIVERED`, incluyendo `CUSTOMS_HOLD` y scans tardíos ignorados |
| 4 | Carta Art. 54 (plantilla .docx propia + docxtpl + firma dummy + soffice → PDF), `email_draft.py` (MIME en el hilo, mocks), `fedex_reply` | Carta PDF generada para el caso natural; test que confirma que falla si falta cualquier campo; MIME del borrador validado en test |
| 5 | Dashboard `/admin/envios` y `/admin/envios/<id>` (mobile-first, Tailwind), APScheduler con los 5 jobs §9, `daily_digest`, `payment_allocations` con pago partido | La app levanta local, el dashboard muestra las piedras del backfill; test del pago partido NL-306195041 (1,010.39 + 179.10 = 1,189.49) |

Si terminas todo, haz una pasada final: suite completa, `docker build` (solo si Docker existe; si no, a BLOCKERS), revisión de seguridad contra arquitectura §12.1, y actualiza `PROGRESS.md` con "cómo correrlo" en 5 comandos.

## 7. Fixtures

- Baja de Gmail 3–5 correos reales por tipo de parser (remitentes nivoda.com y fedex.com, nov–dic 2026) y guarda el `plaintextBody` + headers relevantes como `.json` en `tests/fixtures/<parser>/`.
- **Anonimiza antes de guardar:** RFC, CURP, direcciones, teléfonos, correos personales, nombres de personas (incluido el de Gil), números de cuenta y CLABE. Conserva lo que el parser necesita: números NIV-, NL-, PF-, guías, certificados, montos, formas, quilates.
- No guardes adjuntos PDF reales en el repo; para pruebas, genera PDFs dummy.
- Si no hay acceso a Gmail, escribe fixtures sintéticos a partir de los ejemplos de la arquitectura §7 y márcalos como `synthetic` en el nombre del archivo.

## 8. Datos de referencia (casos reales de nov 2026)

- Natural: Oval 0.80ct G VS2, GIA 2567717179, pedido NIV-2611-17472631-1, proforma PF-17472631, factura NL-306195041, precio 1164.50 + envío 24.99 = 1189.49 USD, guía 385527340823, fracción 7102.39.01, lleva carta Art. 54.
- Laboratorio: Princess 1.60ct, IGI LG844648782, guía 385753121814, fracción 7104.91.01, sin carta salvo que la pidan.
- Pago partido: 1,010.39 (9 nov) + 179.10 (23 nov).
- Cambio de guía: 72490807780 → 22348922.
- Puerto: Toluca. Domicilio fiscal de la carta: Progreso de Obregón, Hidalgo.

## 9. Comandos útiles (actualízalos al definirlos)

```
.\venv\Scripts\python.exe -m pytest -q tests/imports
.\venv\Scripts\python.exe -m valac_imports.scripts.list_nivoda
.\venv\Scripts\python.exe -m valac_imports.scripts.backfill --dry-run --since 2026-11-01   # o --source fixtures
.\venv\Scripts\python.exe -m valac_imports.scripts.track <guía>
.\venv\Scripts\python.exe -m valac_imports.scripts.check_supabase
.\venv\Scripts\python.exe -m valac_imports.scripts.gmail_auth client_secret.json
.\venv\Scripts\python.exe -m valac_imports.worker --once
$env:IMPORTS_DEMO='1'; .\venv\Scripts\python.exe run_waitress.py   # dashboard demo en /admin/envios
docker build -t valac-imports .
```
