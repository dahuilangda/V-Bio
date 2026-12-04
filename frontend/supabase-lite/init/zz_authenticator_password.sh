# 首次初始化时为 authenticator 设定部署口令；init.sql 只负责建角色。
# 容器入口在全部 *.sql 之后执行本文件，口令来自 frontend/supabase-lite/.env。
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  --set pw="$POSTGRES_AUTHENTICATOR_PASSWORD" <<'SQL'
alter role authenticator password :'pw';
SQL
