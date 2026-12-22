-- Подарок «Квадрат» (тираж 1000, 50 Di): NFT из него можно делать тем же gift_make_nft, нумерация своя (#1.. у квадрата).
-- Функция только расширяет список допустимых подарков (garland, lotus, square); в остальном как в 20261218.
create or replace function public.gift_make_nft(p_gift bigint, p_owner bigint, p_model int, p_bg int, p_pattern int)
returns jsonb language plpgsql security definer set search_path = public as $$
declare n int; k text; r public.user_gifts;
begin
  select gift_key into k from public.user_gifts where id = p_gift and recipient_id = p_owner and nft_no is null;
  if k is null or k not in ('garland', 'lotus', 'square') then return jsonb_build_object('error', 'not_convertible'); end if;
  perform pg_advisory_xact_lock(hashtext('gift_nft_' || k));
  select coalesce(max(nft_no), 0) + 1 into n from public.user_gifts where gift_key = k;
  update public.user_gifts set nft_no = n, nft_model = p_model, nft_bg = p_bg, nft_pattern = p_pattern, nft_at = now()
   where id = p_gift and recipient_id = p_owner and gift_key = k and nft_no is null returning * into r;
  if not found then return jsonb_build_object('error', 'not_convertible'); end if;
  return to_jsonb(r);
end $$;
revoke all on function public.gift_make_nft(bigint, bigint, int, int, int) from public, anon, authenticated;
grant execute on function public.gift_make_nft(bigint, bigint, int, int, int) to service_role;
