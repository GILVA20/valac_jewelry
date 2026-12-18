-- Migration 014: Cobranza <-> catalogo. Dar de baja (y regresar) piezas de `products`
-- cuando se venden desde VALAC Cobranza.
--
-- QUE HACE
--   * Al insertar una partida en cob_venta_items con producto_id, baja stock_total y,
--     si llega a 0, marca la pieza como 'vendido' (desaparece de la tienda: la tienda
--     solo muestra stock_total > 0). Si ya no hay stock, lanza P0001 y la venta
--     COMPLETA se revierte (cob_crear_venta corre en una sola transaccion via RPC).
--   * Al cancelar una venta (cob_ventas.estado -> 'cancelada') regresa el stock.
--   * Al borrar una partida ligada, regresa el stock.
--   * RPC cob_vincular_item: liga (o desliga) una partida de una venta pasada a una pieza.
--   * Auditoria en cob_inventario_movs.
--
-- IDEMPOTENCIA
--   Cada baja/regreso consulta el neto (sum(delta)) de la pareja (partida, producto):
--   neto < 0 = ya se dio de baja; neto = 0 = no hay nada que regresar. Asi, correr dos
--   veces el mismo trigger o RPC no descuenta dos veces. (Se usa el neto en vez de un
--   indice unico porque una partida puede ligarse, desligarse y volver a ligarse.)
--
-- ANTES DE CORRER: confirma que cob_crear_venta inserta las partidas en
-- cob_venta_items dentro de la misma funcion (misma transaccion):
--
--   select pg_get_functiondef('public.cob_crear_venta'::regproc);
--
-- Correr en el SQL Editor de Supabase. Solo crea objetos nuevos; no toca datos.
--
-- IMPORTANTE: 015_cobranza_inventario_guard.sql la complementa (solo service_role puede
-- mover inventario). Si vuelves a correr esta, corre 015 después.

begin;

-- ---------------------------------------------------------------------------
-- 1. Auditoria
-- ---------------------------------------------------------------------------
-- Sin FKs a proposito: es una bitacora. Que el admin pueda borrar un producto o
-- una venta sin que este historial lo bloquee.

create table if not exists public.cob_inventario_movs (
  id            bigserial primary key,
  producto_id   bigint      not null,
  venta_id      bigint      not null,
  venta_item_id bigint,
  delta         integer     not null,
  motivo        text        not null check (motivo in ('venta', 'cancelacion', 'vinculo', 'desvinculo')),
  stock_antes   integer,
  stock_despues integer,
  created_at    timestamptz not null default now()
);

create index if not exists idx_cob_inv_movs_item     on public.cob_inventario_movs (venta_item_id, producto_id);
create index if not exists idx_cob_inv_movs_venta    on public.cob_inventario_movs (venta_id);
create index if not exists idx_cob_inv_movs_producto on public.cob_inventario_movs (producto_id);

-- Mismo esquema que 009: solo `authenticated`. Sin `force`: las funciones
-- security definer de abajo (duenas de la tabla) escriben sin pasar por RLS.
alter table public.cob_inventario_movs enable row level security;
drop policy if exists cob_inventario_movs_authenticated on public.cob_inventario_movs;
create policy cob_inventario_movs_authenticated on public.cob_inventario_movs
  for all to authenticated using (true) with check (true);
revoke all on public.cob_inventario_movs from anon;
revoke all on sequence public.cob_inventario_movs_id_seq from anon;
grant select, insert, update, delete on public.cob_inventario_movs to authenticated;
grant usage on sequence public.cob_inventario_movs_id_seq to authenticated;

-- ---------------------------------------------------------------------------
-- 2. Nucleo: aplicar una baja o un regreso (idempotente)
-- ---------------------------------------------------------------------------

create or replace function public.cob_inv_aplicar(
  p_item_id     bigint,
  p_producto_id bigint,
  p_venta_id    bigint,
  p_cantidad    integer,
  p_motivo      text
) returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_neto    integer;
  v_antes   integer;
  v_despues integer;
  v_nombre  text;
