-- DimkaTube (раздел «Видео» + Shorts): ролики, лайки, подписки на авторов. Сами файлы лежат во ВТОРОМ проекте Supabase (бакет videos),
-- здесь только метаданные: пути к файлам в хранилище второго проекта.
create table if not exists public.videos (
  id bigserial primary key,
  author_id bigint not null,
  title text not null check (char_length(title) between 1 and 100),
  descr text not null default '' check (char_length(descr) <= 1000),
  video_path text not null,
  poster_path text,
  mime text not null,
  size bigint not null default 0,
  kind text not null default 'video' check (kind in ('video', 'short')),
  duration int check (duration is null or duration between 1 and 36000),
  views bigint not null default 0,
  deleted boolean not null default false,
  created_at timestamptz not null default now()
);
create index if not exists videos_feed on public.videos (id desc) where not deleted;
create index if not exists videos_kind on public.videos (kind, id desc) where not deleted;
create index if not exists videos_author on public.videos (author_id, id desc) where not deleted;

create table if not exists public.video_likes (
  video_id bigint not null references public.videos(id) on delete cascade,
  user_id bigint not null,
  created_at timestamptz not null default now(),
  primary key (video_id, user_id)
);
create table if not exists public.video_follows (
  author_id bigint not null,
  user_id bigint not null,
  created_at timestamptz not null default now(),
  primary key (author_id, user_id),
  check (author_id <> user_id)
);
create index if not exists video_follows_user on public.video_follows (user_id);

create or replace function public.video_view(p_id bigint) returns void
language sql security definer set search_path = public as $$
  update public.videos set views = views + 1 where id = p_id and not deleted;
$$;
revoke all on function public.video_view(bigint) from public, anon, authenticated;

alter table public.videos enable row level security;
alter table public.video_likes enable row level security;
alter table public.video_follows enable row level security;
