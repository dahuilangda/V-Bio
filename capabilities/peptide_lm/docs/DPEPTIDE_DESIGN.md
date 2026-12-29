# D 肽对接与导出

ESM3 生成序列，Protenix2Dock 负责对接。`peptide_design_options` 中设置 `peptideChirality` 为 `d`，`peptideDockingMode` 默认为 `fixed`。

| 模式 | 对接输入 | 产物处理 |
| --- | --- | --- |
| `fixed` | 镜像 D 受体，L 肽 | `flip_product` 将整个复合物的 x 坐标取反 |
| `fit` | 可移动的 L 受体，D 肽 | 保留推理坐标 |

两种模式均从原始 L 受体开始。盲对接只需要序列和受体，无需肽姿态。局部精修需要与受体处于同一坐标系的起始姿态。已有复合物的原位评分使用独立的 `score` 命令。

`mirror.py` 负责坐标反射和手性测量。`pipeline.py` 在反射 mmCIF 产物时直接修改原子坐标列，保留自定义残基名和共价连接。交付前复查受体和肽的手性及界面接触。环肽与双环肽还需核对声明的闭环键。

[设计参数与验收](../../../docs/peptide-design.md) · [命令行示例](../../protenix2dock/README.md)