begin
  if p_motivo not in ('venta', 'cancelacion', 'vinculo', 'desvinculo') then
    raise exception 'Motivo de inventario invalido: %', p_motivo;
  end if;

  -- Bloquea la pieza: dos ventas simultaneas de la misma pieza se serializan aqui.
  select coalesce(stock_total, 0), nombre into v_antes, v_nombre
    from products where id = p_producto_id
    for update;
  if not found then
    raise exception 'La pieza #% no existe en el catalogo', p_producto_id using errcode = 'P0001';
  end if;

  select coalesce(sum(delta), 0) into v_neto
    from cob_inventario_movs
   where venta_item_id is not distinct from p_item_id
     and producto_id = p_producto_id;

  if p_motivo in ('venta', 'vinculo') then
    if v_neto < 0 then
      return;  -- ya se dio de baja
    end if;
    if v_antes < p_cantidad then
      raise exception 'La pieza #% (%) ya no tiene stock', p_producto_id, v_nombre using errcode = 'P0001';
    end if;
    v_despues := v_antes - p_cantidad;
    update products
       set stock_total = v_despues,
           estado_inventario = case when v_despues <= 0 then 'vendido' else estado_inventario end
     where id = p_producto_id;
    insert into cob_inventario_movs (producto_id, venta_id, venta_item_id, delta, motivo, stock_antes, stock_despues)
    values (p_producto_id, p_venta_id, p_item_id, -p_cantidad, p_motivo, v_antes, v_despues);
  else
    if v_neto >= 0 then
      return;  -- nada que regresar
    end if;
    v_despues := v_antes - v_neto;  -- v_neto es negativo
    update products
       set stock_total = v_despues,
           estado_inventario = case when estado_inventario = 'vendido' and v_despues > 0 then 'disponible' else estado_inventario end
     where id = p_producto_id;
    insert into cob_inventario_movs (producto_id, venta_id, venta_item_id, delta, motivo, stock_antes, stock_despues)
    values (p_producto_id, p_venta_id, p_item_id, -v_neto, p_motivo, v_antes, v_despues);
  end if;
end;
$$;

-- ---------------------------------------------------------------------------
-- 3. Triggers
-- ---------------------------------------------------------------------------

create or replace function public.cob_inv_trg_item_insert() returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  perform cob_inv_aplicar(new.id, new.producto_id, new.venta_id, greatest(ceil(new.cantidad)::integer, 1), 'venta');
  return null;
end;
$$;

create or replace trigger cob_inv_item_insert
  after insert on public.cob_venta_items
  for each row
  when (new.producto_id is not null)
  execute function public.cob_inv_trg_item_insert();

create or replace function public.cob_inv_trg_item_delete() returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  perform cob_inv_aplicar(old.id, old.producto_id, old.venta_id, 0, 'desvinculo');
  return old;
end;
$$;

create or replace trigger cob_inv_item_delete
  before delete on public.cob_venta_items
  for each row
  when (old.producto_id is not null)
  execute function public.cob_inv_trg_item_delete();

create or replace function public.cob_inv_trg_venta_cancelada() returns trigger
language plpgsql
security definer
set search_path = public
as $$
declare
  r record;
begin
  for r in
    select venta_item_id, producto_id
      from cob_inventario_movs
     where venta_id = new.id
     group by venta_item_id, producto_id
    having sum(delta) < 0
  loop
    perform cob_inv_aplicar(r.venta_item_id, r.producto_id, new.id, 0, 'cancelacion');
  end loop;
  return null;
end;
$$;

create or replace trigger cob_inv_venta_cancelada
  after update of estado on public.cob_ventas
  for each row
  when (new.estado = 'cancelada' and old.estado is distinct from 'cancelada')
  execute function public.cob_inv_trg_venta_cancelada();

-- ---------------------------------------------------------------------------
-- 4. RPC: ligar / desligar una partida de una venta pasada
-- ---------------------------------------------------------------------------
-- p_producto_id null = desligar. p_dar_baja false = solo ligar (la pieza ya se
-- habia marcado vendida a mano). Si se cambia de pieza, la anterior regresa.

create or replace function public.cob_vincular_item(
  p_item_id     bigint,
  p_producto_id bigint,
  p_dar_baja    boolean default true
) returns void
language plpgsql
security definer
set search_path = public
as $$
declare
  v_item   cob_venta_items%rowtype;
  v_estado text;
