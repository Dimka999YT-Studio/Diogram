-- Miner Deal: игровое состояние на сервере (по Telegram ID) и магазин товаров за игровые TON/BTC.
create table if not exists public.miner_players (
  tg_id bigint primary key,
  state jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.miner_shop_items (
  id text primary key,
  title text not null,
  descr text,
  price_ton numeric not null default 0 check (price_ton >= 0),
  price_btc numeric not null default 0 check (price_btc >= 0),
  kind text not null check (kind in ('pool', 'promo_rainbow', 'crystals')),  -- pool: коды кладёт владелец; promo_rainbow: код создаётся при покупке; crystals: зачисление в бота
  amount bigint,                      -- promo_rainbow: сколько кругов; crystals: тысячные кристалла
  stock int check (stock is null or stock >= 0),   -- null = без ограничения (для pool остаток = свободные коды)
  sort int not null default 0,
  active boolean not null default true
);

create table if not exists public.miner_shop_codes (
  id bigserial primary key,
  item_id text not null references public.miner_shop_items(id) on delete cascade,
  code text not null,
  taken_by bigint,
  taken_at timestamptz
);
create index if not exists miner_shop_codes_free on public.miner_shop_codes(item_id) where taken_by is null;

create table if not exists public.miner_purchases (
  id bigserial primary key,
  tg_id bigint not null,
  item_id text not null references public.miner_shop_items(id),
  code text,
  created_at timestamptz not null default now(),
  unique (tg_id, item_id)             -- каждый товар один раз на Telegram-аккаунт
);

alter table public.miner_players enable row level security;
alter table public.miner_shop_items enable row level security;
alter table public.miner_shop_codes enable row level security;
alter table public.miner_purchases enable row level security;
revoke all on public.miner_players, public.miner_shop_items, public.miner_shop_codes, public.miner_purchases from anon, authenticated;
revoke all on sequence public.miner_shop_codes_id_seq, public.miner_purchases_id_seq from anon, authenticated;

-- Купить: ok | no_item | owned | sold_out. Остаток уменьшается атомарно, повторная покупка того же товара невозможна.
create or replace function public.miner_shop_buy(p_tg bigint, p_item text)
returns table(status text, code text, stock_left int) language plpgsql set search_path = public as $$
declare it miner_shop_items%rowtype; c miner_shop_codes%rowtype; left_n int;
begin
  select * into it from miner_shop_items where id = p_item and active for update;
  if not found then return query select 'no_item', null::text, 0; return; end if;
  if exists (select 1 from miner_purchases where tg_id = p_tg and item_id = p_item) then
    return query select 'owned', null::text, 0; return; end if;
  if it.kind = 'pool' then
    select * into c from miner_shop_codes where item_id = p_item and taken_by is null order by id limit 1 for update skip locked;
    if not found then return query select 'sold_out', null::text, 0; return; end if;
    update miner_shop_codes set taken_by = p_tg, taken_at = now() where id = c.id;
    insert into miner_purchases(tg_id, item_id, code) values (p_tg, p_item, c.code);
    select count(*)::int into left_n from miner_shop_codes where item_id = p_item and taken_by is null;
    return query select 'ok', c.code, left_n; return;
  end if;
  if it.stock is not null then
    if it.stock <= 0 then return query select 'sold_out', null::text, 0; return; end if;
    update miner_shop_items set stock = stock - 1 where id = p_item returning stock into left_n;
  else left_n := 0; end if;
  insert into miner_purchases(tg_id, item_id) values (p_tg, p_item);
  return query select 'ok', null::text, left_n;
end $$;

-- Отмена покупки при сбое выдачи: вернуть остаток или код.
create or replace function public.miner_shop_undo(p_tg bigint, p_item text) returns boolean language plpgsql set search_path = public as $$
declare it miner_shop_items%rowtype;
begin
  select * into it from miner_shop_items where id = p_item for update;
  if not found then return false; end if;
  if not exists (select 1 from miner_purchases where tg_id = p_tg and item_id = p_item) then return false; end if;
  delete from miner_purchases where tg_id = p_tg and item_id = p_item;
  if it.kind = 'pool' then update miner_shop_codes set taken_by = null, taken_at = null where item_id = p_item and taken_by = p_tg;
  elsif it.stock is not null then update miner_shop_items set stock = stock + 1 where id = p_item; end if;
  return true;
end $$;

revoke all on function public.miner_shop_buy(bigint, text), public.miner_shop_undo(bigint, text) from public, anon, authenticated;
grant execute on function public.miner_shop_buy(bigint, text), public.miner_shop_undo(bigint, text) to service_role;

insert into public.miner_shop_items(id, title, descr, price_ton, price_btc, kind, amount, stock, sort) values
  ('username', 'Промокод на коллекционный юзернейм в Diogram', 'Код вводится в Diogram (меню «Промокод») или в боте', 0, 50, 'pool', null, null, 1),
  ('circle', 'Промокод на 1 радужный круг в Diogram', 'Код вводится в Diogram (меню «Промокод») или в боте', 0.1, 0, 'promo_rainbow', 1, 1, 2),
  ('crystals01', '0.100 кристаллов в бота @DiogramRobot', 'Зачисляются сразу', 0.1, 0, 'crystals', 100, 10, 3),
  ('crystal1', '1 кристалл в бота @DiogramRobot', 'Зачисляется сразу', 0, 2, 'crystals', 1000, 1, 4)
on conflict (id) do nothing;
