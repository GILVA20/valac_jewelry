# AUDIT.md: auditoría del repo para `valac-imports`

Fecha: 2 dic 2026 · Branch: `fecture/CreateDiamondTracker` · Auditoría sin modificar código de la tienda.

## 1. Qué es este repo

- **App Flask de VALAC Joyas** (valacjoyas.com). Python **3.12.10** (`.python-version`), venv en `venv/`.
- **Arranque:** `create_app()` en `valac_jewelry/__init__.py`; el `Procfile` corre `web: gunicorn valac_jewelry.app:app` (un solo proceso, sin `worker`). En dev usa `run_waitress.py` (puerto 5000).
- **Despliegue:** el `Procfile` sugiere Heroku/Railway, pero no hay `railway.json`, `render.yaml` ni `app.json`; no se puede confirmar el host.
- **Estructura:** `valac_jewelry/` (rutas, servicios, templates), `migrations/001`–`009`, `static/` (Tailwind compilado en `output.css`) y `spa/cobranza` (build de la SPA de Cobranza).
- **Carpetas ajenas en la raíz:** `valacstudio/`, `valac-cobranza-joyas/`, `elo-design-studio/`, `gem-vault-control-main/`, `ipmtest-setup/`, `plan/`, `findings/` y `prompts/`.
- **Tests existentes:** ninguno (`tests/` solo tiene `__pycache__`). No hay `pytest.ini` ni `pyproject.toml`. `pytest 9.1.1` está instalado.
- **Admin:** Flask-Admin en `/admin` con vistas `supabase_products`, `bulk_upload`, `admin_orders`, `sales`, `payments`, `reports`, `analytics`, `admin_coupons`, `admin_reviews` y `admin_promo`. Además hay blueprints bajo `/admin/cobranza`.

## 2. Credenciales disponibles (solo nombres)

| Servicio | Variables en `.env` | Estado |
|---|---|---|
| Supabase | `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_STORAGE_URL` | `SUPABASE_KEY` es la key **anon** (decodificada: `role=anon`). **No hay `SUPABASE_SERVICE_ROLE_KEY`.** |
| Gmail OAuth | — | **No existe** ninguna variable `GMAIL_*` ni archivo `token.json` o `credentials.json`. No se pudieron verificar scopes ni `users.getProfile`. |
| FedEx | — | No existe. |
| ntfy / Pushover | — | No existe. |
| WhatsApp Cloud | — | No existe. |
| Otros | `SECRET_KEY`, `ADMIN_USERNAME`/`ADMIN_PASSWORD`, `MP_*`, `ClientIDMercadoLibre*`, `MAIL_*`, `ANTHROPIC_API_KEY`, `GOOGLE_GENAI_API_KEY`, `META_PIXEL_ID` | Existen. |

## 3. Qué se reutiliza

- **Auth:** Flask-Login + `AdminUser` (`valac_jewelry/auth.py`), con `@login_required` + `current_user.is_admin`, igual que `routes/cobranza.py`.
- **Registro de blueprints:** patrón `url_prefix="/admin/<algo>"` de Cobranza, para `/admin/envios`.
- **Config:** `python-dotenv` y `os.environ`. El paquete nuevo lee sus propias variables y no toca `Config`.
- **Supabase:** el SDK `supabase==2.12.0` sí, pero el cliente `app.supabase` (anon) **no**: el sistema nuevo usa un cliente propio con `service_role` (ver §7).
- **Tailwind:** `static/css/output.css`. El `content` de `tailwind.config.js` solo escanea `valac_jewelry/templates/**`, así que las clases nuevas en `valac_imports/templates` no se compilan hasta agregar la ruta y correr `npm run build-css` (no hay `node_modules`).
- **Dependencias ya instaladas:** `google-api-python-client`, `google-auth`, `requests`, `httpx` y `pillow`.

## 4. Qué falta por fase

| Fase | Falta | Lo hago yo | Lo debe dar Gil |
|---|---|---|---|
| 0 | Paquete, migración, cliente Gmail, Dockerfile | Paquete `valac_imports/`, `migrations/010_imports_schema.sql`, cliente Gmail de solo lectura, script `list_nivoda`, Dockerfile | Gmail OAuth (`GMAIL_*`); aplicar la migración; exponer el schema `imports`; `SUPABASE_SERVICE_ROLE_KEY` |
| 1 | Fixtures, parsers, máquina de estados, backfill | Fixtures `synthetic` (sin acceso a Gmail), 9 parsers + stub BBVA, `states.py`, backfill `--dry-run` | Correos reales para reemplazar los fixtures sintéticos |
| 2 | Adjuntos, `package_ready()`, .zip | Todo, con dummies en `tests/assets/` | INE, CSF y firma reales, en Storage privado (nunca en el repo) |
| 3 | Cliente FedEx, reglas, `poll_fedex` | Cliente OAuth (sandbox) + mocks, `fedex_rules.py` | Cuenta FedEx Developer + proyecto Track API (`FEDEX_API_KEY`/`FEDEX_SECRET_KEY`) |
| 4 | Carta Art. 54, borrador MIME | Plantilla .docx propia, `docxtpl`, MIME con mocks | Revisar el texto legal de la carta; instalar LibreOffice para el PDF; agregar el scope `gmail.compose` |
| 5 | Dashboard, jobs, digest, pagos | Blueprint `/admin/envios`, APScheduler, `daily_digest`, asignación de pagos | `NTFY_TOPIC`; proceso `worker` en el host; activar notificaciones BBVA |

