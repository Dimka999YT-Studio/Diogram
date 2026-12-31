-- Кликер Dio Game: скины кнопки с фото (присылает владелец через бота).
create table if not exists ck_skins (
  id         bigserial primary key,
  name       text not null,
  photo_url  text not null,
  req_level  int  not null default 1,   -- с какого уровня кликера скин доступен
  active     boolean not null default true,
  created_at timestamptz not null default now()
);
alter table ck_skins enable row level security;
