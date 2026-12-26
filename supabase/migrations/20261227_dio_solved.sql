-- Dio Game: пройденные вопросы больше не выпадают игроку (отдельно для одиночного и командного режима).
create table if not exists dio_solved (
  user_id  bigint not null,
  qid      bigint not null,
  mode     text   not null,            -- solo | team
  at       timestamptz not null default now(),
  primary key (user_id, qid, mode)
);
alter table dio_solved enable row level security;
