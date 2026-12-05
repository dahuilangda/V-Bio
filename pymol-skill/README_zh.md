# PyMOL 技能

[English](README.md)

一个供 AI 助手使用的技能：助手通过常驻的本地会话替用户操作 PyMOL。用户用自然语言说出需求，助手加载结构、查看内容、选择、上色、标注，测量接触、口袋、界面和表面积，叠合模型，应用出版级样式并渲染图片，每一步都是一条命令。

## 环境要求

- 运行助手的机器上有 Python 3.9 或更高版本。
- 有 conda 或 mamba，用于安装 PyMOL。
- 助手执行的命令可以连接 127.0.0.1。
- Codex、Claude Code、WorkBuddy 或其他能读取 `SKILL.md` 的助手。

## 安装

把 `pymol/` 复制到助手的技能目录。

| 助手 | 项目级 | 用户级 |
| --- | --- | --- |
| Codex | `.agents/skills/pymol/` | `~/.agents/skills/pymol/` |
| Claude Code | `.claude/skills/pymol/` | `~/.claude/skills/pymol/` |
| WorkBuddy | `.workbuddy/skills/pymol/` | `~/.workbuddy/skills/pymol/` |

安装 PyMOL 并确认技能能找到它：

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
python3 pymol/scripts/pymol_ctl.py doctor
```

`doctor` 打印 PyMOL 版本，检查客户端能否连接回环地址；无头会话能启动时退出码为 0。

## 使用

```bash
python3 pymol/scripts/pymol_ctl.py start
python3 pymol/scripts/pymol_ctl.py load model.cif --name complex
python3 pymol/scripts/pymol_ctl.py inspect
python3 pymol/scripts/pymol_ctl.py pocket "complex and resn BEN" --select pocket
python3 pymol/scripts/pymol_ctl.py style pocket complex --cavity
python3 pymol/scripts/pymol_ctl.py render draft.png --draft
python3 pymol/scripts/pymol_ctl.py stop
```

| 分组 | 命令 |
| --- | --- |
| 会话 | `doctor`、`start`、`stop`、`status`、`connect`、`history` |
| 数据 | `load` 加载结构、结果 ZIP、`.vbio` 工作区、地图、会话文件或 PDB 条目；`save`；`inspect`；`sequence` |
| 选择与对象 | `select`、`atoms`、`object`、`states` |
| 编辑 | `edit` 处理氢原子、水、链名、残基编号、二级结构 |
| 视图 | `show`、`hide`、`color`、`spectrum`、`label`、`set`、`get`、`unset`、`setting` |
| 样式 | `style` 的 studio、complex、pocket、plddt、peptide、surface、silhouette、align |
| 分析 | `measure`、`contacts`、`pocket`、`interface`、`sasa`、`align` |
| 图与场 | `map`、`electrostatics`、`symmetry` |
| 成图 | `camera`、`scene`、`render`、`movie` |
| 原生命令 | `cmd`、`py` |

每条命令输出 JSON。退出码 `0` 表示成功，`1` 表示出错并在标准错误中给出诊断，`2` 表示用法错误。`--help` 列出每条命令的选项。标注为只读的命令不改动任何内容。

## 目录结构

```
pymol/
  SKILL.md                 给助手的操作说明
  scripts/pymol_ctl.py     客户端：会话管理与各命令
  scripts/pymol_server.py  服务端：运行在 PyMOL 环境中
  scripts/pymol_ops/       操作层，按分组一模块，附注册表
  references/              选择、视图、分析、成图、色板、工作流、排错
tests/                     单元测试与真实 PyMOL 下的集成测试
```

客户端只依赖 Python 标准库，未安装 PyMOL 也能运行。`start` 负责定位 PyMOL 环境并在其中启动服务端。

## 开发

```bash
python3 -m unittest discover -s pymol-skill/tests
```

单元测试不需要 PyMOL。设置 `PYMOL_SKILL_TEST_PYTHON` 指向 PyMOL 环境的 Python 后，会额外运行集成测试：启动无头会话并逐条执行所有命令。

```bash
PYMOL_SKILL_TEST_PYTHON=~/miniforge3/envs/pymol/bin/python \
  python3 -m unittest discover -s pymol-skill/tests
```

其中一项集成测试从 RCSB 拉取结构，没有网络时跳过。

PyMOL 是 Schrödinger, LLC 的商标。
