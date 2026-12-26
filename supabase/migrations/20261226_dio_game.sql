-- Dio Game (@Games): вопросы «угадай по фото и фактам», одиночные забеги.
create table if not exists dio_questions (
  id          bigserial primary key,
  category    text not null default '',
  modes       text[] not null default '{}',           -- solo | team
  level_solo  int,
  level_team  int,
  answers     text[] not null default '{}',
  facts       text[] not null default '{}',           -- 1..5, показываются по очереди
  photo_url   text,
  active      boolean not null default false,
  created_at  timestamptz not null default now()
);
create table if not exists dio_runs (
  id          bigserial primary key,
  user_id     bigint not null,
  qids        bigint[] not null,
  idx         int not null default 0,                  -- текущий вопрос
  opened      int not null default 1,                  -- открыто фактов у текущего
  score       int not null default 0,
  solved      int not null default 0,
  finished    boolean not null default false,
  created_at  timestamptz not null default now()
);
create index if not exists dio_runs_user_idx on dio_runs(user_id, id desc);
alter table dio_questions enable row level security;
alter table dio_runs enable row level security;

insert into dio_questions (category, modes, level_solo, level_team, answers, facts, active) values
('Их ценят администрация','{team}',null,1,
 '{Domer,MrDomer,Домер,Домер гриф,Domer Grief}',
 array['Настоящее имя — Сергей Камышников, популярный ютубер по Майнкрафту.',
 'У него не один, а сразу несколько проектов: главный канал про Minecraft и сервер ReallyWorld, ещё есть второй канал.',
 'Любит масштабные розыгрыши и пранки: часто делает видео, где притворяется кем-то другим или устраивает большие челленджи с донатами и сюрпризами для других стримеров.',
 'Начинал совсем юным: канал завёл в 12 лет и сначала снимал обычные Minecraft-ролики, а потом всё выросло в огромный проект с миллионами подписчиков.',
 'Он тесно связан с Зени: это его младший брат, они вместе делают контент и управляют сервером.'], true),
('Фрукт','{team}',null,2,'{Банан,Banana,🍌}',
 array['Фрукт имеет жёлтый цвет.','Данный фрукт любят обезьяны.'], true),
('Техника','{solo}',1,null,'{Наушники,Аирподсы}',
 array['Носят в ушах.','Слушают музыку и не только.'], true),
('Мессенджер / соцсети','{solo,team}',2,3,'{Diogram,Диограм}',
 array['Ты играешь в эту игру в этом мессенджере.','Ты прямо сейчас сидишь и пользуешься этим мессенджером.','Ты в нём зарегистрирован.'], true),
('Отдых','{solo}',3,null,'{Каникулы}',
 array['Бывают летние, зимние и т. д.'], true),
('Их ценят администрация','{solo,team}',3,3,'{Zeny,Зени}',
 array['Настоящее имя — Артём Камышников. Он часто появляется в роликах Домера, но у него и свой канал: там больше личного, челленджей и приколов.','Брат Сергея Камышникова.'], true);
