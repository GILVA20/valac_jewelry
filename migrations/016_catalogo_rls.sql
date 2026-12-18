-- Migration 016: el catalogo de la tienda deja de aceptar escrituras con la anon key.
--
-- APLICAR SOLO DESPUES de desplegar el cambio en que el admin de Flask escribe en
-- products / product_images con la llave de servicio (services/supabase_admin.py) y de
-- confirmar que Heroku tiene SUPABASE_SERVICE_KEY o SUPABASE_SERVICE_ROLE_KEY.
-- Si se aplica antes, el admin deja de poder editar, crear o borrar productos.
--
-- ESTADO ANTES (verificado el 17 dic 2026):
--   has_table_privilege('anon', 'public.products', 'UPDATE') = true y products sin RLS.
--   Cualquiera con la anon key (publica, va en templates/base.html) podia cambiar precios,
--   stock o borrar productos.
--
-- QUE HACE
--   * RLS en products y product_images con lectura publica: la tienda (home, coleccion,
--     ficha, carrito) solo LEE estas tablas desde el navegador y desde Flask.
--   * Quita INSERT / UPDATE / DELETE a anon y authenticated. service_role tiene BYPASSRLS
--     y conserva sus privilegios, asi que el admin y Cobranza siguen escribiendo.
--   * Sin `force`: no hace falta y evitaria que el dueno de la tabla la administre.
--
-- Correr en el SQL Editor de Supabase.

begin;

alter table public.products       enable row level security;
alter table public.product_images enable row level security;

drop policy if exists products_lectura_publica on public.products;
create policy products_lectura_publica on public.products
  for select to anon, authenticated using (true);

drop policy if exists product_images_lectura_publica on public.product_images;
create policy product_images_lectura_publica on public.product_images
  for select to anon, authenticated using (true);

revoke insert, update, delete, truncate on public.products, public.product_images from anon, authenticated;
grant select on public.products, public.product_images to anon, authenticated;

commit;

-- ---------------------------------------------------------------------------
-- VERIFICACION (no guarda nada)
-- ---------------------------------------------------------------------------
--   select
--     has_table_privilege('anon', 'public.products', 'UPDATE')       as anon_update,
--     has_table_privilege('anon', 'public.products', 'INSERT')       as anon_insert,
--     has_table_privilege('anon', 'public.products', 'DELETE')       as anon_delete,
--     has_table_privilege('anon', 'public.product_images', 'UPDATE') as anon_update_imgs,
--     (select relrowsecurity from pg_class where oid = 'public.products'::regclass) as rls_products;
--   -- Esperado: false, false, false, false, true
--
--   begin;
--   set local role anon;
--   select count(*) from public.products;                          -- debe devolver las piezas
--   update public.products set precio = precio where id = 144;     -- debe fallar: permission denied
--   rollback;
--
-- Despues: abre www.valacjoyas.com, /collection/ y una ficha; edita el stock de una
-- pieza desde el admin. Todo debe seguir funcionando.

-- ---------------------------------------------------------------------------
-- ROLLBACK (reabre el hueco; usar solo si el admin se rompio)
-- ---------------------------------------------------------------------------
--   begin;
--   grant insert, update, delete on public.products, public.product_images to anon, authenticated;
--   alter table public.products       disable row level security;
--   alter table public.product_images disable row level security;
--   commit;
