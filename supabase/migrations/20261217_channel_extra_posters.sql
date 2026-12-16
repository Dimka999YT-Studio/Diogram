-- Список людей, которым владелец разрешил писать в канал (кроме владельца и персонала при staff_post).
alter table public.channels add column if not exists extra_posters bigint[] not null default '{}';
