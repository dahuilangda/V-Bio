# V-Bio 前端

前端目录包含 Web UI、management API 和本地 Postgres/PostgREST（supabase-lite）。命令默认在仓库根目录执行。

## 安装

```bash
python3 -m venv venv
source ./venv/bin/activate
pip install -U pip
pip install -r requirements.txt

(cd frontend && npm install)
cp frontend/.env.example frontend/.env
```

## 必填配置

修改 `frontend/.env`：

```env
VITE_API_BASE_URL=http://<HOST_IP>:5000
VITE_SUPER_ADMIN_USERNAMES=<admin-username>
VITE_SUPER_ADMIN_EMAILS=<admin@example.com>
VBIO_JWT_CLIENTS_FILE=frontend/.run/jwt_clients.json
VBIO_SESSION_SECRET=<server-session-secret>
```

## 启动

```bash
bash frontend/run.sh start
```

常用命令：

```bash
bash frontend/run.sh status
bash frontend/run.sh stop
bash frontend/run.sh dev
```

## 数据库升级

`frontend/supabase-lite/init/init.sql` 是全新安装的完整结构。`init/migrations/` 下的迁移由 `run.sh start` 和 `run.sh restart` 按文件名顺序自动执行，并按内容校验和登记在 `vbio_schema_migrations`：已登记的文件不能再修改，结构变更一律新增文件。

回滚脚本放在 `rollbacks/`，需要时手工执行：

```bash
docker exec -i frontend2_supabase_db psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -f - < frontend/supabase-lite/rollbacks/<file>.sql
```

PostgREST 只监听回环地址，浏览器经 `/vbio-api/data` 以登录身份访问数据。

### 数据库口令

`frontend/supabase-lite/.env` 的 `POSTGRES_PASSWORD`、`POSTGRES_AUTHENTICATOR_PASSWORD` 在全新安装时由 `init/` 写入数据库；`PGRST_JWT_SECRET` 与 `frontend/.env` 一致。已有部署更换口令：

```bash
docker exec -i frontend2_supabase_db psql -U postgres -d postgres -v ON_ERROR_STOP=1 <<'SQL'
alter role postgres password '<POSTGRES_PASSWORD>';
alter role authenticator password '<POSTGRES_AUTHENTICATOR_PASSWORD>';
SQL
```

随后更新 `frontend/.env` 与 `deploy/docker/DOCKER_STACK_CENTRAL*.env` 里连接串的口令，执行 `bash frontend/run.sh restart` 与 `bash backend/run.sh start central`。

## 开发

在 `frontend/` 下执行：

```bash
npm run typecheck
npm test
npm run build
```

默认地址：

```text
Web: http://127.0.0.1:5173
Management API: http://127.0.0.1:5055/vbio-api
```

## 管理员

创建或升级管理员，在 `frontend/` 下执行：

```bash
npm run create-admin -- --username admin --password 'YourPassword' --name 'System Admin' --email admin@example.com
```

用户 CLI：

```bash
npm run users -- list
npm run users -- delete --username alice
npm run users -- set-password --username admin --password 'NewPassword123'
npm run users -- set-admin --username alice --value true
```

超级管理员由 `VITE_SUPER_ADMIN_USERNAMES` 和 `VITE_SUPER_ADMIN_EMAILS` 指定。只有超级管理员能打开用户管理和 Integrations 页面。

## 外部系统登录

超级管理员在 Integrations 页面创建接入方。对接方后端签发短期 JWT 后跳转：

```text
/auth/jwt?token=<JWT>&next=/projects
```

对接文档：`docs/apis/external-system-login.md`。

## API Token 调用

Web 登录后，在项目任务页创建项目 token：

```bash
export VBIO_API_BASE="http://127.0.0.1:5055/vbio-api"
export VBIO_API_TOKEN="<PROJECT_TOKEN>"
export VBIO_PROJECT_ID="<PROJECT_UUID>"

curl -X POST "${VBIO_API_BASE}/predict"   -H "X-API-Token: ${VBIO_API_TOKEN}"   -F "project_id=${VBIO_PROJECT_ID}"   -F "yaml_file=@./config.yaml"   -F "backend=boltz"
```
