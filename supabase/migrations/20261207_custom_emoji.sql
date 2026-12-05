-- Кастомные эмодзи как в Telegram: наборы (пак с названием) и картинки в них.
-- Пока создаёт и использует только owner. Картинки лежат в публичном бакете avatars (папка emoji/).
-- В тексте эмодзи это токен ⟦e:ID⟧ (ID картинки), клиент рисует его картинкой.
create table if not exists public.emoji_packs (
  id bigserial primary key,
  name text not null check (char_length(name) between 1 and 60),
  created_by bigint not null,
  created_at timestamptz not null default now()
);
create table if not exists public.emoji_items (
  id bigserial primary key,
  pack_id bigint not null references public.emoji_packs(id) on delete cascade,
  sort_no int not null default 0,
  url text not null,
  created_at timestamptz not null default now()
);
create index if not exists emoji_items_pack on public.emoji_items (pack_id, sort_no);
-- Сохранённые наборы пользователя (из них можно выбирать эмодзи при отправке).
create table if not exists public.emoji_saved (
  user_id bigint not null,
  pack_id bigint not null references public.emoji_packs(id) on delete cascade,
  saved_at timestamptz not null default now(),
  primary key (user_id, pack_id)
);
-- Эмодзи-статус: значок в конце имени профиля.
create table if not exists public.emoji_status (
  user_id bigint primary key,
  emoji_id bigint not null references public.emoji_items(id) on delete cascade,
  set_at timestamptz not null default now()
);
alter table public.emoji_packs enable row level security;
alter table public.emoji_items enable row level security;
alter table public.emoji_saved enable row level security;
alter table public.emoji_status enable row level security;
