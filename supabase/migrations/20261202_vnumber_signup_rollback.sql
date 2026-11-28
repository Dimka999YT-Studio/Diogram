drop function if exists public.vnumber_bind(text, bigint);
drop function if exists public.vnumber_code_use(text, text, int);
drop function if exists public.vnumber_sell(bigint, text, int, text, int);
drop table if exists public.vnumber_codes;
alter table public.vnumber_stock drop column if exists price_stars;
-- tg_id и nullable user_id не откатываем, если уже есть купленные номера без аккаунта.
