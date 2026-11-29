drop function if exists public.tgbot_ad_claim(bigint, date, int, int, int[]);
alter table public.tgbot_users drop column if exists ads_last, drop column if exists ads_today, drop column if exists ads_day;
