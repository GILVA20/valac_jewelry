---
name: valac-merge-deploy
description: "Cómo mergear una rama a main y desplegar valac_jewelry a Heroku siguiendo la regla de Gil: siempre pull de main antes de mergear, pruebas en verde, merge --ff-only, push a GitHub y Heroku, y verificar. Use when: mergear, merge a main, subir a producción, deploy a Heroku, push heroku, juntar varias branches, 'ya mergeaste', 'súbelo'."
---

# Merge y deploy de valac_jewelry (regla de Gil)

- La rama principal es **`main`** (no `master`). Remotos: `origin` (GitHub `GILVA20/valac_jewelry`) y `heroku` (app `valacjoyas`).
- También aplica al clon `C:\Repos\Personal\valac-estudio-captions-clean`: ejecuta el flujo en el clon donde está la rama, sin cambiar al otro repositorio. Antes de empezar, comprueba la rama, el árbol y los remotos; este clon tiene `origin`, pero no `heroku`.
- **Siempre `git pull origin main` antes de mergear**, porque Gil mergea varias branches a la vez. Se hace dos veces: antes de actualizar la rama y otra vez justo antes del merge final.
- No hagas merge, push ni deploy sin autorización expresa de Gil.
- **Nunca `git push heroku` sin el OK de Gil.** GitHub y Heroku son pasos distintos.
- Prohibido `push --force`, `reset --hard` o borrar branches de otros.

## Comandos (PowerShell, en orden; cada bloque depende del anterior)

Cambia `<rama>` por la branch a mergear (ej. `fix/checkout-carrito-vacio`). Usa la ruta del clon correspondiente; para Estudio es `C:\Repos\Personal\valac-estudio-captions-clean`. Si no existe su `venv`, usa un entorno de Python preparado para ese clon. Si falta el remoto `heroku`, detente antes del push a Heroku: no lo agregues ni cambies de clon sin autorización.

```powershell
cd C:\Repos\Personal\valac_jewelry
# Para la rama del Estudio, usa en su lugar:
# cd C:\Repos\Personal\valac-estudio-captions-clean

# 1. Trae main actualizado
git checkout main
git pull origin main

# 2. Pon la rama al día con main (si nadie subió nada, dice "Already up to date")
git checkout <rama>
git merge main

# 3. Pruebas: todas en verde (15 dic 2026: "535 passed, 1 skipped"). Si algo falla, detente aquí
.\venv\Scripts\python.exe -m pytest -q tests

# 4. Pull otra vez justo antes de mergear, por si alguien subió algo mientras
git checkout main
git pull origin main
git merge --ff-only <rama>

# 5. Sube a GitHub y (con OK de Gil) a producción
git push origin main
git push heroku main

# 6. Verifica: la tienda responde y hay release nueva
curl.exe -s -o NUL -w "%{http_code}`n" -H "X-Forwarded-Proto: https" -H "Host: www.valacjoyas.com" https://valacjoyas-30069d391fea.herokuapp.com/
heroku releases -a valacjoyas -n 1
heroku logs -a valacjoyas -n 200 | Select-String "Traceback|Error"
```

## Varias branches a la vez

Repite los pasos 1 a 4 por cada rama, una por una (después de cada merge, `main` cambia y la siguiente rama debe actualizarse con él). Haz el paso 5 (push a Heroku) **una sola vez al final**, con todas mergeadas y las pruebas en verde.

## Problemas comunes

- **"Not possible to fast-forward" en el paso 4:** alguien subió algo a `main` entre medio. Regresa al paso 2 y repite.
- **Conflictos en el paso 2:** resuélvelos en la rama, nunca en `main`; luego vuelve a correr las pruebas.
- **El push a Heroku** tarda 3–4 min y debe terminar con `Released vN` y `Verifying deploy... done.`
- **Verificar con curl:** Cloudflare bloquea curl a `www.valacjoyas.com` (403); por eso se prueba contra el host de Heroku con los headers `X-Forwarded-Proto` y `Host`.
- **Cambios en templates del Estudio:** si cambiaste clases de Tailwind en `valac_estudio/web/templates`, corre `npm run build-css-estudio` y commitea `valac_estudio/web/static/estudio.css` antes de mergear (Heroku no corre Node).
- **Migraciones nuevas en `migrations/`:** Gil las corre a mano en el SQL Editor de Supabase; no las apliques tú.
- **Sandbox del agente:** si `git pull`/`push` fallan con `ssh.exe ... NtCreateDirectoryObject ... 0xC0000022` o el venv dice `No Python at ...`, es el sandbox de la sesión; entrégale a Gil estos comandos para que los corra en su terminal.

## Learnings

- 15 dic 2026: con el sandbox activo, el agente no pudo hacer pull/push ni correr el venv a mitad del merge; Gil corrió los comandos de arriba en su terminal.
