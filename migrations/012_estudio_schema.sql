-- 012_estudio_schema.sql: Estudio de contenido (paquete diario de Instagram por WhatsApp).
-- Solo crea objetos nuevos en el schema `estudio`. No modifica nada existente. Idempotente.
-- Después de correrlo: Project Settings → Data API → Exposed schemas → agregar `estudio`.

create schema if not exists estudio;

create table if not exists estudio.packages (
  id              bigint generated always as identity primary key,
  date            date unique not null,
  status          text not null default 'ready' check (status in ('ready','delivered','error')),
  data            jsonb not null default '{}'::jsonb,
  pillar          text,
  caption_format  text,
  scene           text,
  keyword         text,
  score           integer,
  warnings        jsonb not null default '[]'::jsonb,
  delivered_at    timestamptz,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);

create table if not exists estudio.assets (
  id                bigint generated always as identity primary key,
  kind              text not null check (kind in ('image','video')),
  mime              text not null,
  url               text not null,
  path              text not null,
  user_description  text not null default '',
  ai_description    text not null default '',
  source            text not null default 'panel',
  used_on           date,
  created_at        timestamptz not null default now()
);
create index if not exists assets_unused_idx on estudio.assets (created_at desc) where used_on is null;

create table if not exists estudio.results (
  date          date primary key,
  views         integer,
  dms           integer,
  appointments  integer,
  note          text not null default '',
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

create table if not exists estudio.settings (
  key         text primary key,
  value       text not null,
  updated_at  timestamptz not null default now()
);

create table if not exists estudio.jobs (
  id           uuid primary key,
  kind         text not null,
  args         jsonb not null default '{}'::jsonb,
  status       text not null default 'queued' check (status in ('queued','running','done','error')),
  message      text not null default '',
  created_at   timestamptz not null default now(),
  started_at   timestamptz,
  finished_at  timestamptz
);
create index if not exists jobs_active_idx on estudio.jobs (kind) where status in ('queued','running');

-- Meta reintenta los webhooks: un id de mensaje se procesa una sola vez.
create table if not exists estudio.processed_messages (
  id           text primary key,
  received_at  timestamptz not null default now()
);

-- Descripción por visión de cada foto del catálogo (los nombres de archivo no son descriptivos).
create table if not exists estudio.product_notes (
  product_id   bigint not null,
  image_url    text not null,
  description  text not null,
  created_at   timestamptz not null default now(),
  primary key (product_id, image_url)
);

-- Bandeja de WhatsApp en modo simulado (WHATSAPP_MODE=simulado): lo que el admin muestra como chat.
create table if not exists estudio.outbox (
  id          bigint generated always as identity primary key,
  direction   text not null check (direction in ('out','in')),
  payload     jsonb not null,
  created_at  timestamptz not null default now()
);

alter table estudio.packages            enable row level security;
alter table estudio.assets              enable row level security;
alter table estudio.results             enable row level security;
alter table estudio.settings            enable row level security;
alter table estudio.jobs                enable row level security;
alter table estudio.processed_messages  enable row level security;
alter table estudio.product_notes       enable row level security;
alter table estudio.outbox              enable row level security;

grant usage on schema estudio to service_role;
grant all on all tables in schema estudio to service_role;
grant all on all sequences in schema estudio to service_role;
alter default privileges in schema estudio grant all on tables to service_role;
alter default privileges in schema estudio grant all on sequences to service_role;
