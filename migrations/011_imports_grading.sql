-- 011_imports_grading.sql: valac-imports
-- Grados de talla tal como los manda Nivoda ("EX VG None": pulido, simetría, fluorescencia;
-- en redondos "EX EX EX None": corte, pulido, simetría, fluorescencia). Van en la carta Art. 54.
-- Solo toca el schema `imports`. Idempotente.

alter table imports.stones add column if not exists grading text;
