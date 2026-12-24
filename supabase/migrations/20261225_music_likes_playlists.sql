-- DiogramD Music: лайки песен (сердечки) и плейлисты (личные или для всех).
alter table public.music_tracks add column if not exists likes bigint not null default 0;

create table if not exists public.music_likes (
  track_id bigint not null references public.music_tracks(id) on delete cascade,
  user_id bigint not null,
  created_at timestamptz not null default now(),
  primary key (track_id, user_id)
);
create index if not exists music_likes_user on public.music_likes (user_id, created_at desc);

-- Лайк / снятие лайка. Под блокировкой строки песни, возвращает новое число лайков (-1: песни нет).
create or replace function public.music_like(p_track bigint, p_user bigint, p_on boolean) returns bigint
language plpgsql security definer set search_path = public as $$
declare n bigint;
begin
  perform 1 from public.music_tracks where id = p_track and not deleted for update;
  if not found then return -1; end if;
  if p_on then
    insert into public.music_likes (track_id, user_id) values (p_track, p_user) on conflict do nothing;
  else
    delete from public.music_likes where track_id = p_track and user_id = p_user;
  end if;
  select count(*) into n from public.music_likes where track_id = p_track;
  update public.music_tracks set likes = n where id = p_track;
  return n;
end $$;
revoke all on function public.music_like(bigint, bigint, boolean) from public, anon, authenticated;

create table if not exists public.music_playlists (
  id bigserial primary key,
  owner_id bigint not null,
  title text not null check (char_length(title) between 1 and 60),
  is_public boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists music_playlists_owner on public.music_playlists (owner_id);
create index if not exists music_playlists_public on public.music_playlists (id desc) where is_public;

create table if not exists public.music_playlist_tracks (
  playlist_id bigint not null references public.music_playlists(id) on delete cascade,
  track_id bigint not null references public.music_tracks(id) on delete cascade,
  added_at timestamptz not null default now(),
  primary key (playlist_id, track_id)
);
create index if not exists music_playlist_tracks_track on public.music_playlist_tracks (track_id);

-- Сколько живых песен в плейлистах (для списка).
create or replace function public.music_playlist_counts(p_ids bigint[]) returns table(playlist_id bigint, n bigint)
language sql security definer set search_path = public as $$
  select pt.playlist_id, count(*) from public.music_playlist_tracks pt
  join public.music_tracks t on t.id = pt.track_id and not t.deleted
  where pt.playlist_id = any(p_ids) group by pt.playlist_id;
$$;
revoke all on function public.music_playlist_counts(bigint[]) from public, anon, authenticated;

alter table public.music_likes enable row level security;
alter table public.music_playlists enable row level security;
alter table public.music_playlist_tracks enable row level security;
