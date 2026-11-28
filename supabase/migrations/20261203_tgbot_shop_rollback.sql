-- Возвращает прежние версии spend/promo_take/double (из 20261129 и 20261201), покупки не откатываются, если они были.
drop function if exists public.tgbot_purchase_done(text);
drop function if exists public.tgbot_purchase_crystals(text);
drop function if exists public.tgbot_purchase_begin(bigint, text, bigint, int, text);
create or replace function public.tgbot_spend(p_tg bigint, p_cost int) returns bigint language plpgsql set search_path = public as $$
declare c bigint; begin update tgbot_users set crystals = crystals - p_cost where tg_id = p_tg and crystals >= p_cost returning crystals into c; return coalesce(c, -1); end $$;
-- tgbot_double и tgbot_promo_take: вернуть определения из 20261129_tgbot.sql вручную; таблицу tgbot_purchases и колонку crystals_paid оставить, если были покупки.
