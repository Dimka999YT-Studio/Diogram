-- Survival Kit DioGPro 0.2: постройки игроков (верстак, костёр)
create table if not exists public.surv_structs (
  id bigserial primary key,
  server smallint not null,
  kind text not null,
  x real not null,
  y real not null,
  owner_id bigint not null,
  owner_name text,
  created_at timestamptz not null default now()
);
create index if not exists surv_structs_server_idx on public.surv_structs (server);
alter table public.surv_structs enable row level security;
revoke all on public.surv_structs from anon, authenticated;
revoke all on sequence public.surv_structs_id_seq from anon, authenticated;