begin
  select * into v_item from cob_venta_items where id = p_item_id for update;
  if not found then
    raise exception 'La partida % no existe', p_item_id using errcode = 'P0001';
  end if;
  if p_producto_id is not null and not exists (select 1 from products where id = p_producto_id) then
    raise exception 'La pieza #% no existe en el catalogo', p_producto_id using errcode = 'P0001';
  end if;

  select estado into v_estado from cob_ventas where id = v_item.venta_id;

  if v_item.producto_id is not null and v_item.producto_id is distinct from p_producto_id then
    perform cob_inv_aplicar(v_item.id, v_item.producto_id, v_item.venta_id, 0, 'desvinculo');
  end if;

  update cob_venta_items set producto_id = p_producto_id where id = p_item_id;

  if p_producto_id is not null and p_dar_baja and v_estado is distinct from 'cancelada' then
    perform cob_inv_aplicar(v_item.id, p_producto_id, v_item.venta_id, greatest(ceil(v_item.cantidad)::integer, 1), 'vinculo');
  end if;
end;
$$;

-- ---------------------------------------------------------------------------
-- 5. Privilegios
-- ---------------------------------------------------------------------------
-- Las funciones de trigger y el nucleo no se llaman desde fuera.
revoke all on function public.cob_inv_aplicar(bigint, bigint, bigint, integer, text) from public, anon, authenticated;
revoke all on function public.cob_inv_trg_item_insert()     from public, anon, authenticated;
revoke all on function public.cob_inv_trg_item_delete()     from public, anon, authenticated;
revoke all on function public.cob_inv_trg_venta_cancelada() from public, anon, authenticated;

-- Solo el servidor (Flask con la llave de servicio) llama esta RPC: /api/cobranza/vincular.
revoke all on function public.cob_vincular_item(bigint, bigint, boolean) from public, anon, authenticated;
grant execute on function public.cob_vincular_item(bigint, bigint, boolean) to service_role;

commit;

-- ---------------------------------------------------------------------------
-- VERIFICACION (todo dentro de una transaccion que se revierte)
-- ---------------------------------------------------------------------------
-- Usa una pieza con stock 1 (ej. #144) y un cliente de prueba.
--
--   begin;
--     select id, stock_total, estado_inventario from products where id = 144;          -- 1 / disponible
--     select public.cob_crear_venta(jsonb_build_object(
--       'cliente_id', (select id from cob_clientes order by id limit 1),
--       'descuento_tipo', null, 'descuento_valor', null, 'coupon_id', null,
--       'plan_pago', 'contado', 'financiamiento', 'propio', 'plazo_meses', null,
--       'notas', 'prueba 014', 'created_by', 'owner',
--       'items', jsonb_build_array(jsonb_build_object(
--         'producto_id', 144, 'descripcion', 'Prueba', 'cantidad', 1, 'precio_unitario', 100, 'orden', 1))));
--     select id, stock_total, estado_inventario from products where id = 144;          -- 0 / vendido
--     select * from cob_inventario_movs order by id desc limit 3;                       -- delta -1, 'venta'
--     -- segunda venta de la misma pieza: debe fallar con "La pieza #144 (...) ya no tiene stock"
--     update cob_ventas set estado = 'cancelada' where notas = 'prueba 014';
--     select id, stock_total, estado_inventario from products where id = 144;          -- 1 / disponible
--   rollback;

-- ---------------------------------------------------------------------------
-- ROLLBACK (deshace 014; no toca datos de products ni de cob_*)
-- ---------------------------------------------------------------------------
--   drop trigger if exists cob_inv_item_insert     on public.cob_venta_items;
--   drop trigger if exists cob_inv_item_delete     on public.cob_venta_items;
--   drop trigger if exists cob_inv_venta_cancelada on public.cob_ventas;
--   drop function if exists public.cob_vincular_item(bigint, bigint, boolean);
--   drop function if exists public.cob_inv_trg_venta_cancelada();
--   drop function if exists public.cob_inv_trg_item_delete();
--   drop function if exists public.cob_inv_trg_item_insert();
--   drop function if exists public.cob_inv_aplicar(bigint, bigint, bigint, integer, text);
--   drop table if exists public.cob_inventario_movs;   -- borra la bitacora
