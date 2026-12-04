-- 回滚 20261204_revoke_anon.sql，手工执行。恢复匿名读写：仅在前端退回直连 PostgREST 的版本时使用，
-- 恢复后任何能连到 PostgREST 的客户端都可以读写全部项目数据。
-- 本目录不由 run.sh 自动执行，也不要把回滚脚本放回 init/migrations/。

grant usage on schema public to anon;
grant select (id, username, name, avatar_url, created_at, last_login_at) on public.app_users to anon;
grant select, insert, update, delete on public.projects to anon;
grant select, insert, update, delete on public.project_tasks to anon;
grant select, insert, update, delete on public.project_shares to anon;
grant select, insert, update, delete on public.project_task_shares to anon;
grant select, insert, update, delete on public.project_copilot_messages to anon;
grant select, insert, update, delete on public.project_copilot_states to anon;
grant select, insert, update, delete on public.api_token_usage to anon;

create policy app_users_anon_display
on public.app_users
for select
to anon
using (deleted_at is null);

create policy projects_anon_select on public.projects for select to anon using (true);
create policy projects_anon_insert on public.projects for insert to anon with check (true);
create policy projects_anon_update on public.projects for update to anon using (true) with check (true);
create policy projects_anon_delete on public.projects for delete to anon using (true);

create policy project_tasks_anon_select on public.project_tasks for select to anon using (true);
create policy project_tasks_anon_insert on public.project_tasks for insert to anon with check (true);
create policy project_tasks_anon_update on public.project_tasks for update to anon using (true) with check (true);
create policy project_tasks_anon_delete on public.project_tasks for delete to anon using (true);

create policy project_shares_anon_select on public.project_shares for select to anon using (true);
create policy project_shares_anon_insert on public.project_shares for insert to anon with check (true);
create policy project_shares_anon_update on public.project_shares for update to anon using (true) with check (true);
create policy project_shares_anon_delete on public.project_shares for delete to anon using (true);

create policy project_task_shares_anon_select on public.project_task_shares for select to anon using (true);
create policy project_task_shares_anon_insert on public.project_task_shares for insert to anon with check (true);
create policy project_task_shares_anon_update on public.project_task_shares for update to anon using (true) with check (true);
create policy project_task_shares_anon_delete on public.project_task_shares for delete to anon using (true);

create policy project_copilot_messages_anon_select on public.project_copilot_messages for select to anon using (true);
create policy project_copilot_messages_anon_insert on public.project_copilot_messages for insert to anon with check (true);
create policy project_copilot_messages_anon_update on public.project_copilot_messages for update to anon using (true) with check (true);
create policy project_copilot_messages_anon_delete on public.project_copilot_messages for delete to anon using (true);

create policy project_copilot_states_anon_select on public.project_copilot_states for select to anon using (true);
create policy project_copilot_states_anon_insert on public.project_copilot_states for insert to anon with check (true);
create policy project_copilot_states_anon_update on public.project_copilot_states for update to anon using (true) with check (true);
create policy project_copilot_states_anon_delete on public.project_copilot_states for delete to anon using (true);

create policy api_token_usage_anon_select on public.api_token_usage for select to anon using (true);
create policy api_token_usage_anon_insert on public.api_token_usage for insert to anon with check (true);
create policy api_token_usage_anon_update on public.api_token_usage for update to anon using (true) with check (true);
create policy api_token_usage_anon_delete on public.api_token_usage for delete to anon using (true);
