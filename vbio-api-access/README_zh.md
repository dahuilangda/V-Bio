# V-Bio API Access 与 PyMOL 技能

[English](README.md)

用 `vbio` 管理 V-Bio 任务和下载结果，用 `pymol` 查看、测量和绘制结构。两者可独立安装。

## 安装

根据助手和使用范围选定 [`vbio/`](vbio/) 和 [`pymol/`](pymol/) 的安装目录。

| 助手 | 项目级 | 用户级 |
| --- | --- | --- |
| Codex | `.agents/skills/vbio/`、`.agents/skills/pymol/` | `~/.agents/skills/vbio/`、`~/.agents/skills/pymol/` |
| Claude Code | `.claude/skills/vbio/`、`.claude/skills/pymol/` | `~/.claude/skills/vbio/`、`~/.claude/skills/pymol/` |
| WorkBuddy | `.workbuddy/skills/vbio/`、`.workbuddy/skills/pymol/` | `~/.workbuddy/skills/vbio/`、`~/.workbuddy/skills/pymol/` |
| ZCode | `.zcode/skills/` 或 `.agents/skills/` | `~/.zcode/skills/` 或 `~/.agents/skills/` |

### 从 Git 安装和更新

在运行助手的机器上执行。以下示例适用于 macOS 和 Linux。已有手动安装时，先检查上表中的目录和 `~/.codex/skills/`，保留本地修改并移走同名旧目录。多个入口可链接到同一份源码。

```sh
source_dir="$HOME/.local/share/vbio/source"
skills="$HOME/.agents/skills"
mkdir -p "$skills" "$(dirname "$source_dir")" &&
  git clone --depth 1 --sparse https://github.com/dahuilangda/V-Bio.git "$source_dir" &&
  git -C "$source_dir" sparse-checkout set vbio-api-access &&
  ln -s "$source_dir/vbio-api-access/vbio" "$source_dir/vbio-api-access/pymol" "$skills/"
```

以后只需更新一次，两个技能都会同步。

```sh
git -C "$HOME/.local/share/vbio/source" pull --ff-only
```

使用 ZIP 时，将解压后的技能目录直接放入上表中的位置。升级时整目录替换，避免混入旧文件。重新加载助手的技能列表，检查已安装的入口。

```sh
python3 "$HOME/.agents/skills/vbio/scripts/vbio.py" --help
python3 "$HOME/.agents/skills/pymol/scripts/pymol_ctl.py" doctor
```

