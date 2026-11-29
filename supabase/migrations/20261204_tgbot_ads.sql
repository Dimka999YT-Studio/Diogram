-- Реклама в мини-приложении бота: награда кристаллами, дневной лимит и пауза между показами (считает сервер).
alter table public.tgbot_users add column if not exists ads_day date;
alter table public.tgbot_users add column if not exists ads_today int not null default 0;
alter table public.tgbot_users add column if not exists ads_last timestamptz;

-- Засчитать просмотр: ok | wait | cap. Награда берётся из p_rewards по номеру показа за день (в тысячных кристалла).
create or replace function public.tgbot_ad_claim(p_tg bigint, p_today date, p_cap int, p_gap int, p_rewards int[])
returns table(status text, reward bigint, crystals bigint, shown int, wait_seconds int) language plpgsql set search_path = public as $$
declare u tgbot_users%rowtype; idx int; r bigint; w int;
begin
  insert into tgbot_users(tg_id) values (p_tg) on conflict do nothing;
  select * into u from tgbot_users where tg_id = p_tg for update;
  if u.ads_day is distinct from p_today then u.ads_today := 0; end if;
  if u.ads_today >= p_cap then return query select 'cap', 0::bigint, u.crystals, u.ads_today, 0; return; end if;
  if u.ads_last is not null and u.ads_last + make_interval(secs => p_gap) > now() then
    w := ceil(extract(epoch from (u.ads_last + make_interval(secs => p_gap) - now())))::int;
    return query select 'wait', 0::bigint, u.crystals, u.ads_today, w; return;
  end if;
  idx := least(u.ads_today, array_length(p_rewards, 1) - 1) + 1;
  r := p_rewards[idx];
  update tgbot_users set crystals = tgbot_users.crystals + r, ads_today = u.ads_today + 1, ads_day = p_today, ads_last = now()
   where tg_id = p_tg returning tgbot_users.crystals into u.crystals;
  return query select 'ok', r, u.crystals, u.ads_today + 1, 0;
end $$;
revoke all on function public.tgbot_ad_claim(bigint, date, int, int, int[]) from public, anon, authenticated;
grant execute on function public.tgbot_ad_claim(bigint, date, int, int, int[]) to service_role;
