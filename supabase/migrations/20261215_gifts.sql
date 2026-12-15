-- Подарки как в Telegram: «Сердечко» за Di. Подарок отправляется в личный чат (сообщение типа gift)
-- и попадает в коллекцию получателя; получатель может скрыть его в профиле.
create table if not exists public.user_gifts (
  id bigserial primary key,
  gift_key text not null,
  sender_id bigint not null,
  recipient_id bigint not null,
  message_id bigint,
  price int not null check (price >= 0),
  hidden boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists user_gifts_recipient on public.user_gifts (recipient_id, id desc);
alter table public.user_gifts enable row level security;
