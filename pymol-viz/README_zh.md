# PyMOL 结构可视化技能

[English](README.md)

在本地机器上安装开源 PyMOL，并直接从 PDB、mmCIF、SDF、V-Bio `.vbio` 工作区或结果 ZIP 生成符合 Nature / Science / Cell / NSMB 出版规范的高清结构图、可复现 `.pml` 脚本和可编辑 `.pse` 会话。

## 核心能力

- **环境检测与安装**：检测本地 PyMOL 及无头渲染能力，提供标准 `mamba` / `conda` 安装命令（`-c conda-forge -c schrodinger pymol-open-source`），涵盖 Linux 无头服务器、macOS Apple Silicon 与 Windows 注意事项。
- **结构自动解析**：作图前自动识别链类型（蛋白、多肽、核酸、配体）、金属离子、非天然残基、pLDDT 标度（自动区分 `0–1` 与 `0–100`）以及 `.vbio` 清单和内嵌模板。
- **7 种顶刊预设视图**：`complex`（复合体全景）、`pocket`（口袋与氢键特写）、`plddt`（四档置信度着色）、`peptide`（多肽/环肽与非天然残基高亮）、`align`（结构叠加与 RMSD，支持自动对比 `.vbio` 模板）、`surface`（高精表面）、`silhouette`（扁平插画风）。
- **5 套顶刊低饱和色板**：`nature`、`cell`、`science`、`okabe-ito`（色盲友好）、`monochrome`（单色焦点法）。
- **三件套交付**：每次渲染同时生成高分辨率 ray-traced `.png`（支持单栏/双栏 300 DPI 尺寸与透明背景）、完整 `.pml` 复现脚本和 `.pse` 会话文件。

## 安装技能

将完整的 [`pymol/`](pymol/) 目录复制到本地助手的技能目录：

- **Codex**：`.agents/skills/pymol/`（项目级）或 `~/.agents/skills/pymol/`（全局）
- **Claude Code**：`.claude/skills/pymol/`（项目级）或 `~/.claude/skills/pymol/`（全局）
- **WorkBuddy**：工作区或用户技能目录下的 `pymol/`

## 安装 PyMOL

```bash
mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
# 或使用 conda
conda create -n pymol -c conda-forge -c schrodinger pymol-open-source -y
```

验证无头渲染：

```bash
conda run -n pymol pymol -cq -d "print('PyMOL OK')"
```

## 快速示例

```bash
python3 pymol/scripts/pymol_fig.py doctor
python3 pymol/scripts/pymol_fig.py inspect vbio-results/vbio-task.vbio
python3 pymol/scripts/pymol_fig.py render vbio-results/vbio-task.vbio \
  --preset pocket --palette nature --layout single --cavity --transparent \
  --out figures/fig1_pocket
```

## 运行测试

```bash
python3 -m unittest discover -s pymol-viz/tests
```
