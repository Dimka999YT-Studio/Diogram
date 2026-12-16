drop function if exists public.gift_make_nft(bigint, bigint, int, int, int);
drop index if exists public.user_gifts_nft_no;
alter table public.user_gifts drop column if exists nft_no, drop column if exists nft_model, drop column if exists nft_bg, drop column if exists nft_pattern, drop column if exists nft_at;
