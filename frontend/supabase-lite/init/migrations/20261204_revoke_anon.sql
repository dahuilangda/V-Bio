-- 匿名角色不再持有任何数据权限：浏览器一律经网关以登录身份访问
-- （见 20261204_authenticated_row_security.sql）。在网关与前端都已切换之后执行。
-- 回滚：20261204_revoke_anon_rollback.sql

drop policy if exists app_users_anon_display on public.app_users;

drop policy if exists projects_anon_select on public.projects;
drop policy if exists projects_anon_insert on public.projects;
drop policy if exists projects_anon_update on public.projects;
drop policy if exists projects_anon_delete on public.projects;

drop policy if exists project_tasks_anon_select on public.project_tasks;
drop policy if exists project_tasks_anon_insert on public.project_tasks;
drop policy if exists project_tasks_anon_update on public.project_tasks;
drop policy if exists project_tasks_anon_delete on public.project_tasks;

drop policy if exists project_shares_anon_select on public.project_shares;
drop policy if exists project_shares_anon_insert on public.project_shares;
drop policy if exists project_shares_anon_update on public.project_shares;
drop policy if exists project_shares_anon_delete on public.project_shares;

drop policy if exists project_task_shares_anon_select on public.project_task_shares;
drop policy if exists project_task_shares_anon_insert on public.project_task_shares;
drop policy if exists project_task_shares_anon_update on public.project_task_shares;
drop policy if exists project_task_shares_anon_delete on public.project_task_shares;

drop policy if exists project_copilot_messages_anon_select on public.project_copilot_messages;
drop policy if exists project_copilot_messages_anon_insert on public.project_copilot_messages;
drop policy if exists project_copilot_messages_anon_update on public.project_copilot_messages;
drop policy if exists project_copilot_messages_anon_delete on public.project_copilot_messages;

drop policy if exists project_copilot_states_anon_select on public.project_copilot_states;
drop policy if exists project_copilot_states_anon_insert on public.project_copilot_states;
drop policy if exists project_copilot_states_anon_update on public.project_copilot_states;
drop policy if exists project_copilot_states_anon_delete on public.project_copilot_states;

drop policy if exists api_token_usage_anon_select on public.api_token_usage;
drop policy if exists api_token_usage_anon_insert on public.api_token_usage;
drop policy if exists api_token_usage_anon_update on public.api_token_usage;
drop policy if exists api_token_usage_anon_delete on public.api_token_usage;

revoke all on all tables in schema public from anon;
revoke select (id, username, name, avatar_url, created_at, last_login_at) on public.app_users from anon;
