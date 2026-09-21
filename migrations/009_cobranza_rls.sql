-- Migration 009: RLS para el modulo de Cobranza (tablas cob_* y vistas v_cob_*)
--
-- CONTEXTO
-- El SPA de VALAC Cobranza consulta Supabase directo desde el navegador con la
-- anon key, que es publica (viaja en el bundle y en templates/base.html).
-- Hoy las 8 tablas y las 10 vistas son legibles y escribibles por `anon`, o sea
-- por cualquiera en internet. Esto cierra ese hueco.
--
-- ANTES DE CORRER ESTO, LEE EL AVISO:
-- Al aplicarlo, el SPA DEJA DE FUNCIONAR hasta que inicie sesion con Supabase
-- Auth, porque pasa de rol `anon` a rol `authenticated`. Ver el paso 5 abajo.
--
-- Correr en el SQL Editor de Supabase.

begin;

-- ---------------------------------------------------------------------------
-- 1. Activar RLS en las tablas base
-- ---------------------------------------------------------------------------
-- Sin politicas para `anon`, RLS le niega todo por defecto.

alter table public.cob_clientes    enable row level security;
alter table public.cob_ventas      enable row level security;
alter table public.cob_venta_items enable row level security;
alter table public.cob_cuotas      enable row level security;
alter table public.cob_movimientos enable row level security;
alter table public.cob_mensajes    enable row level security;
alter table public.cob_config      enable row level security;
alter table public.cob_reglas      enable row level security;

-- `force` hace que RLS aplique tambien al dueno de la tabla, para que las
-- vistas no puedan usarse como puerta trasera.
alter table public.cob_clientes    force row level security;
alter table public.cob_ventas      force row level security;
alter table public.cob_venta_items force row level security;
alter table public.cob_cuotas      force row level security;
alter table public.cob_movimientos force row level security;
alter table public.cob_mensajes    force row level security;
alter table public.cob_config      force row level security;
alter table public.cob_reglas      force row level security;

-- ---------------------------------------------------------------------------
-- 2. Politicas: solo usuarios autenticados
-- ---------------------------------------------------------------------------
-- Cobranza es una herramienta interna de un solo operador, asi que no hace
-- falta segmentar por usuario: basta con exigir sesion.

do $$
declare
  t text;
begin
  foreach t in array array[
    'cob_clientes','cob_ventas','cob_venta_items','cob_cuotas',
    'cob_movimientos','cob_mensajes','cob_config','cob_reglas'
  ] loop
    execute format('drop policy if exists %I on public.%I', t || '_authenticated', t);
    execute format(
      'create policy %I on public.%I for all to authenticated using (true) with check (true)',
      t || '_authenticated', t
    );
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 3. Quitarle los privilegios a `anon`
-- ---------------------------------------------------------------------------
-- RLS solo entra en juego si el rol tiene el privilegio; revocar es la barrera
-- dura. OJO: se revoca SOLO sobre objetos cob_*, nunca sobre todo el esquema,
-- porque la tienda si necesita que `anon` lea `products` y `product_images`.

do $$
declare
  r record;
begin
  for r in
    select c.relname, c.relkind
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public'
      and c.relkind in ('r','v','m')
      and (c.relname like 'cob!_%' escape '!' or c.relname like 'v!_cob!_%' escape '!')
  loop
    execute format('revoke all on public.%I from anon', r.relname);
    execute format('grant select, insert, update, delete on public.%I to authenticated', r.relname);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 4. Vistas: obligarlas a respetar el RLS de quien consulta
-- ---------------------------------------------------------------------------
-- Por defecto una vista corre con los permisos de SU DUENO, no del que la
-- consulta, asi que se salta el RLS de las tablas base. `security_invoker`
-- (Postgres 15+) invierte eso. Sin este paso, los pasos 1-3 no sirven de nada
-- porque el SPA lee casi todo a traves de v_cob_*.

do $$
declare
  r record;
begin
  for r in
    select c.relname
    from pg_class c
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public'
      and c.relkind = 'v'
      and c.relname like 'v!_cob!_%' escape '!'
  loop
    execute format('alter view public.%I set (security_invoker = on)', r.relname);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 5. Funciones RPC: quitarle EXECUTE a `anon`
-- ---------------------------------------------------------------------------
-- cob_crear_venta, cob_registrar_abono, cob_generar_cuotas y
-- cob_cancelar_movimiento escriben datos. Si son SECURITY DEFINER se saltan el
-- RLS por completo, asi que hay que bloquearlas por privilegio.
-- Se recorren por nombre para no depender de las firmas exactas.

do $$
declare
  r record;
begin
  for r in
    select p.oid::regprocedure as sig
    from pg_proc p
    join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public'
      and p.proname like 'cob!_%' escape '!'
  loop
    execute format('revoke all on function %s from anon, public', r.sig);
    execute format('grant execute on function %s to authenticated', r.sig);
  end loop;
end $$;

commit;

-- ---------------------------------------------------------------------------
-- VERIFICACION
-- ---------------------------------------------------------------------------
-- 1) Que ninguna cob_*/v_cob_* le quede accesible a `anon`:
--
--   select table_name, privilege_type
--   from information_schema.role_table_grants
--   where grantee = 'anon'
--     and (table_name like 'cob\_%' or table_name like 'v\_cob\_%');
--   -- Debe devolver 0 filas.
--
-- 2) Que las vistas queden en security_invoker:
--
--   select c.relname, c.reloptions
--   from pg_class c join pg_namespace n on n.oid = c.relnamespace
--   where n.nspname = 'public' and c.relkind = 'v'
--     and c.relname like 'v\_cob\_%';
--   -- reloptions debe incluir security_invoker=on.
--
-- 3) Desde fuera: intentar leer con la anon key debe fallar.

-- ---------------------------------------------------------------------------
-- ROLLBACK (si algo sale mal)
-- ---------------------------------------------------------------------------
--   alter table public.cob_clientes disable row level security;  -- etc.
--   grant select, insert, update, delete on public.cob_clientes to anon;
--   alter view public.v_cob_clientes_saldo set (security_invoker = off);
