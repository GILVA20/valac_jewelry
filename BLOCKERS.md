# BLOCKERS.md: lo que necesita a Gil

Orden sugerido. Cada punto trae el paso exacto.

## 1. 🔴 Secretos expuestos (antes que nada)

Ver `AUDIT.md` §6. Haz el repo privado (GitHub → Settings → General → Danger Zone → *Change visibility*) y rota `MP_ACCESS_TOKEN`, `MAIL_PASSWORD`, `ADMIN_PASSWORD`, `SECRET_KEY` y `ClientSecretMercadoLibre`.

El 4 dic se compartio un log HTTP/2 con una clave `service_role` completa. No se modifico ninguna credencial. La invalidacion de la clave expuesta sigue pendiente del propietario; el codigo ahora suprime esos logs, pero eso no revoca la clave.

## 2. Gmail OAuth → `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`

1. https://console.cloud.google.com → crea o elige un proyecto (p. ej. `valac-imports`).
2. *APIs & Services → Library* → **Gmail API** → *Enable*.
3. *APIs & Services → OAuth consent screen* (Google Auth Platform):
   - *User type*: **External**. Nombre de la app: `valac-imports`. Usa tu correo como soporte y contacto.
   - *Data access / Scopes*: agrega `https://www.googleapis.com/auth/gmail.readonly` y `https://www.googleapis.com/auth/gmail.compose`.
   - *Audience*: pulsa **Publish app → In production**. En *Testing*, el refresh token caduca a los 7 días. Google mostrará "app no verificada"; para uso personal está bien.
4. *Clients → Create client* → tipo **Desktop app** → descarga el JSON como `client_secret.json` en la **raíz del repo**. Está ignorado por git (`.gitignore`); bórralo al terminar.
5. Corre:
   ```powershell
   .\venv\Scripts\python.exe -m valac_imports.scripts.gmail_auth client_secret.json
   ```
   Se abre el navegador → elige tu cuenta → "Avanzado → Ir a valac-imports (no seguro)" → *Permitir*. El script imprime **solo** las 3 líneas `GMAIL_*=...` para pegarlas en `.env`.
6. Verifica:
   ```powershell
   .\venv\Scripts\python.exe -m valac_imports.scripts.list_nivoda
   ```
   Debe imprimir asuntos de correos de nivoda.com.
7. Borra `client_secret.json`.

## 3. Supabase: `SUPABASE_SERVICE_ROLE_KEY` + migración

1. Supabase → tu proyecto → **Project Settings → API Keys**. Copia la **`service_role`** (en la UI nueva: *Secret keys → `sb_secret_...`*; cualquiera de las dos sirve).
2. Agrégala a `.env` como `SUPABASE_SERVICE_ROLE_KEY=...` y en el host solo para los procesos `web` y `worker` del backend. **Nunca** la pongas en templates ni en JS.
3. **SQL Editor → New query** → pega `migrations/010_imports_schema.sql` → *Run*. Solo crea objetos en el schema `imports` y el bucket privado `imports-docs`.
4. **Project Settings → Data API → Exposed schemas** → agrega `imports` → *Save*.
5. Verifica:
   ```powershell
   .\venv\Scripts\python.exe -m valac_imports.scripts.check_supabase
   ```

## 4. Rastreo FedEx (para ver dónde va cada guía)

**Por defecto (`FEDEX_TRACKER=17track`, sin cuenta FedEx):** el sistema consulta la API de 17TRACK, que rastrea FedEx cada 6–12 h y trae los textos originales de FedEx. Cada guía se registra sola la primera vez (gasta 1 del cupo; cuentas nuevas: 200 gratis de una vez). Leer resultados no gasta cupo.

1. Crea cuenta en https://api.17track.net (correo, sin tarjeta) → *Settings* → copia la **Security Key** → `.env`: `TRACK17_TOKEN=...`.
2. Prueba: `.\venv\Scripts\python.exe -m valac_imports.scripts.track 385866802913`. La primera vez dice "registrada en 17TRACK"; repítelo en 2–5 min y salen los escaneos.
3. fedex.com no se puede automatizar: bloquea navegadores automatizados (Akamai) con un falso "We can't find that tracking number".

