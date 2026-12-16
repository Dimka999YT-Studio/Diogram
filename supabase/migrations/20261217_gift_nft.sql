-- Превращение «Гирлянды» в NFT: номер NFT, модель, фон и узор. Номер выдаёт функция под блокировкой.
alter table public.user_gifts
  add column if not exists nft_no int,
  add column if not exists nft_model int,
  add column if not exists nft_bg int,
  add column if not exists nft_pattern int,
  add column if not exists nft_at timestamptz;
create unique index if not exists user_gifts_nft_no on public.user_gifts (nft_no) where nft_no is not null;

create or replace function public.gift_make_nft(p_gift bigint, p_owner bigint, p_model int, p_bg int, p_pattern int)
returns jsonb language plpgsql security definer set search_path = public as $$
declare n int; r public.user_gifts;
begin
  perform pg_advisory_xact_lock(hashtext('gift_nft'));
  select coalesce(max(nft_no), 0) + 1 into n from public.user_gifts;
  update public.user_gifts set nft_no = n, nft_model = p_model, nft_bg = p_bg, nft_pattern = p_pattern, nft_at = now()
   where id = p_gift and recipient_id = p_owner and gift_key = 'garland' and nft_no is null returning * into r;
  if not found then return jsonb_build_object('error', 'not_convertible'); end if;
  return to_jsonb(r);
end $$;
revoke all on function public.gift_make_nft(bigint, bigint, int, int, int) from public, anon, authenticated;
grant execute on function public.gift_make_nft(bigint, bigint, int, int, int) to service_role;
