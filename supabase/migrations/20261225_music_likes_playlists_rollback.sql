drop function if exists public.music_playlist_counts(bigint[]);
drop table if exists public.music_playlist_tracks;
drop table if exists public.music_playlists;
drop function if exists public.music_like(bigint, bigint, boolean);
drop table if exists public.music_likes;
alter table public.music_tracks drop column if exists likes;
