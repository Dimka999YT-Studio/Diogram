-- Номера принадлежат Telegram-аккаунту (tg_id) до регистрации: купил номер → «принять код» в боте → зарегистрировался в Diogram по номеру.
alter table public.vnumbers alter column user_id drop not null;
alter table public.vnumbers add column if not exists tg_id bigint;
create index if not exists vnumbers_tg on public.vnumbers (tg_id);
alter table public.vnumber_stock add column if not exists price_stars int;   -- цену в звёздах задаёт owner

create table if not exists public.vnumber_codes (
  number text primary key,
  code_hash text not null,
  attempts int not null default 0,
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);
alter table public.vnumber_codes enable row level security;
revoke all on public.vnumber_codes from anon, authenticated;
grant all on public.vnumber_codes to service_role;

-- Продажа после оплаты: номер уходит Telegram-аккаунту (случайных номеров больше нет).
drop function if exists public.vnumber_sell(bigint, bigint, text, int, text, int);
create or replace function public.vnumber_sell(p_tg bigint, p_number text, p_stars int, p_charge text, p_max int)
returns table(status text, number text) language plpgsql set search_path = public as $$
declare n int; s vnumber_stock%rowtype; old vnumber_sales%rowtype;
begin
  perform pg_advisory_xact_lock(hashtext('vnumber_tg:' || p_tg));
  select * into old from vnumber_sales where charge_id = p_charge;
  if found then return query select 'dup', old.number; return; end if;
  select count(*) into n from vnumbers v where v.tg_id = p_tg and v.source <> 'reserve';
  if n >= p_max then return query select 'limit', null::text; return; end if;
  select * into s from vnumber_stock where vnumber_stock.number = p_number and sold_at is null for update skip locked;
  if not found then return query select 'empty', null::text; return; end if;
  begin
    insert into vnumbers(number, user_id, tg_id, is_main, source, price) values (s.number, null, p_tg, false, 'buy', p_stars);
  exception when unique_violation then
    update vnumber_stock set sold_at = now() where vnumber_stock.number = s.number;
    return query select 'empty', null::text; return;
  end;
  update vnumber_stock set sold_at = now(), sold_to = p_tg where vnumber_stock.number = s.number;
  insert into vnumber_sales(charge_id, tg_id, user_id, number, stars) values (p_charge, p_tg, 0, s.number, p_stars);
  return query select 'ok', s.number;
end $$;
revoke all on function public.vnumber_sell(bigint, text, int, text, int) from public, anon, authenticated;
grant execute on function public.vnumber_sell(bigint, text, int, text, int) to service_role;

-- Проверить и погасить код регистрации: ok | none | expired | locked | bad.
create or replace function public.vnumber_code_use(p_number text, p_hash text, p_max_attempts int)
returns text language plpgsql set search_path = public as $$
declare c vnumber_codes%rowtype;
begin
  select * into c from vnumber_codes where number = p_number for update;
  if not found then return 'none'; end if;
  if c.expires_at < now() then delete from vnumber_codes where number = p_number; return 'expired'; end if;
  if c.code_hash = p_hash then delete from vnumber_codes where number = p_number; return 'ok'; end if;
  if c.attempts + 1 >= p_max_attempts then delete from vnumber_codes where number = p_number; return 'locked'; end if;
  update vnumber_codes set attempts = attempts + 1 where number = p_number;
  return 'bad';
end $$;

-- Привязать купленный номер к только что созданному аккаунту (только если он ещё свободен).
create or replace function public.vnumber_bind(p_number text, p_user bigint)
returns boolean language plpgsql set search_path = public as $$
declare n int;
begin
  update vnumbers set user_id = p_user, is_main = true where number = p_number and user_id is null and source = 'buy';
  get diagnostics n = row_count;
  return n = 1;
end $$;
revoke all on function public.vnumber_code_use(text, text, int), public.vnumber_bind(text, bigint) from public, anon, authenticated;
grant execute on function public.vnumber_code_use(text, text, int), public.vnumber_bind(text, bigint) to service_role;
