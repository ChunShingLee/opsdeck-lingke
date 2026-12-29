# Obsidian 知识库说明

## 共存架构

当前版本采用 **Obsidian 正文权威主存 + SQLite 永久兼容/索引/离线安全层**。这不是 Obsidian-only，也不是删除 PyQt 或 SQLite 的替换方案。

- Obsidian Markdown 保存平台规则、产品知识、客服知识的权威正文，便于人工编辑、审核、版本管理和跨端查看。
- SQLite 永久保留，用于 PyQt 兼容、结构化索引与 ID 映射、店铺/商品等业务数据和离线待同步记录。管理界面可以展示带来源标签的 SQLite 记录，但 Agent 与自动回复绝不将其作为知识正文。
- Vault 健康时，新增和更新先写 Obsidian，再刷新 SQLite 兼容投影。
- Vault 不可用时，新增或更新写入 SQLite 并标记 `offline_pending`；恢复后再由人工触发非破坏性同步。
- 删除必须先删除 Obsidian 权威正文，再清理 SQLite 兼容副本。Vault 不可用时阻止删除，避免两份数据分叉或旧正文重新出现。
- 同步和迁移不会清表、`DROP`、覆盖人工修改的 Markdown，也不会删除历史 SQLite 数据。

## 三个知识板块

| 类型 | 中文名称 | 主要内容 | 推荐界面字段 |
| --- | --- | --- | --- |
| `platform` | 平台规则 | 拼多多规则、禁限售要求、发货/售后规范、运营 SOP | 规则标题、规则摘要、适用范围、标签、状态、数据来源、同步状态、更新时间、操作 |
| `product` | 产品知识 | 商品资料、规格、价格、销量、卖点、使用方式、客服回答素材 | 商品Id、商品名称、价格、销量、规格/知识摘要、数据来源、同步状态、同步时间、操作 |
| `cs` | 客服知识 | 物流、支付、售后、退换货、优惠券、标准话术 | 标题、内容、标签、状态、数据来源、同步状态、更新时间、操作 |

> “平台规格”是旧版目录名称，只保留读取兼容。所有新目录、界面和文档统一使用“平台规则”。内部类型 `platform`、模型名 `PlatformKnowledge` 和表名属于兼容 API，不需要改名。

## 推荐目录

```text
<Vault>/
  PDD客服/
    _index.md
    平台规则/
      <uuid>.md
    店铺/
      591119888_童趣旗舰店/
        平台规则/
        产品知识/
          <uuid>.md
        客服知识/
          <uuid>.md
    inbox/
```

系统仍兼容旧版平铺店铺目录，以及名称为“平台规格”的历史目录。首次升级不要求手工移动或重命名已有 Markdown；店铺改名时会尽量按店铺 ID 复用目录。

## 笔记字段与 ID

新建笔记示例：

```markdown
---
id: 4ba2ef06-5f42-4e11-a680-7c5ed4199670
sqlite_id: 1
title: 退款政策
tags: [售后, 退款]
shop_id: 591119888
enabled: true
type: cs
updated: 2026-07-14T10:30:00
---

# 退款政策

未发货订单可按当前店铺规则申请退款。
```

- `id`：Obsidian 权威 ID。新建内容使用 UUID。
- `sqlite_id`：对应 SQLite 兼容投影的记录 ID，仅用于映射、合并和 PyQt 兼容，不是正文主存 ID。
- `shop_id`：拼多多原始店铺 ID；全局平台规则可为空。
- `type`：`platform`、`product` 或 `cs`。
- `goods_id`：产品知识必须提供。
- `enabled: false`：保留正文，但不参与启用态检索。
- `sqlite-*` 与 `legacy-sqlite-*`：历史迁移 ID，继续支持读取和去重，不强制改写。

## 读写、同步状态与降级

常见状态：

| `source` / `sync_status` | 含义 |
| --- | --- |
| `obsidian` / `synced` | Obsidian 正文是当前数据源，SQLite 兼容投影已刷新 |
| `obsidian` / `sqlite_cache_pending` | Obsidian 正文已保存，SQLite 兼容投影暂未成功 |
| `sqlite_pending` / `offline_pending` | Vault 不可用，新建/更新暂存在 SQLite 待同步队列；不参与 Agent 自动回复 |
| `sqlite_pending` / `vault_unavailable` | Vault 不可用；管理端可查看待同步记录，但知识运行时停止并返回明确降级原因 |
| `sqlite_legacy` / `legacy_unmigrated` | 历史 SQLite 记录尚未迁移到 Obsidian |
| `hybrid` | 仅用于识别旧版本的历史双写记录，不作为新架构主语义 |

读取流程：

1. Vault 可访问时扫描对应类型和店铺的 Markdown。
2. 使用 `sqlite_id`、历史稳定 ID、商品 ID 或标题规则与 SQLite 投影合并去重。
3. 同一条记录以 Obsidian 正文为准，SQLite 提供兼容字段与业务关联。
4. Vault 不可访问时，写入可进入 SQLite 待同步队列，管理端展示明确原因；Agent/自动回复知识运行时失败关闭，不回退 SQLite。

## 配置

```json
"obsidian": {
  "enabled": true,
  "vault_path": "/Users/lee/Documents/Obsidian Vault",
  "root": "PDD客服"
}
```

启用 Obsidian 时必须提供可访问的 Vault 绝对路径。不要把关闭 Obsidian 理解为删除知识：已有 Markdown 和 SQLite 数据都保持不变；系统只会进入明确的知识运行时降级与待同步状态，管理端仍可查看带来源标记的 SQLite 兼容数据，但 Agent/自动回复不会回退读取 SQLite 正文。

## 扫描与非破坏性迁移

扫描只校验和统计 Vault：

```text
POST /api/knowledge/scan
```

将历史 SQLite 三板块迁移到 Obsidian：

```text
POST /api/knowledge/sync-sqlite-to-obsidian
```

旧接口仍兼容，但已标记为 deprecated：

```text
POST /api/knowledge/migrate-sqlite
```

迁移规则：

- 同步平台规则、产品知识和客服知识。
- SQLite 原记录始终保留。
- 已存在匹配 Markdown 时跳过，避免覆盖人工审核内容。
- 重复执行安全，并返回 `mode: non_destructive_sync` 与 `sqlite_preserved: true`。
- 迁移结束后，新建内容仍按 Obsidian-first 流程写入，不回到 SQLite-first 双写语义。

## 推荐工作流

1. 配置并初始化 Obsidian Vault，确认三板块目录可访问。
2. Vault 健康时，在 PyQt、Web 或 Mac 原生端新增/更新知识：先写 Markdown，再刷新 SQLite 兼容投影。
3. 在 Obsidian 中审核和补充正文；客户端读取时以 Markdown 为准。
4. Vault 暂不可用时，允许新增/更新进入 SQLite `offline_pending`，但不要执行删除。
5. Vault 恢复后，扫描并人工触发非破坏性同步，检查同步状态和冲突。
6. 对历史 SQLite 数据执行一次性迁移；永不清表，也不覆盖已有人工 Markdown。

## 语料导入（客服话术）

运营可在知识库点击「导入语料」，上传截图/txt/md/PDF 或填写公开链接：

1. 服务端用视觉/文本模型整理成候选客服话术；
2. 仅写入 **待审核学习提案**（`proposal_type=knowledge`），不直接改生产知识；
3. 人工审核通过后 **显式发布** 为 Obsidian 客服知识 **草稿**（`enabled=false`）；
4. 在知识库手动启用后，才会进入 Agent 运行时检索。

该链路与安全学习一致：`proposal_only`、禁止自动发布、禁止自动启用。
