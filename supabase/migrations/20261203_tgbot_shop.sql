-- Донат-магазин бота: кристаллы и Di за звёзды Telegram. Купленные кристаллы отдельно (crystals_paid ⊆ crystals), «Удвоить» работает только с заработанными.
alter table public.tgbot_users add column if not exists crystals_paid bigint not null default 0 check (crystals_paid >= 0);

create table if not exists public.tgbot_purchases (
  charge_id text primary key,            -- номер платежа Telegram: выдача идемпотентна
  tg_id bigint not null,
  kind text not null check (kind in ('crystals', 'di')),
  amount bigint not null,                -- кристаллы в тысячных или Di целыми
  stars int not null,
  done boolean not null default false,
  created_at timestamptz not null default now()
);
alter table public.tgbot_purchases enable row level security;
revoke all on public.tgbot_purchases from anon, authenticated;
grant all on public.tgbot_purchases to service_role;

-- Списание: сначала купленные кристаллы, заработанные остаются для «Удвоить».
create or replace function public.tgbot_spend(p_tg bigint, p_cost int)
returns bigint language plpgsql set search_path = public as $$
declare c bigint;
begin
  update tgbot_users set crystals = crystals - p_cost, crystals_paid = greatest(crystals_paid - p_cost, 0)
   where tg_id = p_tg and crystals >= p_cost returning crystals into c;
  return coalesce(c, -1);
end $$;

-- Выдача промокода тоже списывает сначала купленные (то же правило).
create or replace function public.tgbot_promo_take(p_tg bigint, p_cost int)
returns table(status text, code text, crystals bigint, wait_seconds int) language plpgsql set search_path = public as $$
declare u tgbot_users%rowtype; p tgbot_promos%rowtype;
begin
  insert into tgbot_users(tg_id) values (p_tg) on conflict do nothing;
  select * into u from tgbot_users where tg_id = p_tg for update;
  if u.user_id is null then return query select 'not_linked', null::text, u.crystals, 0; return; end if;
  if u.promo_ready_at is null then return query select 'not_started', null::text, u.crystals, 0; return; end if;
  if u.promo_ready_at > now() then return query select 'waiting', null::text, u.crystals, ceil(extract(epoch from (u.promo_ready_at - now())))::int; return; end if;
  if u.crystals < p_cost then return query select 'no_crystals', null::text, u.crystals, 0; return; end if;
  select * into p from tgbot_promos where given_to_tg is null order by id limit 1 for update skip locked;
  if not found then return query select 'empty', null::text, u.crystals, 0; return; end if;
  update tgbot_promos set given_to_tg = p_tg, given_at = now() where id = p.id;
  update tgbot_users set crystals = tgbot_users.crystals - p_cost, crystals_paid = greatest(tgbot_users.crystals_paid - p_cost, 0), promo_ready_at = null
   where tg_id = p_tg returning tgbot_users.crystals into u.crystals;
  return query select 'ok', p.code, u.crystals, 0;
end $$;

-- Удвоить или потерять только заработанные (купленные не трогаем). status: empty | wait | win | lose
create or replace function public.tgbot_double(p_tg bigint, p_win boolean, p_every int)
returns table(status text, crystals bigint, wait_seconds int) language plpgsql set search_path = public as $$
declare u tgbot_users%rowtype; w int; earned bigint; c bigint;
begin
  insert into tgbot_users(tg_id) values (p_tg) on conflict do nothing;
  select * into u from tgbot_users where tg_id = p_tg for update;
  earned := u.crystals - u.crystals_paid;
  if earned <= 0 then return query select 'empty', u.crystals, 0; return; end if;
  if u.last_double is not null and u.last_double + make_interval(secs => p_every) > now() then
    w := ceil(extract(epoch from (u.last_double + make_interval(secs => p_every) - now())))::int;
    return query select 'wait', u.crystals, w; return;
  end if;
  c := u.crystals_paid + case when p_win then earned * 2 else 0 end;
  update tgbot_users set crystals = c, last_double = now() where tg_id = p_tg;
  return query select case when p_win then 'win' else 'lose' end, c, 0;
end $$;

-- Начало покупки: new (выдавать) | retry (платёж уже записан, но не выдан) | dup (уже выдано).
create or replace function public.tgbot_purchase_begin(p_tg bigint, p_kind text, p_amount bigint, p_stars int, p_charge text)
returns text language plpgsql set search_path = public as $$
declare r tgbot_purchases%rowtype;
begin
  select * into r from tgbot_purchases where charge_id = p_charge for update;
  if found then return case when r.done then 'dup' else 'retry' end; end if;
  insert into tgbot_purchases(charge_id, tg_id, kind, amount, stars) values (p_charge, p_tg, p_kind, p_amount, p_stars);
  return 'new';
end $$;

-- Выдать купленные кристаллы и закрыть платёж одной транзакцией. Возвращает остаток.
create or replace function public.tgbot_purchase_crystals(p_charge text)
returns bigint language plpgsql set search_path = public as $$
declare r tgbot_purchases%rowtype; c bigint;
begin
  select * into r from tgbot_purchases where charge_id = p_charge and kind = 'crystals' and not done for update;
  if not found then return -1; end if;
  insert into tgbot_users(tg_id) values (r.tg_id) on conflict do nothing;
  update tgbot_users set crystals = crystals + r.amount, crystals_paid = crystals_paid + r.amount where tg_id = r.tg_id returning crystals into c;
  update tgbot_purchases set done = true where charge_id = p_charge;
  return c;
end $$;

create or replace function public.tgbot_purchase_done(p_charge text)
returns void language plpgsql set search_path = public as $$
begin update tgbot_purchases set done = true where charge_id = p_charge; end $$;

revoke all on function public.tgbot_spend(bigint, int), public.tgbot_promo_take(bigint, int), public.tgbot_double(bigint, boolean, int),
  public.tgbot_purchase_begin(bigint, text, bigint, int, text), public.tgbot_purchase_crystals(text), public.tgbot_purchase_done(text) from public, anon, authenticated;
grant execute on function public.tgbot_spend(bigint, int), public.tgbot_promo_take(bigint, int), public.tgbot_double(bigint, boolean, int),
  public.tgbot_purchase_begin(bigint, text, bigint, int, text), public.tgbot_purchase_crystals(text), public.tgbot_purchase_done(text) to service_role;
