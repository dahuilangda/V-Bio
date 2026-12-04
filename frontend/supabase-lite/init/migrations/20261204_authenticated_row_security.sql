-- 登录用户的行级安全。浏览器经网关访问项目数据：网关校验会话后签发带 user_id 的短令牌，
-- 请求以 authenticated 角色到达 PostgREST，由下面的策略限定每个用户可见与可写的行。
-- 服务角色（网关自身）持有 BYPASSRLS，不受影响。
-- 执行顺序：本文件 → 部署网关与前端 → 20261204_revoke_anon.sql

-- 服务角色读写全部行；新装库曾漏设这一属性，网关会被行级安全拦下。
alter role service_role bypassrls;

-- ── 身份与范围 ──────────────────────────────────────────────────────────────────────────
-- 网关签发的令牌声明位于 request.jwt.claims。范围函数以表所有者身份读取，
-- 策略里的子查询不会再次触发行级安全，否则会报策略递归。
create or replace function public.vbio_user_id() returns uuid
language sql stable as $$
  select (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'user_id')::uuid
$$;

create or replace function public.vbio_owned_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select p.id
  from public.projects p
  where p.deleted_at is null and p.user_id = vbio_user_id()
$$;

create or replace function public.vbio_shared_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_owned_project_ids()
  union
  select s.project_id
  from public.project_shares s
  join public.projects p on p.id = s.project_id and p.deleted_at is null
  where s.user_id = vbio_user_id()
$$;

create or replace function public.vbio_writable_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_owned_project_ids()
  union
  select s.project_id
  from public.project_shares s
  join public.projects p on p.id = s.project_id and p.deleted_at is null
  where s.user_id = vbio_user_id() and s.access_level = 'editor'
$$;

-- 单个任务的分享让接收者读到所在项目，页头依赖这一行，但不放开项目下的其他任务。
create or replace function public.vbio_readable_project_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select vbio_shared_project_ids()
  union
  select t.project_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id()
$$;

create or replace function public.vbio_shared_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select ts.project_task_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id()
$$;

create or replace function public.vbio_writable_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select t.id
  from public.project_tasks t
  where t.project_id in (select vbio_writable_project_ids())
  union
  select ts.project_task_id
  from public.project_task_shares ts
  join public.project_tasks t on t.id = ts.project_task_id
  join public.projects p on p.id = t.project_id and p.deleted_at is null
  where ts.user_id = vbio_user_id() and ts.access_level = 'editor'
$$;

create or replace function public.vbio_owned_task_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select t.id
  from public.project_tasks t
  where t.project_id in (select vbio_owned_project_ids())
$$;

create or replace function public.vbio_owned_token_ids() returns setof uuid
language sql security definer set search_path = public, pg_temp stable as $$
  select tk.id
  from public.api_tokens tk
  where tk.user_id = vbio_user_id()
$$;

-- ── 视图 ────────────────────────────────────────────────────────────────────────────────
-- 视图默认以所有者身份读取底层表，会绕过行级安全；改为以调用者身份执行。
alter view public.project_tasks_list set (security_invoker = true);
alter view public.project_task_counts set (security_invoker = true);
alter view public.project_lead_opt_child_tasks set (security_invoker = true);
alter view public.api_token_usage_daily set (security_invoker = true);

-- ── 归属列 ──────────────────────────────────────────────────────────────────────────────
-- 所有者与所属项目由创建时的策略决定，浏览器之后不能改写。
create or replace function public.reject_browser_change() returns trigger
language plpgsql as $$
begin
  raise exception '%', tg_argv[0];
end
$$;

drop trigger if exists trg_projects_keep_owner on public.projects;
create trigger trg_projects_keep_owner
before update of user_id on public.projects
for each row
when (new.user_id is distinct from old.user_id and current_user = 'authenticated')
execute function public.reject_browser_change('project owner cannot be changed');

drop trigger if exists trg_project_tasks_keep_project on public.project_tasks;
create trigger trg_project_tasks_keep_project
before update of project_id on public.project_tasks
for each row
when (new.project_id is distinct from old.project_id and current_user = 'authenticated')
execute function public.reject_browser_change('task cannot move to another project');

