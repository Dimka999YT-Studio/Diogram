-- Лимитированные подарки: номер выдачи (series_no) и атомарная вставка под блокировкой, чтобы тираж не превысили при параллельных покупках.
alter table public.user_gifts add column if not exists series_no int;
create unique index if not exists user_gifts_series on public.user_gifts (gift_key, series_no) where series_no is not null;

create or replace function public.gift_insert_limited(p_key text, p_sender bigint, p_recipient bigint, p_message bigint, p_price int, p_limit int)
returns jsonb language plpgsql security definer set search_path = public as $$
declare n int; r public.user_gifts;
begin
  perform pg_advisory_xact_lock(hashtext('gift_limited_' || p_key));
  select coalesce(max(series_no), 0) + 1 into n from public.user_gifts where gift_key = p_key;
  if n > p_limit then return jsonb_build_object('sold_out', true); end if;
  insert into public.user_gifts (gift_key, sender_id, recipient_id, message_id, price, series_no)
  values (p_key, p_sender, p_recipient, p_message, p_price, n) returning * into r;
  return to_jsonb(r);
end $$;
revoke all on function public.gift_insert_limited(text, bigint, bigint, bigint, int, int) from public, anon, authenticated;
grant execute on function public.gift_insert_limited(text, bigint, bigint, bigint, int, int) to service_role;
