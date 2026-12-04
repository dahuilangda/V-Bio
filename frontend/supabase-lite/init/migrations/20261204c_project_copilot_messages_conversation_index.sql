-- 与 init.sql 一致：按会话范围查询 copilot 消息所用的索引，已有部署缺少它。
create index if not exists idx_project_copilot_messages_conversation_scope_time
on public.project_copilot_messages ((metadata->>'conversation_scope'), context_type, project_id, project_task_id, created_at desc);

notify pgrst, 'reload schema';
