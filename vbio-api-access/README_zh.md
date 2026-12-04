# V-Bio API Access 技能

[English](README.md)

一个客户端和一份 `SKILL.md`，供 AI 助手通过 API Access 网关准备、提交和跟踪 V-Bio 任务，并以 `.vbio` 工作区归档在 V-Bio 部署之间迁移任务。

## 概述

客户端是一个 Python 脚本。它在本地校验任务清单，发送到网关，并在工作目录中保存每个任务的记录。`SKILL.md` 告诉助手何时以及如何调用客户端。

| 工作流 | 提交 | 跟踪 | 下载 |
| --- | --- | --- | --- |
| 结构预测 | 支持 | 支持 | `.zip` 或 `.vbio` |
| 虚拟筛选 | 支持 | 支持 | `.zip` 或 `.vbio`，排名为 JSON |
| 分子对接 | 支持 | 支持 | `.zip` 或 `.vbio` |
| 多肽设计、先导优化 | 仅网页 | 支持 | `.zip` 或 `.vbio` |

任何工作流都可以从 `.vbio` 归档导入到项目中。

## 环境要求

- 运行助手的机器上有 Python 3.8 或更高版本。客户端只使用标准库。
- `PATH` 中有 curl。
- 能访问网关。
- 一个具有提交权限的项目 token。在 V-Bio 的 **API → Token Registry** 中创建。

![Token Registry](assets/token-registry.png)

## 安装

把 [`vbio/`](vbio/) 复制到助手的技能目录。

| 助手 | 项目级 | 用户级 |
| --- | --- | --- |
| Codex | `.agents/skills/vbio/` | `~/.agents/skills/vbio/` |
| Claude Code | `.claude/skills/vbio/` | `~/.claude/skills/vbio/` |
| WorkBuddy | `.workbuddy/skills/vbio/` | `~/.workbuddy/skills/vbio/` |

然后在助手的技能列表中选择 `vbio`。

## 配置

在 V-Bio 中打开 **API → Command Builder → Environment**，获取网关地址和项目 ID。

```sh
export VBIO_API_BASE='https://<host>/vbio-api'
export VBIO_PROJECT_ID='<project uuid>'
read -rsp 'V-Bio token: ' VBIO_API_TOKEN
export VBIO_API_TOKEN
```

![Command Builder 环境](assets/command-builder.png)

从同一个终端启动助手，使它继承这些变量。一个 token 绑定一个项目。切换到另一个项目时，使用另一套环境变量，或通过 `--connection-stdin` 以 JSON 形式从标准输入传入连接信息。详见[连接配置](vbio/references/connection.md)。

## 使用

在需要保存任务记录的工作目录中运行客户端。

```sh
python3 <skill>/scripts/vbio.py project
python3 <skill>/scripts/vbio.py submit job.json --dry-run
python3 <skill>/scripts/vbio.py submit job.json --approved-preview <preview_id>
python3 <skill>/scripts/vbio.py wait <task_id> --format vbio
python3 <skill>/scripts/vbio.py import task.vbio
```

| 命令 | 用途 |
| --- | --- |
| `project` | 检查项目、项目工作流以及 token 的提交权限。 |
| `capabilities` | 列出每个引擎的功能和约束。 |
| `residues` | 把 SMILES 转换成指定引擎的残基定义。 |
| `submit` | 用 `--dry-run` 离线校验清单，或发送清单。 |
| `tasks` | 列出当前工作目录中保存的任务记录。可离线使用。 |
| `status` | 从网关读取一个或多个任务的状态。 |
| `wait` | 轮询一个任务直到结束，并下载其归档。 |
| `results` | 下载结果归档。`--format zip` 为引擎输出，`--format vbio` 为工作区。 |
| `workspace` | 以 `.vbio` 工作区形式下载任务。等同于 `results --format vbio`。 |
| `import` | 把 `.vbio` 工作区上传到已配置的项目。 |
| `cancel`、`delete` | 停止运行中的任务，或删除已结束的任务及其结果。都需要 `--yes`。 |
| `metrics` | 读取已完成预测的摘要指标。 |
| `screening` | 读取虚拟筛选任务的化合物排名。 |
| `stats` | 汇总当前工作目录中记录的任务。 |

退出码：`0` 成功，`1` 出错，`3` 任务以 `FAILURE` 或 `REVOKED` 结束，`4` 等待时限已到，`64` 用法错误，`130` 被中断。

## 工作原理

**清单。** 一个包含 `workflow`、`fields` 和 `files` 的 JSON 对象。客户端在发起任何网络请求之前，按工作流允许的键对其进行检查。见[输入映射](vbio/references/command-builder.md)。

**审批。** `submit --dry-run` 输出一个 `preview_id`，它由清单、文件的校验和以及连接信息推导得出。`--approved-preview <id>` 只在该 ID 仍然匹配时才发送请求，因此已变更的输入无法复用先前的批准。

**任务记录。** 工作目录中的 `.vbio/tasks.sqlite3` 保存任务 ID、名称、最后观察到的状态和下载路径，以网关、项目和任务 ID 为键。它不保存 token。

**归档。** `.zip` 是引擎的原始输出。`.vbio` 归档还包含输入、设置和结果指标，`import` 会在具有相同工作流的项目中把它重建为一个新任务。

## 目录结构

```
vbio/
  SKILL.md          给助手的说明
  scripts/vbio.py   客户端：清单、提交、任务记录
  scripts/task_history.py  本地任务记录
  references/       能力说明、示例、接口参考、输入契约
assets/              Command Builder 与 Token Registry 的截图
tests/test_cli.py    针对本地模拟网关的客户端测试
```

## 开发

在仓库根目录运行测试。测试会启动一个本地模拟网关，不需要网络。

```sh
python3 -m unittest discover -s vbio-api-access/tests
```
