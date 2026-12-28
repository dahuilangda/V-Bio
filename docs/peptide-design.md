# 多肽设计（L/D）机制与验收

## 流程

D 肽设计使用 ESM3 和 Protenix2Dock。上传原始 L 受体，按 `peptideDockingMode` 选择受体处理方式。

| 模式 | Pairformer | 扩散 |
| --- | --- | --- |
| `fixed`（默认） | 联合处理两条链 | 固定镜像 D 受体 |
| `d_target_template` | 每层回填 D 受体内部的成对特征 | 固定镜像 D 受体 |
| `induced_fit` | 使用原始 L 受体模板 | 固定主链与 Cβ，允许邻近侧链转动 |

两个模板模式都在每轮循环中加入受体几何。模板不含肽或连接体。在 `d_target_template` 中，
第一轮模板和 MSA 处理后的受体子矩阵作为参考输入。每层用相同权重分别更新参考和完整复合物，
在单残基注意力前回填同一层的受体子矩阵。两个方向的跨链特征、肽内部特征和两条链的单残基特征共同更新。
扩散时，去噪器接收整体旋转后的复合物。预测结果先逆旋转回输入坐标系，再按原子掩码恢复受体坐标。

未上传肽姿态时，肽从噪声开始采样。初始肽坐标与对应掩码均清零。用户可指定受体口袋。未指定时搜索整个受体。
在 `d_target_template` 中，当去噪器预测的受体与输入受体手性相反时，根据两者的代表原子估计坐标变换。
用变换后的肽代表点拟合整条肽的旋转和平移，保持肽的手性与内部距离。上传同坐标系的初始肽结构时走局部精修，跳过这项校正。
两种镜像模式在 D 受体与 L 肽的坐标系下运行，输出时整体翻回。诱导契合模式直接使用 L 受体和 D 肽。

`d_target_template` 在未指定口袋和肽姿态、自由链有 8–40 个代表原子时，用最后一轮 Pairformer 的双向跨链特征引导对接。
距离分布中，8 Å 内的概率 `p > 0.5` 且两侧各覆盖至少 3 个不同代表原子时，取每对距离的中位数为软上限。
对超出上限的部分，按 `σ² / (σ² + σ_data²)` 缩短距离，再以 `2p − 1` 为权重拟合肽的整体旋转和平移。
随着噪声降低，引导减弱。扩散中的带噪坐标可移动，每步在去噪后的结构上恢复受体坐标。候选排序规则不变。

输入时检查 D 受体的 Cα 和异亮氨酸、苏氨酸的 Cβ 手性。输出时在推理坐标系内逐原子核对受体，无需拟合或平移。
排序前剔除肽手性异常、受体漂移或违反采样距离约束的结构。受体偏移和距离越界容差均为 0.01 Å。
距离检查覆盖键长、键角所对的原子间距和非键合原子间距，沿用采样时声明的共价关系。

- **坐标对齐**。导出时用受体 Cα 做刚体配准，同一变换作用于整个复合物。评估对接姿态时只拟合受体。
- **双环化学**：构象自带闭环 linker；staged 先做 CCD 键长弛豫，扩散中
  键走 TFG x0 软约束 + 精修后 `dpeptide_linker_bond_report` 硬门（键长超标即拒）。
- **原子对齐按链内序数**（不按晶体编号），源结构缺失的原子用 CCD 参考
  几何重建；未知原子不 pin。
- **手性守卫**每步重建翻转/拉伸的 CB（设计空间蛋白残基为 L）。
- **口袋编号**：前端/API 的作者编号在上传结构上翻译为序列位置；模板
  上传管线保留作者编号原件（`author_pdb`）用于翻译。

## MSA

受体 MSA 由 colabfold server（MMseqs2 API）提供，缓存于
`/data/boltz_msa_cache`；设计肽查 MSA（env/uniref 分层，超时 1800s 硬失败）。
当前 server 部署按 tier 搜索：env=UniRef30+宏基因组，uniref=仅 UniRef30（缓存键带 tier 后缀）；同一复合物用含 MGYP
宏基因组的全库 MSA 打分时 ipTM 高约 0.25（0.70 vs 0.95，paired 块无
影响）——绝对置信度刻度受 MSA 库内容影响，候选间相对排序不受影响。

