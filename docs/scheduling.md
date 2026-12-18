# 任务调度

所有计算都经 Celery 队列进入 worker，GPU 由共享池分配。排队与分卡按同一条规则：先看调度类，再看用户。

## 调度类

先后为 `high` > `design` > `prediction`。

| 类 | 来源 |
| --- | --- |
| `high` | 请求显式带 `priority=high` |
| `design` | `esm3`、`rfd4`、`peptide_design`、`lead_opt`，以及设计循环派生的候选预测、靶点预测与精修子任务 |
| `prediction` | 其余结构预测与打分 |

调度类写在消息头 `vbio_class`，用户写在 `vbio_owner`。经网关的请求以登录用户为归属，直连运行时的调用方以令牌摘要为归属。

## 排队

每次任务入队后，所在队列按（调度类，用户轮次，入队时间）重排：设计类排在预测类之前；同一类里各用户的第 1 个任务在前，再是第 2 个，依此类推。一个用户一次提交很多任务时，其他用户的任务排在他的第 2 个任务之后，不会等到最后。

## GPU 分配

等卡的任务登记调度类、用户与到队时刻。空出的卡先给类最靠前的等待方；同一类里给最久没有被服务的用户；同一用户按到队先后。取到卡即更新该用户的服务时间。

## 设计保留卡

有设计父任务在跑时，结构预测不得占用最后一张空闲卡，单卡池除外。ESM3 冷启动和 RFD4 生成因此始终有一张卡可用，不必等别人的结构预测跑完。

## ESM3 worker

ESM3 是普通的 Celery 能力 `esm3`，由 `bash backend/run.sh restart esm3` 管理，镜像首次用 `bash backend/run.sh start esm3 --build` 构建。worker 单并发，模型进程常驻并持有 GPU：两次请求之间保持热加载，只在有设计任务等卡或空闲超过 `ESM3_IDLE_RELEASE_SECONDS` 时归还。提案器的每个请求是一个 `cap.esm3` 队列上的任务，等待上限为 `ESM3_TASK_TIMEOUT_SECONDS`，超时写入取消标记。

改 `peplm/**` 后必须重启该 worker，常驻的模型进程才会加载新代码。

## 已移除的设置

| 设置 | 替代 |
| --- | --- |
| `ESM3_SERVER_URL`、`ESM3_GPU_ID`、`ESM3_TIMEOUT_SECONDS` | `ESM3_TASK_TIMEOUT_SECONDS`，HTTP 服务已由 Celery 能力取代 |
| `GPU_PRIORITY_RESERVE_ENABLED` | 调度类 |
| `BOLTZ2SCORE_VENV_DIR` | 仓库内的 `capabilities/boltz2score` 与当前解释器 |
