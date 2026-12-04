# V-Bio

V-Bio 是结构预测和药物发现计算任务平台，包含 Web 前端、管理 API、中心 API、调度服务和 CPU/GPU worker。

## 目录结构

```text
backend/         中心 API、调度、worker 运行时代码
frontend/        Web 前端、management API、supabase-lite
capabilities/    模型服务代码
configs/         引擎能力矩阵和配置模板
deploy/docker/   Docker Compose 和镜像配置
docs/            部署、配置、模型服务和接口文档
vbio-api-access/ 供 AI 助手使用的 API Access 技能
pymol-skill/     供 AI 助手使用的 PyMOL 操作技能
```

## 快速启动

后端和 worker 使用 Docker 部署。先按实际地址和 token 修改 `deploy/docker/*.env`，然后从仓库根目录执行：

```bash
docker compose -f deploy/docker/DOCKER_STACK_REDIS.compose.yml --env-file deploy/docker/DOCKER_STACK_REDIS.env up -d
docker compose -f deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.compose.yml --env-file deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.env up -d --build
bash backend/run.sh start all
```

前端和 management API：

```bash
bash frontend/run.sh start
```

完整步骤见 [docs/deployment/quick-start.md](docs/deployment/quick-start.md)。

## 服务管理

```bash
bash backend/run.sh status
bash backend/run.sh restart central protenix
bash frontend/run.sh restart
```

`backend/run.sh` 的目标包括 `redis`、`central`、`cpu`、`gpu` 和各个 GPU 能力 worker：`boltz2`、`boltz2score`、`affinity`、`alphafold3`、`protenix`、`nesso`、`esmfold2`、`rfd4`、`esm3`。`frontend/run.sh` 支持 `start`、`stop`、`restart`、`status` 和 `dev`。

代码改动在重启对应服务后生效。改动涉及哪些服务、env 修改后为何需要 `up -d`，见[工程规范](docs/engineering-standards.md)。

## 配置

后端配置模板是 `configs/vbio.example.toml`，由 `backend/run.sh` 加载并生成各栈的 env 文件。前端配置在 `frontend/.env`，完整键列表见 `frontend/.env.example`。关键项：

```env
VITE_API_BASE_URL=http://<HOST_IP>:5000
VITE_SUPER_ADMIN_USERNAMES=<admin-username>
VITE_SUPER_ADMIN_EMAILS=<admin@example.com>
VBIO_MONITOR_DATABASE_URL=<postgres-url>
VBIO_JWT_CLIENTS_FILE=frontend/.run/jwt_clients.json
VBIO_SESSION_SECRET=<server-session-secret>
```

超级管理员由 `VITE_SUPER_ADMIN_USERNAMES` 和 `VITE_SUPER_ADMIN_EMAILS` 指定，只有超级管理员能打开用户管理和 Integrations 页面。

管理员账号通过前端脚本创建：

```bash
cd frontend
npm run create-admin -- --username admin --password '<password>' --name 'System Admin' --email admin@example.com
```

环境变量的完整说明见 [docs/configuration/env.md](docs/configuration/env.md)。

## 验证

```bash
curl -H "X-API-Token: <TOKEN>" http://<HOST_IP>:5000/workers/capabilities
curl -H "X-API-Token: <TOKEN>" http://<HOST_IP>:5000/workers/cluster_status
```

## 测试

四套测试都从仓库根目录运行。前端测试需要先在 `frontend/` 下执行 `npm install`。

```bash
python3 -m pytest backend/tests
python3 -m pytest frontend/server/tests
cd frontend && npm run typecheck && npm test
python3 -m unittest discover -s vbio-api-access/tests
python3 -m unittest discover -s pymol-skill/tests
```

网关测试需要与服务相同的 PostgREST 环境变量，并要求设置 `VBIO_RUNTIME_API_TOKEN` 与 `PGRST_JWT_SECRET`（任意非空值即可）。PyMOL 集成测试需要设置 `PYMOL_SKILL_TEST_PYTHON`，见 [pymol-skill/README_zh.md](pymol-skill/README_zh.md#开发)。行级安全的集成测试针对真实的 PostgREST 运行，需要设置 `VBIO_TEST_POSTGREST_URL` 与 `VBIO_TEST_JWT_SECRET_FILE`，未设置时跳过。

## AI 助手技能

| 技能 | 用途 |
| --- | --- |
| [vbio-api-access](vbio-api-access/README_zh.md) | 准备、提交、跟踪 V-Bio 任务，并以 `.vbio` 工作区归档迁移任务。 |
| [pymol-skill](pymol-skill/README_zh.md) | 安装 PyMOL，并通过常驻会话加载结构、测量、叠合、出图。 |

两者都复制到助手的技能目录后使用，支持 Codex 和 Claude Code。

## 文档

- [部署：单机](docs/deployment/quick-start.md)、[多节点](docs/deployment/multi-node.md)、[模型服务](docs/deployment/model-services.md)
- [配置说明](docs/configuration/env.md)
- [工程规范](docs/engineering-standards.md)
- [多肽设计](docs/peptide-design.md)、[dock 模式](docs/docking.md)
- [worker 服务接口](docs/apis/worker-services.md)、[外部系统登录](docs/apis/external-system-login.md)
- [Docker 文件索引](deploy/docker/README.md)
