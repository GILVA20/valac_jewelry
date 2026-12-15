-- 013_estudio_progreso.sql: progreso en vivo de "Ejecutar ahora" (pasos con estado y tiempos).
-- Solo agrega una columna nueva a estudio.jobs. Idempotente.
-- Sin esta migración el Estudio sigue funcionando: muestra solo el paso actual, sin la lista completa.

alter table estudio.jobs add column if not exists progress jsonb not null default '[]'::jsonb;

-- Que la Data API (PostgREST) vea la columna nueva de inmediato.
notify pgrst, 'reload schema';
