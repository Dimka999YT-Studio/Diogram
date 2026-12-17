-- DG coin для Arrow Puzzle (Telegram-игра): баланс, дневные лимиты реклам, колесо и кейс. Игрок = Telegram ID.
create table if not exists public.dg_players (
  tg_id bigint primary key,
  dg int not null default 0 check (dg >= 0),
  day date,                                   -- день (МСК), к которому относятся счётчики ниже
  ads_earn int not null default 0,            -- реклам для «Заработать DG» за день (лимит 15)
  earn_prog int not null default 0,           -- прогресс до следующей монеты (0..2, из 3 реклам)
  wheel_ads int not null default 0,           -- реклам для колеса за день (нужно 5)
  wheel_done boolean not null default false,  -- колесо сегодня уже крутили
  case_ads int not null default 0,            -- реклам для кейса за день (нужно 5)
  case_done boolean not null default false,   -- кейс сегодня уже открывали
  ad_for text,                                -- для чего игрок начал смотреть ролик (earn | wheel | case)
  ad_at timestamptz,                          -- когда начал
  gc_pending int not null default 0,          -- игровые кристаллы-приз, ждут, пока игра их заберёт
  exchanged int not null default 0,           -- сколько DG всего обменяно (для статистики)
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.dg_log (
  id bigserial primary key,
  tg_id bigint not null,
  kind text not null,                         -- earn | wheel | case | exchange
  detail text,
  created_at timestamptz not null default now()
);
create index if not exists dg_log_tg on public.dg_log(tg_id, created_at desc);

alter table public.dg_players enable row level security;
alter table public.dg_log enable row level security;
revoke all on public.dg_players, public.dg_log from anon, authenticated;
revoke all on sequence public.dg_log_id_seq from anon, authenticated;
