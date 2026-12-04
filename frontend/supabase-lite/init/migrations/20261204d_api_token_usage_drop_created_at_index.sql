-- 用量列表总是按令牌过滤。令牌用量集中成段，停用后的令牌沿单列时间索引要扫过十几万行才凑满一页；
-- 去掉它之后优化器使用 (token_id, created_at) 索引直接定位。
drop index if exists public.idx_api_token_usage_created_at;