`vbio` 可单独使用。结构可视化需要[安装 PyMOL](#安装-pymol)，相互作用分类还需要 [PLIP](pymol/references/troubleshooting.md#optional-plip-installation)。更新技能后，已打开的 PyMOL 会话继续使用原来的代码。保存工作后再开启新会话。

## API Access 技能

客户端是一个 Python 脚本。它在本地校验任务清单，发送到网关，并在工作目录中保存每个任务的记录。`SKILL.md` 告诉助手何时以及如何调用客户端。

| 工作流 | 提交 | 跟踪 | 下载 |
| --- | --- | --- | --- |
| 结构预测 | 支持 | 支持 | `.zip` 或 `.vbio` |
| 虚拟筛选 | 支持 | 支持 | `.zip` 或 `.vbio`，排名为 JSON |
| 分子对接 | 支持 | 支持 | `.zip` 或 `.vbio` |
| 多肽设计 | 支持，[ESM3 或 RFD4](vbio/references/peptide-design.md) | 支持 | `.zip` 或 `.vbio` |
| 先导优化 | 仅网页 | 支持 | `.zip` 或 `.vbio` |

任何工作流都可以从 `.vbio` 归档导入到项目中。

### 环境要求

- 运行助手的机器上有 Python 3.8 或更高版本。客户端只使用标准库。
- `PATH` 中有 curl。
- 能访问网关。
- 一个具有提交权限的项目 token。在 V-Bio 的 **API → Token Registry** 中创建。

![Token Registry](assets/token-registry.png)

### 配置

在 **API → Command Builder → Environment** 获取网关地址和项目 ID。需要保存连接时，在本人终端运行以下命令，按提示输入三项配置。令牌输入时隐藏，连接保存在仅用户可读的 `~/.vbio/connection.json`。

![Command Builder 环境](assets/command-builder.png)

```sh
python3 "$HOME/.agents/skills/vbio/scripts/vbio.py" connection save
```

也可使用环境变量或 `--connection-stdin`。切换项目时请检查[配置来源与优先级](vbio/references/connection.md)。

### 使用

在项目工作目录中操作。`--dry-run` 离线校验清单，`project` 查询已配置的项目。

```sh
client="$HOME/.agents/skills/vbio/scripts/vbio.py"
python3 "$client" submit job.json --dry-run
python3 "$client" project
```

确认清单和项目后，用 `submit job.json --approved-preview <preview_id>` 提交选中的版本。收到任务 ID 后，用 `wait <task_id> --format vbio` 等待并下载工作区。

| 命令 | 用途 |
| --- | --- |
| `connection` | 为当前用户保存（`save`）或清除（`clear`）连接设置。 |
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

### 工作原理

**清单。** 一个包含 `workflow`、`fields` 和 `files` 的 JSON 对象。客户端在发起任何网络请求之前，按工作流允许的键对其进行检查。见[输入映射](vbio/references/command-builder.md)。

**审批。** `submit --dry-run` 输出一个 `preview_id`，它由清单、文件的校验和以及连接信息推导得出。`--approved-preview <id>` 只在该 ID 仍然匹配时才发送请求，因此已变更的输入无法复用先前的批准。

**任务记录。** 工作目录中的 `.vbio/tasks.sqlite3` 保存任务 ID、名称、最后观察到的状态和下载路径，以网关、项目和任务 ID 为键。它不保存 token。

**归档。** `.zip` 是引擎的原始输出。`.vbio` 归档还包含输入、设置和结果指标，`import` 会在具有相同工作流的项目中把它重建为一个新任务。

## PyMOL 技能

### 安装 PyMOL

客户端需要 Python 3.9 或以上版本，并能访问本机回环地址。先运行上方的 `doctor`。如果 `runtime_ok` 为 `true`，可直接使用已有环境。否则可用 mamba 或 conda 安装。

```sh
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 "$HOME/.agents/skills/pymol/scripts/pymol_ctl.py" doctor
```

### 使用

保持同一工作目录。桌面环境下，`start` 打开或复用窗口。服务器没有桌面时，按需使用[无窗口模式](pymol/references/troubleshooting.md#headless-installation)。用 `start --headless` 替换下方的 `start`。

```sh
viewer="$HOME/.agents/skills/pymol/scripts/pymol_ctl.py"
python3 "$viewer" start
python3 "$viewer" load model.cif --name pred
python3 "$viewer" inspect pred
```

`load` 也支持结果 ZIP 和 `.vbio` 文件。用 `--keep-view` 保留角度，`render` 导出当前视图，`stop` 关闭会话。

按需选择视图。仅换配色会保留当前视角。残基编号默认关闭，添加后可在对象列表中单独隐藏或删除。需要识别相互作用类型时，可[单独安装 PLIP](pymol/references/troubleshooting.md#optional-plip-installation)。`plip` 在本地分析，仅在指定 `--show` 时绘制虚线。

| 分组 | 命令 |
| --- | --- |
| 会话 | `doctor`、`start`、`stop`、`status`、`connect`、`history` |
| 数据 | `load` 加载结构、结果 ZIP、`.vbio` 工作区、地图、会话文件或 PDB 条目；`save`；`inspect`；`sequence` |
| 选择与对象 | `select`、`atoms`、`object`、`states` |
| 编辑 | `edit` 处理氢原子、水、链名、残基编号、二级结构 |
| 视图 | `show`、`hide`、`color`、`spectrum`、`label`、`set`、`get`、`unset`、`setting` |
| 样式 | `style` 的 studio、complex、pocket、interface、confidence、surface、align，系列有 `atlas`、`journal`、`slides`、`mono` |
| 分析 | `measure`、`contacts`、`plip`、`pocket`、`interface`、`sasa`、`align` |
| 图与场 | `map`、`electrostatics`、`symmetry` |
| 成图 | `camera`、`scene`、`render`、`movie` |
| 原生命令 | `cmd`、`py` |

每条命令输出 JSON。退出码 `0` 表示成功，`1` 表示出错并在标准错误中给出诊断，`2` 表示用法错误。`--help` 列出每条命令的选项。标注为只读的命令不改动任何内容。

## 目录结构

```
vbio/
  SKILL.md                 给助手的说明
  scripts/vbio.py          客户端：清单、提交、任务记录
  scripts/task_history.py  本地任务记录
  references/              能力说明、多肽设计、示例、接口参考、输入契约、连接配置
pymol/
  SKILL.md                 给助手的操作说明
  scripts/pymol_ctl.py     客户端：会话管理与各命令
  scripts/pymol_server.py  服务端：运行在 PyMOL 环境中
  scripts/pymol_ops/       操作层，按分组一模块，附注册表
  references/              选择、视图、分析、成图、色板、工作流、排错
assets/                   Command Builder 与 Token Registry 的截图
tests/                    两个技能的单元测试，以及真实 PyMOL 下的集成测试
```

`pymol` 的客户端只依赖 Python 标准库，未安装 PyMOL 也能运行。`start` 负责定位 PyMOL 环境并在其中启动服务端。

## 开发

在仓库根目录运行测试。`test_cli.py` 针对本地模拟网关，不需要网络；`pymol` 的单元测试不需要 PyMOL。设置 `PYMOL_SKILL_TEST_PYTHON` 指向 PyMOL 环境的 Python 后，会额外运行集成测试：启动无头会话并逐条执行所有命令。

```bash
python3 -m unittest discover -s vbio-api-access/tests
```

```bash
PYMOL_SKILL_TEST_PYTHON=~/miniforge3/envs/pymol/bin/python \
  python3 -m unittest discover -s vbio-api-access/tests
```

其中一项集成测试从 RCSB 拉取结构，没有网络时跳过。

PyMOL 是 Schrödinger, LLC 的商标。