## 5. Lo que Gil debe dar

1. **Gmail OAuth** en modo *In production*: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`, con scopes `gmail.readonly` + `gmail.compose` (pasos en `BLOCKERS.md`).
2. **`SUPABASE_SERVICE_ROLE_KEY`** en `.env` y en el host (solo para el worker y el dashboard admin).
3. **Aplicar** `migrations/010_imports_schema.sql` en el SQL Editor y agregar `imports` a *Exposed schemas*.
4. **Crear el bucket privado** `imports-docs` (lo incluye la migración; verificarlo).
5. **FedEx Developer:** proyecto con Track API en sandbox y luego en producción.
6. **ntfy:** elegir un topic difícil de adivinar y ponerlo en `NTFY_TOPIC`. WhatsApp Cloud API después.
7. **BBVA:** activar las notificaciones por correo de transferencias internacionales y mandar el primer correo real para escribir `bbva_transfer`.
8. **Archivos reales** (subirlos a Storage privado, no al repo): INE, CSF del mes, `firma.png` con fondo transparente y, si existe, la plantilla .docx de la carta que ya usas.
9. **LibreOffice** en Windows (`winget install TheDocumentFoundation.LibreOffice`) para convertir la carta a PDF localmente.

## 6. Lo que Gil debería quitar o arreglar

| Pri. | Hallazgo | Acción |
|---|---|---|
| 🔴 | **`.env` commiteado en el historial** (commits `1030aff` → `fedacdf`, 7 commits) y presente en ramas remotas (`origin/MultipleImagenes`, `origin/WAmessage`). **El repo es PÚBLICO.** Comparado sin imprimir valores: `SUPABASE_KEY`, `SECRET_KEY`, `ADMIN_PASSWORD`, `MP_ACCESS_TOKEN` (prod), `MP_ACCESS_TOKEN_TEST`, `ClientSecretMercadoLibre` y `MAIL_PASSWORD` **siguen vigentes**. | 1) Hacer el repo privado ya. 2) Rotar en este orden: `MP_ACCESS_TOKEN` (prod), `MAIL_PASSWORD` (app password de Gmail), `ADMIN_PASSWORD`, `SECRET_KEY`, `ClientSecretMercadoLibre` y las keys de test. 3) Purgar el historial con `git filter-repo --path .env --invert-paths` (ya está en requirements) + force push, coordinado. |
| 🔴 | `auth.py:22` loguea `request.form` en DEBUG, **incluida la contraseña**, y `__init__.py` fija `logging.basicConfig(level=DEBUG)` global, también en producción. | Quitar ese log; nivel INFO en producción. |
| 🟡 | `auth.py`: `next` sin validar (open redirect), comparación de contraseña no constante y login sin rate limit. | `url_has_allowed_host_and_scheme` o validar que `next` empiece con `/`; `hmac.compare_digest`; limitar intentos. |
| 🟡 | Archivos de datos en git: `inventarioGil.xlsx`, `elo-design-studio-main.zip` (650 KB) y CSV de productos. | Revisar si exponen costos o inventario; sacarlos del repo si es así. |
| 🟡 | `requirements.txt` con dependencias muertas o duplicadas: `Flask-SQLAlchemy`, `SQLAlchemy`, `psycopg2` + `psycopg2-binary`, `firebase-admin`, `uvicorn`, `watchgod`, `Cython`, `graphviz`, `git-filter-repo`. | Limpiar; reduce el tamaño de la imagen y la superficie de ataque. |
| 🟡 | `.gitignore` ignora `.vscode/` pero no `.claude/`, `*.zip` ni `*.xlsx`. | Agregar según convenga. |
| ⚪ | La anon key de Supabase está en `base.html` y en `spa/cobranza/assets/*.js`. Es pública por diseño, siempre que **todas** las tablas `public` tengan RLS (la migración `009` lo hace para `cob_*`). | Revisar RLS en `products`, `orders`, `coupons`, etc. |
| ⚪ | Archivo de credenciales Firebase en `.gitignore`: no está en el historial (verificado). | Nada. |

## 7. Riesgos para el sistema nuevo

- **Anon vs. RLS:** con RLS sin políticas, `app.supabase` (anon) no ve `imports.*`. Es intencional: solo `service_role` accede. Si alguien agrega políticas `to anon`, se expone PII (INE, RFC). La migración no crea políticas.
- **Schema no expuesto:** sin `imports` en *Exposed schemas*, PostgREST responde 404 o `PGRST106`.
- **Sin colisión de nombres:** las tablas viven en `imports` (no chocan con `public.payments`, `public.orders` ni `cob_*`). El blueprint usa el endpoint `imports_dashboard`, distinto de Flask-Admin `payments`.
- **Proceso worker:** el `Procfile` solo tiene `web` con `--workers 1`. Si APScheduler corriera dentro del web, se duplicaría con más workers; por eso va en un proceso aparte (`worker:`).
- **LibreOffice/Docker:** no están instalados en la máquina de desarrollo. La carta en PDF solo se verifica en Docker o tras instalar LibreOffice.
- **Storage:** en el plan gratuito de Supabase el límite es de 1 GB; un .zip por piedra (~3–5 MB) da para cientos de piedras.
- **Python 3.12:** compatible con `docxtpl`, `pypdf` y `APScheduler 3.x`.
- **Tailwind:** las clases nuevas requieren recompilar `output.css` (ver §3).
