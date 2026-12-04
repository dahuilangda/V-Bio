# 部署文档

按场景选择：

- `quick-start.md`：单机部署。
- `multi-node.md`：中央、Redis、worker、MSA 分机部署。
- `model-services.md`：模型服务安装。

Docker Compose 和 env 样例见：

```text
deploy/docker/README.md
```

## 路径约定

文档中的命令以仓库位于 `/data/V-Bio` 为例，与 env 模板的默认值（`VBIO_HOST_ROOT`、`COLABFOLD_CONFIG_PATH`）和 compose 文件在不设置 `VBIO_HOST_ROOT` 时使用的路径一致。仓库放在别处时，把文档中的路径和这些变量一并改为实际路径。
