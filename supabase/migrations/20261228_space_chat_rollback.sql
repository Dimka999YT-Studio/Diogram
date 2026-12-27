drop function if exists public.space_chat_charge(bigint, date, int, numeric);
drop function if exists public.space_chat_refund(bigint, date, boolean, numeric);
drop table if exists public.space_chat_log;
drop table if exists public.space_chat_daily;
