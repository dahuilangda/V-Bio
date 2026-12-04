# 环境变量

## 标准配置文件（推荐）

部署配置统一写在 `configs/vbio.toml`（不入 git），模板与全部键目录见
`configs/vbio.example.toml`。`backend/run.sh` / `frontend/run.sh` 启动时
自动加载：容器栈经 `deploy/docker/.vbio.generated.env` 注入，前端裸进程
导出为进程环境。优先级：真实环境变量 > vbio.toml > 栈 env 接线值 > 代码默认值。

```bash
cp configs/vbio.example.toml configs/vbio.toml   # 初始化
python3 configs/load_vbio_config.py --check      # 校验键名
```

契约测试保证代码新读的配置键一定登记在模板里；下文的零散变量说明仍有效，
但推荐统一在 vbio.toml 中维护。

## 后端与 worker

| 变量 | 用途 |
| --- | --- |
| `VBIO_API_TOKEN` | 运行时 API 令牌。中心 API 校验，管理网关与 worker 调用时出示。只放在服务端，不发给浏览器。 |
| `REDIS_URL` | Redis 地址，例如 `redis://<HOST_IP>:6379/0`。 |
| `CENTRAL_API_URL` | 中央 API 地址，例如 `http://<HOST_IP>:5000`。 |
| `GPU_WORKER_CAPABILITIES` | GPU worker 服务列表，例如 `boltz2,alphafold3,protenix,nesso`。 |
| `CPU_WORKER_CAPABILITIES` | CPU worker 服务列表，例如 `lead_opt,peptide_design,export`（`export` 承接任务列表 Excel 异步导出）。 |
| `RESULTS_BASE_DIR` | 结果目录，默认 `/data/boltz_central_results`。任务结果 zip 平铺在根目录，中间结果树按 `<backend>/<task_id>/` 存放，每任务临时目录在 `_runtime_tmp/` 下。 |
| `WORKER_SHARED_TMP_ROOT` | 临时目录根，留空时用 `<RESULTS_BASE_DIR>/_runtime_tmp`；设置后所有 worker 必须共享同一路径。 |
| `RESULTS_RETENTION_DAYS` | 任务结果保留天数，默认 `90`（约 3 个月）。超过该期限的任务结果（结果 zip、中间结果树、泄漏的临时目录）会被自动删除。 |
| `RESULTS_CLEANUP_ENABLED` | 结果清理开关，默认开启（`1/true/yes/on`）。 |
| `RESULTS_CLEANUP_INTERVAL_SECONDS` | 结果清理执行间隔（秒），默认 `21600`（6 小时）；monitor 服务启动后会先执行一轮。 |
| `VBIO_ASSET_DIR` | 能力资产根目录，默认 `/data/vbio_assets`，按能力分子目录（`halo/`、`peptide_lm/`），worker 与 ESM3 服务只读挂载。 |
| `VBIO_RUNS_DIR` | 离线工具（`halo.cli`、peptide_lm 脚本）运行输出根目录，默认 `/data/vbio_runs`。 |
| `BOLTZ2SCORE_VENV_DIR` | Boltz2Score 的 Python 环境，默认 `/data/Boltz2Score/.venv`；离线 oracle 与 D 肽打分库从这里导入，不放在源码树内。 |
| `VBIO_STATE_DIR` | 服务间共享的持久运行状态根目录（ESM3 学习态 adapter），留空时用 `<RESULTS_BASE_DIR>/_runtime_state`。 |
| `VBIO_MSA_CACHE_DIR` | MSA(a3m) 序列缓存目录，默认 `/data/boltz_msa_cache`。 |
| `MSA_CACHE_RETENTION_DAYS` | MSA 缓存保留天数，默认 `90`。缓存可整体重建，超过该期限的文件由同一清理周期删除。 |

清理同时受活动任务保护：`monitor_tasks_current` 中排队/运行中的任务不会被删除。亦可手动触发：

```bash
# 仅统计可删项与预计释放空间，不删除
python -m backend.monitoring.result_cleanup --dry-run
# 实际执行
python -m backend.monitoring.result_cleanup --run
```

## 前端与 management API

配置文件：`frontend/.env`

| 变量 | 用途 |
| --- | --- |
| `VITE_API_BASE_URL` | 后端 API 地址。 |
| `VITE_SUPER_ADMIN_USERNAMES` | 超级管理员用户名，逗号分隔。 |
| `VITE_SUPER_ADMIN_EMAILS` | 超级管理员邮箱，逗号分隔。 |
| `VBIO_JWT_CLIENTS_FILE` | 外部系统接入配置文件，默认 `frontend/.run/jwt_clients.json`。 |
| `VBIO_SESSION_SECRET` | management API 会话签名密钥，只放服务端。 |
| `PGRST_JWT_SECRET` | 网关访问 PostgREST 的签名密钥，与 `frontend/supabase-lite/.env` 一致，只放服务端。浏览器经网关的 `/vbio-api/data` 以登录身份读写项目数据。 |

当前超级管理员：

```env
VITE_SUPER_ADMIN_USERNAMES=<admin-username>
VITE_SUPER_ADMIN_EMAILS=<admin@example.com>
```

## 外部系统登录

外部系统登录使用短期 JWT。接入步骤、JWT 字段和签名示例见：

```text
docs/apis/external-system-login.md
```

## 模型服务

常用模型服务变量：

| 服务 | 关键变量 |
| --- | --- |
| Boltz2 | `BOLTZ2_DOCKER_IMAGE`, `BOLTZ2_HOST_CACHE_DIR` |
| AlphaFold3 | `ALPHAFOLD3_DOCKER_IMAGE`, `ALPHAFOLD3_MODEL_DIR`, `ALPHAFOLD3_DATABASE_DIR`, `ALPHAFOLD3_JAX_CACHE_DIR` |
| ESMFold2 | `ESMFOLD2_DOCKER_IMAGE`, `ESMFOLD2_HF_CACHE_DIR` |
| Protenix | `PROTENIX_DOCKER_IMAGE`, `PROTENIX_SOURCE_DIR`, `PROTENIX_MODEL_DIR`, `PROTENIX_COMMON_CACHE_DIR`, `PROTENIX_MODULE_CACHE_DIR` |
| Nesso-1 Virtual Screening | `NESSO_DOCKER_IMAGE`, `NESSO_HOST_CACHE_DIR`, `NESSO_MODEL_REVISION` |
| ColabFold MSA | `MSA_SERVER_URL`, `COLABFOLD_JOBS_DIR` |

安装命令见：

```text
docs/deployment/model-services.md
```


## 通知 / 配额 / 镜像

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `FRONTEND_URL` | 空 | 邮件内前端深链基址 |
| `SMTP_HOST/PORT/USER/PASS/SENDER_NAME` | — | 任务完成/密码重置邮件（SMTP_SSL，465） |
| `NOTIFY_DIGEST_WINDOW_SECONDS` | 900 | 任务邮件合并窗口秒数（0=逐任务即发） |
| `TENANT_MAX_DAILY` | 50 | 每个用户每日 /predict 提交上限，经网关的请求按登录用户计，直连运行时的调用方按令牌计（<=0 禁用） |
| `PROTENIX2DOCK_AFFINITY_CKPT` | 空 | protenix2dock 任务挂载的亲和头权重 |
| `P2D_IMAGE` | vbio-protenix-v2-runtime:2.0.0 | protenix 嵌套容器镜像 tag |
