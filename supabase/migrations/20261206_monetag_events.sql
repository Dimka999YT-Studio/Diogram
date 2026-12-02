-- Подтверждения показов рекламы Monetag (postback) для Miner Deal.
create table if not exists public.monetag_events (
  ymid text primary key,
  tg_id bigint not null,
  valued boolean not null default false,
  price numeric not null default 0,
  created_at timestamptz not null default now(),
  used_at timestamptz
);
create index if not exists monetag_events_free on public.monetag_events(tg_id, created_at) where used_at is null;
alter table public.monetag_events enable row level security;
revoke all on public.monetag_events from anon, authenticated;

-- Забрать need неиспользованных показов игрока после p_since: вернёт true, если хватило (и пометит их), иначе false и ничего не меняет.
create or replace function public.monetag_consume(p_tg bigint, p_since timestamptz, p_need int) returns boolean
language plpgsql set search_path = public as $$
declare ids text[];
begin
  select array_agg(ymid) into ids from (
    select ymid from monetag_events where tg_id = p_tg and used_at is null and created_at >= p_since
    order by created_at limit p_need for update) t;
  if ids is null or array_length(ids, 1) < p_need then return false; end if;
  update monetag_events set used_at = now() where ymid = any(ids);
  return true;
end $$;
revoke all on function public.monetag_consume(bigint, timestamptz, int) from public, anon, authenticated;
grant execute on function public.monetag_consume(bigint, timestamptz, int) to service_role;
