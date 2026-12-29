-- Space Station 0.8: кошелёк (галстуки 👔, звёзды ⭐), наборы с своей валютой, купленные и надетые предметы.
-- Каталог предметов лежит в коде (space_shop.py), в базе только кошельки, владение и надетое.
create table if not exists public.space_wallet (
  user_id bigint primary key,
  ties bigint not null default 0 check (ties >= 0),
  stars bigint not null default 0 check (stars >= 0),
  active_set text,
  updated_at timestamptz not null default now()
);
create table if not exists public.space_set_owned (
  user_id bigint not null,
  set_key text not null,
  units bigint not null default 0 check (units >= 0),
  opened_at timestamptz not null default now(),
  primary key (user_id, set_key)
);
create table if not exists public.space_owned (
  user_id bigint not null,
  item_key text not null,
  cur text not null,
  price bigint not null default 0,
  bought_at timestamptz not null default now(),
  primary key (user_id, item_key)
);
create table if not exists public.space_equipped (
  user_id bigint not null,
  slot text not null,
  item_key text not null,
  primary key (user_id, slot)
);
create table if not exists public.space_shop_log (
  id bigserial primary key,
  created_at timestamptz not null default now(),
  user_id bigint not null,
  kind text not null,
  detail jsonb not null default '{}'::jsonb
);
create index if not exists space_shop_log_user on public.space_shop_log (user_id, id desc);
alter table public.space_wallet enable row level security;
alter table public.space_set_owned enable row level security;
alter table public.space_owned enable row level security;
alter table public.space_equipped enable row level security;
alter table public.space_shop_log enable row level security;
revoke all on public.space_wallet, public.space_set_owned, public.space_owned, public.space_equipped, public.space_shop_log from anon, authenticated;
grant all on public.space_wallet, public.space_set_owned, public.space_owned, public.space_equipped, public.space_shop_log to service_role;
grant usage, select on sequence public.space_shop_log_id_seq to service_role;

-- Награда за матч: галстуки всегда, единицы только в активный открытый набор.
create or replace function public.space_reward(p_user bigint, p_ties bigint, p_units bigint)
returns jsonb language plpgsql set search_path = public as $$
declare w space_wallet; got bigint := 0;
begin
  insert into space_wallet(user_id, ties) values (p_user, greatest(p_ties, 0))
    on conflict (user_id) do update set ties = space_wallet.ties + greatest(p_ties, 0), updated_at = now()
    returning * into w;
  if w.active_set is not null and p_units > 0 then
    update space_set_owned set units = units + p_units where user_id = p_user and set_key = w.active_set;
    if found then got := p_units; end if;
  end if;
  insert into space_shop_log(user_id, kind, detail) values (p_user, 'reward', jsonb_build_object('ties', p_ties, 'units', got, 'set', w.active_set));
  return jsonb_build_object('ok', true, 'ties', w.ties, 'units', got, 'set', w.active_set);
end $$;

-- Выдача владельцем (p_ties / p_stars могут быть отрицательными, ниже нуля не уйти).
create or replace function public.space_grant(p_user bigint, p_ties bigint, p_stars bigint)
returns jsonb language plpgsql set search_path = public as $$
declare w space_wallet;
begin
  insert into space_wallet(user_id) values (p_user) on conflict do nothing;
  select * into w from space_wallet where user_id = p_user for update;
  if w.ties + p_ties < 0 or w.stars + p_stars < 0 then return jsonb_build_object('ok', false, 'error', 'funds'); end if;
  update space_wallet set ties = ties + p_ties, stars = stars + p_stars, updated_at = now() where user_id = p_user returning * into w;
  insert into space_shop_log(user_id, kind, detail) values (p_user, 'grant', jsonb_build_object('ties', p_ties, 'stars', p_stars));
  return jsonb_build_object('ok', true, 'ties', w.ties, 'stars', w.stars);
end $$;

