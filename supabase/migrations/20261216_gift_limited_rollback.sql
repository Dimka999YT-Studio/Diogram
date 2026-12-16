drop function if exists public.gift_insert_limited(text, bigint, bigint, bigint, int, int);
drop index if exists public.user_gifts_series;
alter table public.user_gifts drop column if exists series_no;
