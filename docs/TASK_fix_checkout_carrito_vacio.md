# Tarea: arreglar el error 500 de `/checkout` con el carrito vacío

> **Estado (15 dic 2026): hecho en la rama `fix/checkout-carrito-vacio`**, pendiente de mergear a `main` y desplegar. Además del link de checkout se corrigieron 3 `url_for` rotos en `order_success.html` y `pago_en_proceso.html` (templates sin ruta que los use). `tests/store/test_templates.py` prueba `GET /checkout` con el carrito vacío y que todo `url_for('...')` de los templates exista.

Documento para trabajar esta tarea en un chat aparte. Es autocontenido.

## El bug

- Si alguien entra a `/checkout` con el carrito vacío, la tienda responde **500**.
- Causa: `valac_jewelry/templates/checkout_luxury.html`, línea 392, usa `url_for('collection.collection')`. Ese endpoint no existe: el blueprint `collection` (`valac_jewelry/routes/collection.py`) expone `collection_home` en la ruta `/collection/`. Jinja lanza `BuildError` al armar el link "Ver colección" del estado vacío.
- Se introdujo en el commit `3ca0009`.
- Fix esperado (1 línea):

```diff
-<a href="{{ url_for('collection.collection') }}" class="ck-cta ck-cta-primary" ...>
+<a href="{{ url_for('collection.collection_home') }}" class="ck-cta ck-cta-primary" ...>
```

- Antes de cambiarlo, busca el mismo error en otros templates: `grep -rn "url_for('collection.collection')" valac_jewelry/templates`.

## Pasos

1. Clona y crea la branch desde `main` actualizado:
   ```powershell
   git clone github-gilva20:GILVA20/valac_jewelry.git valac_jewelry_checkout
   cd valac_jewelry_checkout
   git checkout main; git pull origin main
   git checkout -b fix/checkout-carrito-vacio
   ```
2. Entorno: Python 3.12 (`python -m venv venv; .\venv\Scripts\pip install -r requirements.txt`). Copia el `.env` del repo original si necesitas levantar la app; no lo commitees.
3. **Test primero (debe fallar antes del fix):** en `tests/` agrega un test que haga `GET /checkout` con la sesión sin carrito y verifique que **no** es 500 (200 con el mensaje de carrito vacío, o el redirect que ya hace la ruta). Usa una app de prueba sin red ni Supabase real (mira cómo lo hacen los tests existentes de la tienda).
4. Aplica el fix de la línea 392 y cualquier otro `url_for` roto que encuentres.
5. Corre las pruebas: `.\venv\Scripts\python.exe -m pytest -q tests`. Todo debe pasar (hoy: 533 passed, 1 skipped, incluyendo `tests/estudio`).
6. Commit: `fix: link a colección roto en checkout con carrito vacío` (con el trailer `Co-authored-by` si lo hace un agente).

## Merge (regla de Gil)

Se van a mergear varias branches a la vez, así que **siempre** se actualiza con `main` justo antes de mergear y se vuelven a correr las pruebas:

```powershell
git checkout main; git pull origin main
git checkout fix/checkout-carrito-vacio; git merge main     # o rebase; resuelve conflictos aquí
.\venv\Scripts\python.exe -m pytest -q tests
git checkout main; git pull origin main                     # otra vez, por si alguien mergeó mientras
git merge --ff-only fix/checkout-carrito-vacio
git push origin main
```

- La rama principal se llama **`main`** (no `master`).
- **No** hagas `git push heroku` sin el OK de Gil. Producción (Heroku app `valacjoyas`) se despliega aparte, con `git push heroku main`, después de mergear todas las branches.
- Nada de `push --force`, `reset --hard` ni borrar branches de otros.

## Verificación en producción (después del deploy, con OK de Gil)

```powershell
curl.exe -s -o NUL -w "%{http_code}" -H "X-Forwarded-Proto: https" -H "Host: www.valacjoyas.com" https://valacjoyas-30069d391fea.herokuapp.com/checkout
```

Debe dar 200 o 302, nunca 500. (Cloudflare bloquea curl a www.valacjoyas.com; por eso se prueba contra el host de Heroku.)
