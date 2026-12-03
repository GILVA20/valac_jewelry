-- 010_imports_schema.sql: valac-imports (seguimiento de diamantes importados)
-- Solo crea objetos nuevos en el schema `imports` y el bucket privado `imports-docs`.
-- No modifica nada existente. Idempotente: se puede correr dos veces.
-- Después de correrlo: Project Settings → Data API → Exposed schemas → agregar `imports`.

create schema if not exists imports;

-- 1. Una fila por diamante (= una fila del dashboard)
create table if not exists imports.stones (
  id                  uuid primary key default gen_random_uuid(),
  nivoda_order        text unique not null,
  nivoda_invoice      text,
  proforma            text,
  commercial_invoice  text,                 -- NL-MX…
  invoice_date        date,                 -- fecha de la factura comercial (carta Art. 54)
  commercial_value_usd numeric(12,2),       -- valor de la factura comercial (carta Art. 54)
  shape               text,
  carat               numeric(5,2),
  color               text,
  clarity             text,
  lab                 text check (lab in ('GIA','IGI','HRD')),
  cert_number         text,
  origin              text check (origin in ('natural','lab_grown')),
  country_origin      text,
  hs_code             text,
  price_usd           numeric(12,2),
  shipping_usd        numeric(12,2),
  invoice_total       numeric(12,2),
  paid_total          numeric(12,2) not null default 0,
  invoice_due_date    date,
  tracking_number     text,
  customs_port        text,
  status              text not null default 'ORDERED',
  status_changed_at   timestamptz not null default now(),
  action_required     boolean not null default false,
  action_reason       text,
  art54_requested     boolean not null default false,
  fedex_thread_id     text,
  fedex_polled_at     timestamptz,
  last_scan_desc      text,
  last_scan_location  text,
  last_scan_at        timestamptz,
  estimated_delivery  timestamptz,
  warnings            jsonb not null default '[]'::jsonb,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now()
);
create index if not exists stones_tracking_idx on imports.stones (tracking_number);
create index if not exists stones_invoice_idx  on imports.stones (nivoda_invoice);
create index if not exists stones_cert_idx     on imports.stones (cert_number);
create index if not exists stones_status_idx   on imports.stones (status);

-- 2. Historial de estados y scans (auditoría + línea de tiempo)
create table if not exists imports.stone_events (
  id          bigserial primary key,
  stone_id    uuid references imports.stones(id) on delete cascade,
  event_type  text not null,
  from_status text,
  to_status   text,
  source      text not null check (source in ('gmail','fedex_api','manual','system')),
  ref_id      text,
  payload     jsonb,
  occurred_at timestamptz,
  created_at  timestamptz not null default now()
);
-- Idempotencia: el mismo scan/correo no se registra dos veces por piedra.
create unique index if not exists stone_events_dedupe_idx
  on imports.stone_events (stone_id, source, ref_id) where ref_id is not null;

-- 3. Documentos en Storage (bucket imports-docs)
create table if not exists imports.documents (
  id               uuid primary key default gen_random_uuid(),
  stone_id         uuid references imports.stones(id) on delete cascade,
  kind             text not null check (kind in ('nivoda_invoice','commercial_invoice','proforma',
                     'certificate','payment_receipt','order_confirmation','art54_letter',
                     'ine','csf','zip_package')),
  filename         text not null,
  storage_path     text not null,
  sha256           text not null,
  source           text check (source in ('gmail','upload','generated','lab_site')),
  gmail_message_id text,
  created_at       timestamptz not null default now(),
  unique (stone_id, kind, sha256)
);

-- 4. Pagos y su aplicación a pedidos (pago partido)
create table if not exists imports.payments (
  id          uuid primary key default gen_random_uuid(),
  bank        text not null default 'BBVA',
  amount_usd  numeric(12,2) not null check (amount_usd > 0),
  paid_at     timestamptz,
  beneficiary text,
  reference   text,
  receipt_doc uuid references imports.documents(id),
  created_at  timestamptz not null default now()
);

create table if not exists imports.payment_allocations (
  payment_id uuid references imports.payments(id) on delete cascade,
  stone_id   uuid references imports.stones(id) on delete cascade,
  amount_usd numeric(12,2) not null check (amount_usd > 0),
  note       text,
  primary key (payment_id, stone_id)
);

-- 5. Correos ya procesados (idempotencia)
create table if not exists imports.processed_messages (
  gmail_message_id text primary key,
  parser       text,
  stone_id     uuid references imports.stones(id) on delete set null,
  result       text not null check (result in ('ok','ignored','error')),
  error        text,
  processed_at timestamptz not null default now()
);

-- 6. Alertas enviadas (dedupe piedra + motivo en 12 h)
create table if not exists imports.alerts (
  id         bigserial primary key,
  stone_id   uuid references imports.stones(id) on delete cascade,
  reason     text not null,
  message    text not null,
  channels   text[] not null default '{}',
  dry_run    boolean not null default true,
  created_at timestamptz not null default now()
);
create index if not exists alerts_dedupe_idx on imports.alerts (stone_id, reason, created_at desc);

-- 7. Estado de sincronización (historyId de Gmail, etc.)
create table if not exists imports.sync_state (
  key        text primary key,
  value      text not null,
  updated_at timestamptz not null default now()
);

-- RLS activado sin políticas: solo service_role (que ignora RLS) puede leer/escribir.
alter table imports.stones              enable row level security;
alter table imports.stone_events        enable row level security;
alter table imports.documents           enable row level security;
alter table imports.payments            enable row level security;
alter table imports.payment_allocations enable row level security;
alter table imports.processed_messages  enable row level security;
alter table imports.alerts              enable row level security;
alter table imports.sync_state          enable row level security;

grant usage on schema imports to service_role;
grant all on all tables in schema imports to service_role;
grant all on all sequences in schema imports to service_role;
alter default privileges in schema imports grant all on tables to service_role;
alter default privileges in schema imports grant all on sequences to service_role;

-- Bucket privado para INE, CSF, firma, facturas y paquetes.
insert into storage.buckets (id, name, public)
values ('imports-docs', 'imports-docs', false)
on conflict (id) do nothing;