## 界面指标（链对限定）

界面置信度按用户声明的链对计算，不用全链平均：

- `--interface_chains 'A,B'`：Dtarget↔L肽（默认，linker 排除——它的
  链对 iptm 会拖低全局值）；
- `pair_iptm` = 跨组最弱链对（引擎 chain-pair 矩阵）；
- `ligand_plddt` = 肽/配体链自身 plddt（全局 plddt 被受体稀释）；
- ipSAE 对声明配体链计算。

## 前端 / API 参数

`POST /predict`（`workflow=peptide_design`，`backend=protenix2dock`）的
`peptide_design_options`（前端项目页肽设计面板同名透传）：

| 参数 | 含义 |
| --- | --- |
| `peptideChirality` | `l` / `d`（`d` 走镜像路径） |
| `peptideDesignMode` | `linear` / `cyclic` / `bicyclic` |
| `peptidePocketResidues` | 口袋残基（如 `A:54,A:61,...`；不填为全局） |
| `peptideLengthMin/Max` | 长度窗口 |
| `peptideResiduePool` | 氨基酸池，含 NCAA（`{"kind":"preset","code":"NLE"}`） |
| `peptideNonNaturalMin/Max` | NCAA 数量窗口 |
| `peptideBicyclicLinkerCcd` | 双环 linker（默认 SEZ） |
| `peptidePopulationSize` / `peptideIterations` | 种群 / 代数 |
| `peptideOralDelivery` | `true` 时按渗透性模式设计，见下节 |
| `peptideSolubility` | 启用溶解度排序 |

## 设计目标

ESM3 的环肽与双环肽可分别启用 **Permeability** 和 **Solubility**，也可同时启用。仅勾选溶解度时沿用常规序列规则。两项都关闭时沿用普通设计排序。

固定修饰区的 **+ Custom residue** 将新结构固定到首个可用位点。也可先选位点，在残基菜单中选择 **Create custom residue…**。固定结构随任务保存，只有在残基库中另行勾选后才会用于自由位点采样。

### 渗透性设计模式