**Opcional (API oficial, `FEDEX_TRACKER=api`):** developer.fedex.com → proyecto con *Basic Integrated Visibility* → *Production key* (pide número de cuenta de envío FedEx de 9 dígitos). Llaves → `FEDEX_API_KEY`, `FEDEX_SECRET_KEY`, `FEDEX_ENV=production`. Las llaves "Clave de prueba" solo sirven con `FEDEX_ENV=sandbox`.

## 5. Pendientes que no bloquean el código

- **Datos del importador** en `.env` (para la carta, el .zip y el correo): `IMPORTER_NAME`, `IMPORTER_RFC`, `IMPORTER_PLACE` (p. ej. "Progreso de Obregón, Hidalgo"). Opcional: `SIMPLIFIED_LIMIT_USD` (límite vigente del despacho simplificado) y `FEDEX_REPLY_TO`.
- **Revisa el texto de la carta** (`valac_imports/documents/templates/carta_art54.docx`): es un borrador mío. Si tienes tu plantilla, reemplázala conservando los marcadores `{{ … }}` (lista en `scripts/make_art54_template.py`).
- **Worker en el host:** el `Procfile` ya tiene `worker:`. Escálalo (1 instancia) solo después de los puntos 2–4; sin `SUPABASE_SERVICE_ROLE_KEY` sale con código 2.
- **Decision de despliegue (4 dic):** no activar dynos adicionales ni cambiar buildpacks. El dashboard funciona en el proceso web existente; los polls y el digest requieren conservar un worker local o habilitarlo por separado en el futuro.
- **Borradores en Gmail:** cuando quieras que el sistema los cree, agrega `ALLOW_GMAIL_DRAFTS=1` (requiere el scope `gmail.compose`, que ya pide `gmail_auth`).
- **ntfy:** instala la app ntfy en el celular, suscríbete a un topic largo y aleatorio y ponlo en `NTFY_TOPIC`. Deja `NOTIFY_DRY_RUN=1` hasta probar.
- **LibreOffice** (carta en PDF): `winget install TheDocumentFoundation.LibreOffice`.
- **LibreOffice en Heroku:** el stack actual es `heroku-24` con `heroku/python`; no ejecuta el Dockerfile. Las cartas PDF necesitan `soffice` en el host. Este despliegue conserva los buildpacks existentes y no instala paquetes del sistema.
- **Docker:** no está instalado; el `Dockerfile` no se verificó.
- **BBVA:** activa las notificaciones por correo de transferencias internacionales; con el primer correo se escribe el parser `bbva_transfer`.
- **Archivos reales** (INE, CSF, `firma.png`): súbelos desde `/admin/envios/config`. No se buscan identificaciones en correos ni en adjuntos del chat. INE/CSF se pueden descargar desde la biblioteca admin y se reutilizan en los paquetes; la firma no se expone para descarga.

## 6. Recuperar facturas y certificados históricos

- Corre `.\venv\Scripts\python.exe -m valac_imports.scripts.recover_documents --source gmail --since 2026-11-01 --max 500 --dry-run` para revisar asociaciones; omite `--dry-run` para guardar en el bucket privado. No se generan avisos ni borradores.
- El dump anterior solo conserva texto extraído; no contiene los bytes originales de los PDF. `--source dump --dry-run` lo reporta y no realiza descargas de red.
- Enlaces que piden login, devuelven HTML o van a un host no admitido quedan para revisión. No se intenta evadir login ni protección anti-bots. Si el proveedor usa un dominio nuevo, hace falta verificarlo antes de incorporarlo.
- Los certificados sin una referencia verificable o con varias piedras posibles requieren asociación manual; no se copian documentos indiscriminadamente entre guías.

## 7. Configuracion de Heroku antes del despliegue manual

- Consulta de solo lectura el 4 dic: en `valacjoyas` falta `SUPABASE_SERVICE_ROLE_KEY`. Agregarla en Heroku Dashboard > Settings > Config Vars para que funcione el dashboard de imports; el archivo `.env` local no se despliega.
- Tambien faltan `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` y `TRACK17_TOKEN`. Gmail solo es necesario en el proceso que consulta correos; `TRACK17_TOKEN` permite el rastreo manual desde la web.
- No se modificaron Config Vars ni se activaron dynos. Si se mantiene el worker local, sus actualizaciones guardadas en Supabase se veran en la web desplegada sin un worker adicional en Heroku.
- Las cartas PDF siguen necesitando LibreOffice en el host que las genera. El buildpack Python actual no lo instala.
