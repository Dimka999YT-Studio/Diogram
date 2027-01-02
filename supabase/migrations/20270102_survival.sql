-- Survival Kit DioGPro: игроки и могилы (мир считается из seed в survival.py, в базе только то, что меняют игроки)
create table if not exists public.surv_players (
  server smallint not null,
  user_id bigint not null,
  name text,
  x real not null default 0,
  y real not null default 0,
  hp real not null default 100,
  hunger real not null default 100,
  thirst real not null default 100,
  inv jsonb not null default '{}'::jsonb,
  alive boolean not null default true,
  died_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (server, user_id)
);
create table if not exists public.surv_graves (
  id bigserial primary key,
  server smallint not null,
  x real not null,
  y real not null,
  name text,
  died_at timestamptz not null default now(),
  items jsonb not null default '{}'::jsonb
);
create index if not exists surv_graves_server_idx on public.surv_graves (server);
create index if not exists surv_players_user_idx on public.surv_players (user_id);
alter table public.surv_players enable row level security;
alter table public.surv_graves enable row level security;
revoke all on public.surv_players, public.surv_graves from anon, authenticated;
revoke all on sequence public.surv_graves_id_seq from anon, authenticated;
