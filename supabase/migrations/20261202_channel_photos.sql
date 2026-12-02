-- Фото в постах каналов: ссылка на файл в бакете chat-photos (хранится так же, как у messages.attachment_url).
alter table public.channel_messages add column if not exists attachment_url text;
