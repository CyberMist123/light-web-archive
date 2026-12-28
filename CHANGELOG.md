# 变更记录

版本号只有一个：`pyproject.toml` / `link_brain.__version__` 与插件 `obsidian-plugins/link-brain-actions/manifest.json` 一致（`link-brain-native-media-nav` 是独立小插件，单独计）。
每次合进 main 的改动在「未发布」下记一行人话；打版本时把「未发布」改成版本号和日期。更细的施工过程在 `docs/STATE.md`（给 AI 看的日志）。

## 未发布

## 0.2.8 · 2026-12-28

- 问收藏、概要与标签、自动归类和向量搜索可以分别配置。修复模型切换、共享密钥、费用限制与故障记录。
- 个人 Wiki 可选，支持检索、引用、追问和按权限读取。分类 Wiki 暂时隐藏。
- 优化设置、B 站连播、字幕及弹幕。修复隐藏归档图片和选集编号。
- 同步发布托管后端，旧库先升级后迁移设置，并刷新已有库的页面脚本。

## 0.2.7 · 2026-12-28

- 仅将插件显示名由 Link Brain Actions 改为 Light Web Archive。插件 ID、设置目录、运行代码与样式均沿用 0.2.6，可直接更新。

## 0.2.0 — 2026-10-25

第一波「止血」+ 开源前 P0。此前 Python 包一直标 0.1.0、插件标 0.2.0，这里对齐到 0.2.0。

- 删除屏蔽以 `vault/_archive/tombstones.jsonl` 为准（只追加），`index.db` 只是缓存；删除半路崩了能接着做完（#8）。
- 问题记录：等不到锁写旁路再并回、每行带事件 id 去重；同一秒内先后按事件 id 排（#8）。
- 目录页构建离线、不花钱；夜跑收尾前 `index catch-up` 补向量 / 草稿 / 归类（#8）。
- Python 解释器路径成为插件唯一配置；缺依赖明确报错，不悄悄退化（#8）。
- 价格只在 `pricing.py`、免费只认显式标记、密钥只经 `providers`、命令行模型与 API 平级（ARCH-AUDIT 第 2 批，#6）。
- 插件 ↔ 后端 `catalog-data.schema` 握手，格式对不上提示「刷新目录 / 更新插件」而不是崩（#9）。
- `mcp` 依赖封顶 `<2`；GitHub Actions：pytest（ubuntu + windows）、node 单测、PR 隐私闸（#9）。
- 目录 `mark_dirty` / `ensure_fresh`、构建幂等、篇数一个口径；唯一数据来源守卫（ARCH-AUDIT 第 0/1 批，#5）。

## 0.1.0 及更早

2026-09 起的归档基座、目录页、问收藏、识图 / 转写、回收站、远程 MCP 等，见 `docs/STATE.md` 和 git 历史。
