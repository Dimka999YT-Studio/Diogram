-- DiogramD Music: песни (файлы лежат во втором проекте Supabase, бакет music), счётчик прослушиваний.
create table if not exists public.music_tracks (
  id bigserial primary key,
  author_id bigint not null,
  title text not null check (char_length(title) between 1 and 100),
  artist text not null default '' check (char_length(artist) <= 100),
  audio_path text not null,
  cover_path text,
  mime text not null default 'audio/mpeg',
  size bigint not null default 0,
  duration int check (duration is null or duration between 1 and 36000),
  plays bigint not null default 0,
  deleted boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists music_feed on public.music_tracks (id desc) where not deleted;

create or replace function public.music_play(p_id bigint) returns bigint
language sql security definer set search_path = public as $$
  update public.music_tracks set plays = plays + 1 where id = p_id and not deleted returning plays;
$$;
revoke all on function public.music_play(bigint) from public, anon, authenticated;

alter table public.music_tracks enable row level security;
