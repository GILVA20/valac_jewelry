# Prompt para dejar a Claude Code trabajando solo

`CLAUDE.md` ya está en la raíz y la arquitectura en `docs/ARQUITECTURA.md`.

## Antes de lanzar (10 min, en este orden)

1. **Gmail OAuth** (sin esto, Fase 0 y los fixtures reales quedan bloqueados): en Google Cloud crea un cliente OAuth "Desktop", con pantalla de consentimiento **In production**. Haz el consentimiento con `gmail.readonly` **y** `gmail.compose`, para no repetirlo en Fase 4; esta noche el código solo usa lectura. Agrega a `.env`: `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`.
2. **Supabase:** agrega a `.env` `SUPABASE_SERVICE_ROLE_KEY` (Settings → API). La `SUPABASE_KEY` actual es anon.
3. Opcional: `winget install TheDocumentFoundation.LibreOffice` para que corran los tests de PDF de la carta.
4. Lanza el agente de VS Code (Copilot Chat, modo Agent) desde la raíz del repo. VS Code ya carga `CLAUDE.md` como instrucciones; las reglas de Git y `.env` de la §2 las cumple el agente (no hay `settings.json` que las imponga).
5. Confirma que estás en `fecture/CreateDiamondTracker` con el árbol limpio (`git status`).

---

```
Vas a trabajar sin supervisión toda la noche. No me hagas preguntas: si algo
es ambiguo, toma la decisión más conservadora, anótala en PROGRESS.md y sigue.

1. Lee CLAUDE.md completo (incluida la §4.1, hechos verificados del repo)
   y después docs/ARQUITECTURA.md completo.
2. Trabaja en la branch actual `fecture/CreateDiamondTracker` (no crees otra).
   Nada de push: solo commits locales.
3. Empieza por la Fase -1: audita el repo y escribe AUDIT.md
   (qué hay, qué se reutiliza, qué falta, qué te debo dar yo y qué debo
   quitar o arreglar, con prioridad 🔴/🟡/⚪). Commitéalo.
4. Después avanza las fases 0 → 5 en orden, según la tabla de la sección 6
   de CLAUDE.md, respetando siempre los límites de la sección 2.
5. `.\venv\Scripts\python.exe -m pytest -q tests/imports` en verde antes de
   cada commit. Un commit por fase.
6. Mantén PROGRESS.md y BLOCKERS.md actualizados después de cada fase,
   no solo al final.
7. Si algo te bloquea más de 20 minutos, déjalo documentado en BLOCKERS.md
   con el paso exacto que tengo que hacer, y sigue con lo siguiente.
8. Al terminar (o si se acaba el tiempo): corre la suite completa, haz el
   commit final (sin push) y deja al inicio de PROGRESS.md un resumen de
   10 líneas: qué funciona, qué falta, y las 3 cosas que debo hacer primero
   mañana.
```

---

## Mañana, en este orden

1. `PROGRESS.md` → resumen de 10 líneas
2. `AUDIT.md` → sección 5 (lo que debes dar) y 6 (lo que debes quitar)
3. `BLOCKERS.md`
4. `git --no-pager log --oneline -15`
5. `.\venv\Scripts\python.exe -m pytest -q tests/imports`
