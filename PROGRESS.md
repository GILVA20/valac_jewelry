# PROGRESS.md: valac-imports

## Decisiones globales

- **Dónde vive:** el repo es la app Flask de VALAC → paquete autocontenido `valac_imports/`. Fuera de él solo cambia: registro del blueprint en `valac_jewelry/__init__.py`, `requirements.txt`, `Procfile` (`worker`), `.gitignore` y `migrations/010_imports_schema.sql`.
- **Branch:** `fecture/CreateDiamondTracker` (decisión de Gil), solo commits locales.
- **Arnés:** agente de VS Code (no Claude Code).
- **Seguimiento FedEx:** FedEx no manda correos de rastreo, así que la fuente es la **FedEx Track API** (los mismos datos que fedex.com), no scraping de la página (protección anti-bot y términos de uso). `stones` guarda `last_scan_desc`, `last_scan_location`, `last_scan_at` y `estimated_delivery` para mostrar dónde va cada guía.

## Fase -1: auditoría ✅

- Hecho: `AUDIT.md`. Hallazgo crítico: `.env` en el historial de un repo público, con secretos vigentes.
- Pendiente: Gil rota los secretos (`BLOCKERS.md` §1).