勾选 **Permeability** 后，平台参考 [Bhardwaj 等（Cell 2022）](https://pmc.ncbi.nlm.nih.gov/articles/PMC9490236/) 的跨膜设计判据筛选候选。参数集中在 `backend/runtime/peptide_oral.py`。
下文标明哪些是论文的判据，其余数值是平台另加的约束：

- **长度**：论文设计 6–12 肽。平台支持头尾环化（`peptideDesignMode=cyclic`）与双环
  （`bicyclic`，8 是平台对双环的最短长度）。
- **残基**：ESM3 先以 `A V L I F P` 生成基础序列，双环的 Cys 只出现在锚点。随后按指定位置和残基库应用修饰。
  基础序列的平均疏水性（Kyte–Doolittle）不超过 3.4 是平台为保持亲水性另加的，论文没有这一数值。
- **骨架氢键**：论文的闭合判据按 Rosetta 骨架氢键能量 ≤ −0.25 计，两个残基在环上的
  间距 ≥ 3，每个受体只接一个供体；氢键数下限随长度为 6–7 肽 1 个、8–9 肽 2 个、
  ≥10 肽 3 个，其余 NH 由 N-甲基化消除。平台在候选最终结构（导出的那个）的肽链上
  量几何：N···O ≤ 3.5 Å、N–H···O ≥ 120°，NH 只有通过这样的键才算满足。双环肽按
  序列间距 ≥ 3，其开放的 N 端氨基只按距离判定。
- **采样**：ESM3 在采样时直接限定字母表，不再靠采样后拒绝；junction-Pro 与
  简并序列过滤在该模式下不生效。勾选 **Seed from reference** 后，参考序列按平台替换表映射，
  截取到长度上限或用 A 补齐，再应用掩码，作为第 1 代的种子。替换可能改变关键接触。双环的种子规则按掩码中固定的残基数计（最短长度 ≥ 固定残基数 + 7），
  全 X 的掩码不受限。
- **渗透性指数**为 `S = clip(0.5 + (min(L − K/2, 5 − L) − P/4) / H, 0, 1)`。
  L 为 RDKit Crippen cLogP，K 为全部环数，H 为重原子数。P 计入所有氮和氧，扣除无氢的肽键氮。
  指数用于相对排序，不能换算为实测通透系数。结构氢键统计用于诊断。
- **溶解度**优先比较全池共有的 pH 7.4 实测数据，按相同文献和实验取重复测量中位数，再对共有实验取中位数（µM）。
  缺少共有实验时，全池统一最小化 `R = C′ / P`，C′ 为扣除肽键羰基碳后的碳数。该组成指标不能换算为浓度。
- **帕累托排序**按综合分和勾选的目标选择亲本及最终候选。NSGA-II 按非支配层级选择，截断时结合拥挤距离与序列多样性。
  同一层内按综合分降序展示，第一层标为 Front。学习仍使用综合分和原有的低 pLDDT 降权。
  `oral_profile` 保存氢键和未满足 NH 统计。缺少几何信息时不推断氢键。新任务需要可解析的完整组成。
- **适用范围**是 ESM3 渗透性模式。自定义残基需要可组装的结构定义和受支持的连接方式。
  组成包含修饰和双环连接体。基础序列的疏水性约束不代表修饰后分子的性质。
  结合态氢键不能直接验证游离态透膜能力。双环肽有游离的 N/C 端，仍需独立验证。

### 证据与验证

[2024 年的环肽研究](https://www.nature.com/articles/s41589-023-01496-y)分别测量抑制活性与动物口服暴露。
[2026 年的 CycDiff-DPO](https://doi.org/10.1039/D6SC01722C)使用预测的 Caco-2 通透性构造偏好对。
本平台沿用 ESM3 和 GRPO，不包含该预测器或 DPO 权重。综合分反映复合物预测质量、界面和成药性等信息，
不能直接换算为结合常数、抑制活性或口服生物利用度。

评估升级效果时，按靶点和环型留出独立测试集，在相同初始序列、随机种子和计算预算下比较普通设计、
仅帕累托选择与联合奖励。分别报告活性、通透性、稳定性和口服暴露的实测覆盖率与同时达标率。
缺失实验值单列，避免把代理分改善当作实验成功。API 示例见[多肽设计清单](../vbio-api-access/vbio/references/examples.md#peptide-design)。

## 晶体验收基准

历史晶体 redock 基准（3LNJ、8F10 的 D 肽镜像空间 redock，1H1Q、
1HSG 小分子 redock 与各自 blind 对照，BICYC 生产 staged 双环），判定
标准：clash==0、受体钉死、覆盖度==1、无原点原子、pose rmsd≤2.0 Å、
pair_iptm≥0.60、ligand_plddt≥65、ipSAE≥0.10、D 肽手性。

| case | 结果 |
| --- | --- |
| 8F10 D 肽局部精修（镜像空间） | 0.29 Å，clash 0，手性 D |
| 1H1Q / 1HSG 小分子 redock | clash/置信度全过；pose 2.78 / 3.13(oracle) Å（局部调度上界在种子） |
| 1H1Q-blind（`--blind` 标准 diffusion） | PASS：1.83 Å（oracle 1.05）恢复晶体口袋 |
| 1HSG-blind | 未恢复（柔性大配体盲对接，置信头不区分位点） |
| 3LNJ | 原测试结构将 B2、B6 的 DSG 标成 SER，旧精修和盲对接数据撤回。修正后按 ASN 表示其母体 |
| BICYC（生产 staged 双环，无晶体） | PASS：键 1.97–2.13 Å 全 bonded、clash 0、手性正确 |

回归测试：在仓库根目录运行
`python3 -m pytest backend/tests/ capabilities/protenix2dock/tests/ -q`。

## 模式锚定设计（A 模式，2026-08-30）

同时上传靶标结构与初始肽结构（同一坐标系，pdb/cif，`peptide_structure_file`
表单字段；前端肽设计设置面板"Initial peptide structure (optional)"）时，
D 路线从通用口袋表面搜索切换为参考姿态锚定：参考肽随靶标镜像进设计空间，
每个候选的孤立构象按 CA 迹（残基序号居中窗口）Kabsch 对齐到参考姿态后
精修（`keep_pose` 跳过二次放置）。只上传其一或都不上传时保持原行为；
`peptideInitialSequence`（参考序列）行为不变。

锚定精修与无姿态对接分别评估。两者都按受体配准后计算肽的 Cα RMSD。

## MSA 搜索

colabfold server 以 `mode=env` 提交（启用宏基因组库搜索），客户端合并
`uniref.a3m + bfd.mgnify30.metaeuk30.smag30.a3m`（按对齐序列去重），缓存键
`msa_<md5>`，预测、af3、boltz2score、protenix2dock 共用。同一晶体位姿 score
校准：**0.703 → 0.960**（仅 UniRef vs 合并；手工富库 0.966）。注意：设计肽为
de novo 序列，其界面置信度天然低于共晶姿态（肽侧无共进化信号）。

## 非天然氨基酸（UNAA）

非天然残基**不能直接打进序列框**（序列只接受标准 20 字母），通过两条通道表达：

### 设计肽侧（Residues used for design）

任务设计器 → "Residues used for design"（展开）：

1. **内置非天然库**（点卡片选用）：D-alanine (DAL)、beta-alanine (BALA)、selenocysteine (SEC)、hydroxyproline (HYP)、pyroglutamate (PCA)、磷酸化 SEP/TPO/PTR、N6-methyllysine (MLY)、S-hydroxycysteine (CSO)、糖基化 O-Man/O-GlcNAc/O-Gal/O-Fuc/O-Glc/O-Xyl 系列。
2. **Custom library → Add**：更冷的 UNAA 用 JSME 画 SMILES（必须含氨基酸骨架 N-CA-C(=O)-O；可选手工指定 N/CA/C/O/Oxt 五原子槽位、C 端酰胺化）。保存进项目 residue pool 后出现在 Custom library 区，点选即可。
3. **Non-natural residue count**（At least / At most）约束设计里非天然残基的数量；未选非天然时为 0/0，此时设计不使用任何 UNAA。
4. 汇总徽标 `X natural / Y non-natural selected` 实时反映选择。

提交后链路：选中的自定义残基 → `custom_ccd_molecules` → 后端 `custom_ccd_builder` 生成 CCD（原子命名/骨架拓扑/可选酰胺化）→ 注入引擎 CCD overlay；设计候选以 `modifications=[{position, ccd, baseResidue}]` 表达。

### 参考蛋白侧（目标组件）

序列框同样只收标准字母。目标蛋白上的非天然残基用 **Residue Modifications**（组件编辑器内）：

- ＋Add → 选 CCD（内置/预置库）或 JSME 画结构 → 在序列预览上点击放置位置（支持 N/C 端修饰）。
- 提交后写入 YAML `protein.modifications`；预置 CCD 库自动按引用合并（`_merge_referenced_preset_modification_molecules`）。

> 常见误解：直接在序列框输入非常规字母会被校验拒绝（"only standard amino acids are allowed"）——这是设计行为，UNAA 一律走位置修饰/残基池，而不是序列字母。

## 与原版 Protenix 的关系

推理引擎为 vendored fork(初始导入自上游, vendor 内 MSA/template/ configs 零改动)。
两条路径:

- **常规预测（无固定靶点）**：任务里每条蛋白质链都超过 50 个残基时，不设置任何
  `PROTENIX_*` 侧信道 env，行为与上游逐字一致（默认 1 seed × 5 sample × 200 步）。
  含有短链（肽）时改由 `capabilities/protenix2dock/stock_inference.py` 包住原版
  runner：不钉任何原子，按原版特征化得到的原子表为短链及其共价连接的链写出下面
  同一套约束，其余链作为参照系不动。
- **固定靶点路线**：钉靶与共价化学都不改写采样状态，只作用于去噪器的 x0 预测。
  - 受体每步重置回上传坐标（固定靶点 inpainting）。
  - 标准残基、残基间肽键与声明的共价键（环化闭环、双环链接器的 SG↔锚原子键）
    及其所围键角由官方 TFG 距离投影修正；非标准残基的几何由上游特征化生成的
    RDKit 约束维护，同一对原子只有一套目标值。
  - 做反的手性中心靠镜像其最小的非主链取代基恢复。
  - 深埋保护（与受体或链内其他残基的原子间距低于 2.6 Å）只走自由链的刚体运动和
    侧链单键旋转，不改变任何键长键角。
  - 能量修正（mu）保持为 0：它逐原子推动 x0，会损伤肽的共价几何。

  采样数与上游对齐（5）。

侧链塌陷/clash 的残余噪声由交付门禁把关（键长带、锚点自碰撞、主链完整性、
界面深度），不合格样本被淘汰而非发货。对照实验可用 `PROTENIX_DISABLE_TFG=1`
关闭引导。

## 环肽组成与溶解度

可还原完整产物的候选在结果中提供 `composition.version = 1`。原始计数比（`composition.balance.index`）按产物结构计数，分子为 N、O 原子总数扣除不带氢的肽键氮，分母为碳原子总数扣除肽键羰基碳，再乘 100。按 N–C(sp³)–C(=O)–N 匹配，每类原子按索引去重。自定义残基和双环连接子按实际结构计入。界面显示 Polar fraction（`composition.balance.polar_fraction`），将上述分子除以分子与分母之和，范围为 0–1。该值描述组成，无法区分同组成异构体，也没有计算 pH 电离、构象遮蔽或聚集。仅用于比较和排序，不参与生成奖励。

`composition.solubility` 使用 µM。计算服务进程从 `VBIO_SOLUBILITY_REFERENCE` 或默认的 `~/.local/share/vbio/solubility/chembl-37.json` 加载独立参考包。替换数据时原子更新文件并保留版本。参考包由 [ChEMBL 37](https://www.ebi.ac.uk/chembl/) 的水溶解度记录筛选、换算并添加结构统计，衍生数据按 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) 提供。

- `measured` 要求规范异构 SMILES 相同且立体化学明确。保留逐条实验条件和来源。镜像 D 肽不以原始 L 肽查值。
- `reference` 仅供 6–12 位首尾环肽在索引范围内比较。pH 7.4 下按结构取中位数，按原始计数比绝对差选最近 20 个结构，保留边界并列，要求至少两篇文献。返回实验四分位数和样本量。实验方法可能不同，参照组区间不能用作候选预测区间。 结果页仅展示实测溶解度，参照组保留在 API 数据中。
- `unavailable`、`out_of_scope`、`insufficient_sources` 分别表示参考文件不可用、超出适用范围、来源不足。结构无法还原时整个 `composition` 为空。双环产物没有专用参照组。

### 渗透性模式中的非天然残基

在 Residues used for design 中选择预设或添加自定义残基。固定修饰位置从 1 起算，须存在于全部候选且避开双环 Cys 锚点。Non-natural residue count 只约束额外替换，Max 为 0 时仅使用固定修饰。额外替换跳过序列掩码固定的位置。自定义残基需要可解析的 SMILES、主链连接位点及引擎支持。仅限末端的结构不适用。ESM3 学习使用基础序列，修饰后的完整产物用于结构评估。供氢能力按修饰后的主链氮判断。

Permeability 按本次结果的渗透性指数排序，按并列组的中点百分位分成三档，全部同分或不足两种得分时显示 Unranked。

Solubility 优先显示已匹配的实测值和 pH。缺少实测时，按调整后的碳数与极性原子数之比 C/P 显示探索性等级。
小于 3 为 High，超过 3.25 为 Low，其余为 Medium。分档边界由开发集探索得出，不对应固定浓度。
表格将实测值置前，保留其实验条件和原始排名，其余候选按组成排序。