-- ── app_users ───────────────────────────────────────────────────────────────────────────
-- 登录用户只读展示列；已停用的账号不出现在分享对象的选择列表里。
drop policy if exists app_users_authenticated_display on public.app_users;
create policy app_users_authenticated_display
on public.app_users
for select
to authenticated
using (deleted_at is null);

-- ── projects ────────────────────────────────────────────────────────────────────────────
-- 读取策略会对写入后返回的行再检查一遍，而集合在语句开始时已经算好，新行不在其中；
-- 所以先按行判断所有者（软删除的项目不再可见），再落到可读项目。
drop policy if exists projects_authenticated_select on public.projects;
create policy projects_authenticated_select
on public.projects
for select
to authenticated
using ((user_id = vbio_user_id() and deleted_at is null) or id in (select vbio_readable_project_ids()));

drop policy if exists projects_authenticated_insert on public.projects;
create policy projects_authenticated_insert
on public.projects
for insert
to authenticated
with check (user_id = vbio_user_id());

drop policy if exists projects_authenticated_update on public.projects;
create policy projects_authenticated_update
on public.projects
for update
to authenticated
using (id in (select vbio_writable_project_ids()))
with check (id in (select vbio_writable_project_ids()));

-- ── project_tasks ───────────────────────────────────────────────────────────────────────
-- 任务级分享只覆盖被分享的那一行：编辑者可改可删该行，但不能在项目里新建任务。
drop policy if exists project_tasks_authenticated_select on public.project_tasks;
create policy project_tasks_authenticated_select
on public.project_tasks
for select
to authenticated
using (project_id in (select vbio_shared_project_ids()) or id in (select vbio_shared_task_ids()));

drop policy if exists project_tasks_authenticated_insert on public.project_tasks;
create policy project_tasks_authenticated_insert
on public.project_tasks
for insert
to authenticated
with check (project_id in (select vbio_writable_project_ids()));

drop policy if exists project_tasks_authenticated_update on public.project_tasks;
create policy project_tasks_authenticated_update
on public.project_tasks
for update
to authenticated
using (id in (select vbio_writable_task_ids()))
with check (id in (select vbio_writable_task_ids()));

drop policy if exists project_tasks_authenticated_delete on public.project_tasks;
create policy project_tasks_authenticated_delete
on public.project_tasks
for delete
to authenticated
using (id in (select vbio_writable_task_ids()));

-- ── project_shares / project_task_shares ────────────────────────────────────────────────
-- 所有者管理自己项目上的分享，其他用户只读到发给自己的记录。
drop policy if exists project_shares_authenticated_select on public.project_shares;
create policy project_shares_authenticated_select
on public.project_shares
for select
to authenticated
using (user_id = vbio_user_id() or project_id in (select vbio_owned_project_ids()));

drop policy if exists project_shares_authenticated_insert on public.project_shares;
create policy project_shares_authenticated_insert
on public.project_shares
for insert
to authenticated
with check (project_id in (select vbio_owned_project_ids()));

drop policy if exists project_shares_authenticated_update on public.project_shares;
create policy project_shares_authenticated_update
on public.project_shares
for update
to authenticated
using (project_id in (select vbio_owned_project_ids()))
with check (project_id in (select vbio_owned_project_ids()));

drop policy if exists project_shares_authenticated_delete on public.project_shares;
create policy project_shares_authenticated_delete
on public.project_shares
for delete
to authenticated
using (project_id in (select vbio_owned_project_ids()));

drop policy if exists project_task_shares_authenticated_select on public.project_task_shares;
create policy project_task_shares_authenticated_select
on public.project_task_shares
for select
to authenticated
using (user_id = vbio_user_id() or project_id in (select vbio_owned_project_ids()));