-- Открыть набор за галстуки (без случайности). Первый открытый набор становится активным.
create or replace function public.space_open_set(p_user bigint, p_set text, p_price bigint)
returns jsonb language plpgsql set search_path = public as $$
declare w space_wallet;
begin
  insert into space_wallet(user_id) values (p_user) on conflict do nothing;
  select * into w from space_wallet where user_id = p_user for update;
  if exists (select 1 from space_set_owned where user_id = p_user and set_key = p_set) then return jsonb_build_object('ok', false, 'error', 'owned'); end if;
  if w.ties < p_price then return jsonb_build_object('ok', false, 'error', 'funds'); end if;
  update space_wallet set ties = ties - p_price, active_set = coalesce(active_set, p_set), updated_at = now() where user_id = p_user returning * into w;
  insert into space_set_owned(user_id, set_key) values (p_user, p_set);
  insert into space_shop_log(user_id, kind, detail) values (p_user, 'open_set', jsonb_build_object('set', p_set, 'price', p_price));
  return jsonb_build_object('ok', true, 'ties', w.ties);
end $$;

-- Купить предмет: cur = ties | stars (кошелёк) | units (единицы набора p_set).
create or replace function public.space_buy_item(p_user bigint, p_item text, p_cur text, p_set text, p_price bigint)
returns jsonb language plpgsql set search_path = public as $$
declare w space_wallet; u bigint;
begin
  insert into space_wallet(user_id) values (p_user) on conflict do nothing;
  select * into w from space_wallet where user_id = p_user for update;
  if exists (select 1 from space_owned where user_id = p_user and item_key = p_item) then return jsonb_build_object('ok', false, 'error', 'owned'); end if;
  if p_cur = 'ties' then
    if w.ties < p_price then return jsonb_build_object('ok', false, 'error', 'funds'); end if;
    update space_wallet set ties = ties - p_price, updated_at = now() where user_id = p_user;
  elsif p_cur = 'stars' then
    if w.stars < p_price then return jsonb_build_object('ok', false, 'error', 'funds'); end if;
    update space_wallet set stars = stars - p_price, updated_at = now() where user_id = p_user;
  elsif p_cur = 'units' then
    select units into u from space_set_owned where user_id = p_user and set_key = p_set for update;
    if not found then return jsonb_build_object('ok', false, 'error', 'noset'); end if;
    if u < p_price then return jsonb_build_object('ok', false, 'error', 'funds'); end if;
    update space_set_owned set units = units - p_price where user_id = p_user and set_key = p_set;
  else
    return jsonb_build_object('ok', false, 'error', 'cur');
  end if;
  insert into space_owned(user_id, item_key, cur, price) values (p_user, p_item, p_cur, p_price);
  insert into space_shop_log(user_id, kind, detail) values (p_user, 'buy', jsonb_build_object('item', p_item, 'cur', p_cur, 'price', p_price));
  return jsonb_build_object('ok', true);
end $$;

-- Сделать набор активным (единицы этого набора капают за матч). null = ни один.
create or replace function public.space_set_active(p_user bigint, p_set text)
returns jsonb language plpgsql set search_path = public as $$
begin
  insert into space_wallet(user_id) values (p_user) on conflict do nothing;
  if p_set is not null and not exists (select 1 from space_set_owned where user_id = p_user and set_key = p_set) then
    return jsonb_build_object('ok', false, 'error', 'noset');
  end if;
  update space_wallet set active_set = p_set, updated_at = now() where user_id = p_user;
  return jsonb_build_object('ok', true);
end $$;

revoke all on function public.space_reward(bigint, bigint, bigint), public.space_grant(bigint, bigint, bigint), public.space_open_set(bigint, text, bigint), public.space_buy_item(bigint, text, text, text, bigint), public.space_set_active(bigint, text) from public, anon, authenticated;
grant execute on function public.space_reward(bigint, bigint, bigint), public.space_grant(bigint, bigint, bigint), public.space_open_set(bigint, text, bigint), public.space_buy_item(bigint, text, text, text, bigint), public.space_set_active(bigint, text) to service_role;
