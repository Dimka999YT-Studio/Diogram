-- Space Station: чат на собрании. 10 бесплатных сообщений в сутки (по МСК), дальше 0,01 Di (баланс numeric, как у радужных кругов).
-- Журнал сообщений хранится 30 дней (чистит сервер), читает только owner.
create table if not exists public.space_chat_daily (
  user_id bigint not null,
  day date not null,
  used int not null default 0,
  primary key (user_id, day)
);
create table if not exists public.space_chat_log (
  id bigserial primary key,
  created_at timestamptz not null default now(),
  room text not null,
  user_id bigint not null,
  name text not null,
  role text not null,              -- crew | traitor
  paid boolean not null default false,
  text text not null
);
create index if not exists space_chat_log_created on public.space_chat_log (created_at desc);
alter table public.space_chat_daily enable row level security;
alter table public.space_chat_log enable row level security;
revoke all on public.space_chat_daily, public.space_chat_log from anon, authenticated;
grant all on public.space_chat_daily, public.space_chat_log to service_role;
grant usage, select on sequence public.space_chat_log_id_seq to service_role;

-- Списание за сообщение под блокировкой строки дня: первые p_free бесплатно, дальше p_price с баланса.
create or replace function public.space_chat_charge(p_user bigint, p_day date, p_free int, p_price numeric)
returns table(ok boolean, paid boolean, used int, balance numeric)
language plpgsql set search_path = public as $$
declare u int; bal numeric;
begin
  insert into space_chat_daily(user_id, day, used) values (p_user, p_day, 0) on conflict do nothing;
  select d.used into u from space_chat_daily d where d.user_id = p_user and d.day = p_day for update;
  if u < p_free then
    update space_chat_daily d set used = d.used + 1 where d.user_id = p_user and d.day = p_day;
    return query select true, false, u + 1, (select x.balance from users x where x.id = p_user);
    return;
  end if;
  update users set balance = users.balance - p_price where id = p_user and users.balance >= p_price returning users.balance into bal;
  if not found then
    return query select false, true, u, (select x.balance from users x where x.id = p_user);
    return;
  end if;
  update space_chat_daily d set used = d.used + 1 where d.user_id = p_user and d.day = p_day;
  return query select true, true, u + 1, bal;
end $$;

-- Возврат, если сообщение не дошло (чат отказал после списания).
create or replace function public.space_chat_refund(p_user bigint, p_day date, p_paid boolean, p_price numeric)
returns void language plpgsql set search_path = public as $$
begin
  update space_chat_daily d set used = greatest(d.used - 1, 0) where d.user_id = p_user and d.day = p_day;
  if p_paid then update users set balance = users.balance + p_price where id = p_user; end if;
end $$;
revoke all on function public.space_chat_charge(bigint, date, int, numeric), public.space_chat_refund(bigint, date, boolean, numeric) from public, anon, authenticated;
grant execute on function public.space_chat_charge(bigint, date, int, numeric), public.space_chat_refund(bigint, date, boolean, numeric) to service_role;