drop policy if exists project_task_shares_authenticated_insert on public.project_task_shares;
create policy project_task_shares_authenticated_insert
on public.project_task_shares
for insert
to authenticated
with check (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

drop policy if exists project_task_shares_authenticated_update on public.project_task_shares;
create policy project_task_shares_authenticated_update
on public.project_task_shares
for update
to authenticated
using (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
)
with check (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

drop policy if exists project_task_shares_authenticated_delete on public.project_task_shares;
create policy project_task_shares_authenticated_delete
on public.project_task_shares
for delete
to authenticated
using (
  project_id in (select vbio_owned_project_ids())
  and project_task_id in (select vbio_owned_task_ids())
);

-- ── project_copilot_messages / project_copilot_states ───────────────────────────────────
-- 对话按用户隔离。助手消息的 user_id 为空，以 metadata.owner_user_id 归属；
-- 插入时归属必须是本人，否则可以往别人的对话里写消息。
drop policy if exists project_copilot_messages_authenticated_select on public.project_copilot_messages;
create policy project_copilot_messages_authenticated_select
on public.project_copilot_messages
for select
to authenticated
using (user_id = vbio_user_id() or metadata ->> 'owner_user_id' = vbio_user_id()::text);

drop policy if exists project_copilot_messages_authenticated_insert on public.project_copilot_messages;
create policy project_copilot_messages_authenticated_insert
on public.project_copilot_messages
for insert
to authenticated
with check (
  (user_id = vbio_user_id() or user_id is null)
  and coalesce(metadata ->> 'owner_user_id', vbio_user_id()::text) = vbio_user_id()::text
);

drop policy if exists project_copilot_messages_authenticated_delete on public.project_copilot_messages;
create policy project_copilot_messages_authenticated_delete
on public.project_copilot_messages
for delete
to authenticated
using (user_id = vbio_user_id() or (user_id is null and metadata ->> 'owner_user_id' = vbio_user_id()::text));

drop policy if exists project_copilot_states_authenticated_select on public.project_copilot_states;
create policy project_copilot_states_authenticated_select
on public.project_copilot_states
for select
to authenticated
using (user_id = vbio_user_id());

drop policy if exists project_copilot_states_authenticated_insert on public.project_copilot_states;
create policy project_copilot_states_authenticated_insert
on public.project_copilot_states
for insert
to authenticated
with check (user_id = vbio_user_id());

drop policy if exists project_copilot_states_authenticated_update on public.project_copilot_states;
create policy project_copilot_states_authenticated_update
on public.project_copilot_states
for update
to authenticated
using (user_id = vbio_user_id())
with check (user_id = vbio_user_id());

drop policy if exists project_copilot_states_authenticated_delete on public.project_copilot_states;
create policy project_copilot_states_authenticated_delete
on public.project_copilot_states
for delete
to authenticated
using (user_id = vbio_user_id());

-- ── api_token_usage ─────────────────────────────────────────────────────────────────────
-- 用量记录按令牌归属；api_token_usage_daily 经 security_invoker 沿用这一条。
drop policy if exists api_token_usage_authenticated_select on public.api_token_usage;
create policy api_token_usage_authenticated_select
on public.api_token_usage
for select
to authenticated
using (token_id in (select vbio_owned_token_ids()));

-- ── 授权 ────────────────────────────────────────────────────────────────────────────────
-- 角色只拿到界面用到的命令：projects 不删除（软删除走 update），messages 不更新。
revoke all on public.app_users, public.api_tokens, public.api_token_usage, public.project_copilot_messages,
  public.project_copilot_states, public.project_shares, public.project_task_shares, public.project_tasks,
  public.projects
from authenticated;

grant select (id, username, name, avatar_url, created_at, last_login_at) on public.app_users to authenticated;
grant select, insert, update on public.projects to authenticated;
grant select, insert, update, delete on public.project_tasks to authenticated;
grant select, insert, update, delete on public.project_shares to authenticated;
grant select, insert, update, delete on public.project_task_shares to authenticated;
grant select, insert, delete on public.project_copilot_messages to authenticated;
grant select, insert, update, delete on public.project_copilot_states to authenticated;
grant select on public.api_token_usage to authenticated;

notify pgrst, 'reload schema';
