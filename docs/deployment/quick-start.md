# 单机部署

目标：在一台机器上启动 Redis、中央 API、GPU worker、CPU worker、前端和 management API。

## 1. 准备 env

```bash
cd /data/V-Bio
cp deploy/docker/DOCKER_STACK_REDIS.env.example deploy/docker/DOCKER_STACK_REDIS.env
cp deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.env.example deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.env
cp deploy/docker/DOCKER_STACK_WORKER_GPU.env.example deploy/docker/DOCKER_STACK_WORKER_GPU.env
cp deploy/docker/DOCKER_STACK_WORKER_CPU.env.example deploy/docker/DOCKER_STACK_WORKER_CPU.env
cp frontend/.env.example frontend/.env
cp frontend/supabase-lite/.env.example frontend/supabase-lite/.env
```

至少修改：

```text
deploy/docker/DOCKER_STACK_REDIS.env: REDIS_PASSWORD
frontend/supabase-lite/.env: POSTGRES_PASSWORD, POSTGRES_AUTHENTICATOR_PASSWORD, PGRST_JWT_SECRET
deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.env: VBIO_API_TOKEN, REDIS_URL, VBIO_MONITOR_DATABASE_URL, VBIO_MONITOR_MIGRATION_DATABASE_URL
（REDIS_URL 的口令与 DOCKER_STACK_REDIS.env 的 REDIS_PASSWORD 一致，各 worker 栈同理）
deploy/docker/DOCKER_STACK_WORKER_GPU.env: VBIO_API_TOKEN, REDIS_URL, CENTRAL_API_URL, GPU_WORKER_CAPABILITIES
deploy/docker/DOCKER_STACK_WORKER_CPU.env: VBIO_API_TOKEN, REDIS_URL, CENTRAL_API_URL, CPU_WORKER_CAPABILITIES
frontend/.env: VITE_API_BASE_URL, VITE_SUPER_ADMIN_USERNAMES, VITE_SUPER_ADMIN_EMAILS, VBIO_SESSION_SECRET, VBIO_MONITOR_DATABASE_URL, VBIO_MONITOR_MIGRATION_DATABASE_URL
```

数据库口令在 `frontend/supabase-lite/.env` 生成一次，各处连接串填写相同的值；`PGRST_JWT_SECRET` 与 `frontend/.env` 一致。

地址示例：

```env
REDIS_URL=redis://<HOST_IP>:6379/0
CENTRAL_API_URL=http://<HOST_IP>:5000
VITE_API_BASE_URL=http://<HOST_IP>:5000
```

## 2. 启动后端

```bash
docker compose -f deploy/docker/DOCKER_STACK_REDIS.compose.yml   --env-file deploy/docker/DOCKER_STACK_REDIS.env up -d

docker compose -f deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.compose.yml   --env-file deploy/docker/DOCKER_STACK_CENTRAL_DECOUPLED.env up -d --build

docker compose -f deploy/docker/DOCKER_STACK_WORKER_GPU.compose.yml   --env-file deploy/docker/DOCKER_STACK_WORKER_GPU.env up -d --build

docker compose -f deploy/docker/DOCKER_STACK_WORKER_CPU.compose.yml   --env-file deploy/docker/DOCKER_STACK_WORKER_CPU.env up -d --build
```

模型服务的镜像、权重和数据目录见 `docs/deployment/model-services.md`。

## 3. 启动前端

```bash
cd /data/V-Bio/frontend/supabase-lite
docker compose up -d

cd /data/V-Bio
bash frontend/run.sh start
```

## 4. 验证

```bash
curl -H "X-API-Token: <VBIO_API_TOKEN>" http://<HOST_IP>:5000/workers/capabilities
curl -H "X-API-Token: <VBIO_API_TOKEN>" http://<HOST_IP>:5000/workers/cluster_status
```

前端默认地址：`http://127.0.0.1:5173`。
