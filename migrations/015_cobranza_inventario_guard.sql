-- Migration 015: solo service_role mueve inventario del catalogo desde Cobranza.
--
-- YA APLICADA A MANO el 17 dic 2026 en el SQL Editor. Este archivo la deja en el repo;
-- es idempotente (create or replace + grants), asi que correrla otra vez no cambia nada.
--
-- POR QUE
--   La anon key es publica (va en templates/base.html y en el bundle de Cobranza). Con
--   014 sola, cualquiera con esa llave podia crear partidas con producto_id o llamar
--   cob_vincular_item y bajar el stock de la tienda. Ahora cob_inv_aplicar, por donde
--   pasa TODO movimiento de inventario (triggers y RPC), rechaza cualquier rol JWT que no
--   sea service_role. Flask llama con la llave de servicio detras del login de admin:
--   POST /api/cobranza/vincular y POST /api/cobranza/ventas.
--   Sin JWT (SQL Editor, postgres) sigue permitido para soporte y verificacion.
--
-- Correr en el SQL Editor de Supabase.

begin;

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
  v_rol     text;
begin
  -- Solo el servidor (service_role) o el SQL Editor (sin JWT) pueden mover inventario.
  v_rol := coalesce(
    nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role',
    nullif(current_setting('request.jwt.claim.role', true), '')
  );
  if v_rol is not null and v_rol <> 'service_role' then
    raise exception 'Las piezas del catalogo solo se pueden mover desde el admin de VALAC'
      using errcode = '42501';
  end if;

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

revoke all on function public.cob_inv_aplicar(bigint, bigint, bigint, integer, text) from public, anon, authenticated;
revoke all on function public.cob_vincular_item(bigint, bigint, boolean) from public, anon, authenticated;
grant execute on function public.cob_vincular_item(bigint, bigint, boolean) to service_role;

commit;

-- ---------------------------------------------------------------------------
-- VERIFICACION (no guarda nada)
-- ---------------------------------------------------------------------------
--   select
--     has_function_privilege('anon', 'public.cob_vincular_item(bigint,bigint,boolean)', 'EXECUTE')         as anon_puede,
--     has_function_privilege('service_role', 'public.cob_vincular_item(bigint,bigint,boolean)', 'EXECUTE') as servidor_puede;
--   -- Esperado: anon_puede = false, servidor_puede = true
--
--   begin;
--   select set_config('request.jwt.claims', '{"role":"anon"}', true);
--   select public.cob_inv_aplicar(-1, 144, -1, 1, 'venta');
--   rollback;
--   -- Esperado: ERROR 42501 "Las piezas del catalogo solo se pueden mover desde el admin de VALAC"

-- ---------------------------------------------------------------------------
-- ROLLBACK (regresa al comportamiento de 014; NO recomendado: reabre el inventario a la anon key)
-- ---------------------------------------------------------------------------
--   Volver a correr la seccion 2 de 014_cobranza_inventario.sql (cob_inv_aplicar sin el guard).
