# pdd-mac-customer-agent

基于 [JC0v0/Customer-Agent](https://github.com/JC0v0/Customer-Agent) 改造的拼多多客服与店铺运营平台，重点面向 **macOS 本机运行、真实客服自动化、运营指标、售后知识和团队权限管理**。

拼多多运行引擎常驻在本机 FastAPI 服务中，**Web 管理后台是唯一功能端**；PyQt 客户端降级保留为应急兜底入口。PyQt 与现有 SQLite 数据会继续保留，升级不会通过清表或删除旧客户端来替换它们。

```text
拼多多登录 / WebSocket / 发消息 / AI Agent
                    │
                    ▼
            FastAPI 本机服务
          http://127.0.0.1:18765
             ↙              ↘
   Web 管理后台（唯一功能端）   PyQt（应急兜底）
```

> **端定位（2026-07-26 调整）**
> - **Web**：唯一功能端，所有新能力只在此交付。
> - **PyQt**：降级为「只读监控 + 账号启停」应急入口，**不再要求与 Web 功能对齐**，不再接新业务功能。
> - **SwiftUI Mac 原生端**：已下线归档。源码保留在 tag `archive/swiftui-mac-client`，
>   需要时 `git checkout archive/swiftui-mac-client -- native/` 可恢复。
>
> 调整原因与完整重构路线见 [docs/plans/2026-07-26-refactor-goal.md](docs/plans/2026-07-26-refactor-goal.md)。
> 维持三端功能对齐的成本（24.8k 行 UI 代码做同一件事）已超过其收益。

## 当前项目进度（2026-07-26）

| 模块 | 状态 | 说明 |
|---|---|---|
| FastAPI 本机服务 | 已实现 | 健康检查、认证、RBAC、店铺隔离、审计、运行控制、运营数据 API |
| Web 管理后台 | 已实现，待组件化重写 | 13 个业务页面；阶段 2 迁移到 Vite + Vue 3，根治全量重渲染 |
| PyQt 客户端 | 冻结维护 | 仅作应急兜底，不接新功能 |
| SwiftUI Mac 原生端 | 已下线归档 | 见 tag `archive/swiftui-mac-client` |
| **AI 自动回复稳定性** | **不达标（阶段 1 攻坚中）** | 真实流量回复失败率 34.5%、平均首响 3.8 分钟，均越过平台考核线 |
| Obsidian + SQLite 知识库 | 已实现共存架构 | Obsidian 是平台规则、产品知识、客服知识正文权威主存与 Agent 唯一知识运行时；SQLite 永久保留为 PyQt 兼容、索引、业务数据和离线待同步队列 |
| Agent / Hermes 治理 | 已实现基础闭环 | 支持完整 Prompt、Skill、builtin/Hermes 切换、学习提案、人工审核、显式发布、版本快照与回滚基础 |
| 拼多多凭据安全 | 已切换 | 密码与 Cookie 只存 macOS Keychain；SQLite 仅存不透明引用 |
| 本地自动化与指标 | 已实现基础链路 | 消息、回复、响应时间、转人工、告警、日报和看板 |
| 真实拼多多端到端验收 | 部分完成 | 真实账号重新验证、店铺/账号信息读取与 Cookie 刷新已通过；真实 WS 收消息及首次人工回复仍需人工配合 |
| 店铺质量快照（经典 DSR + 扩展官方评分） | 已实现采集/落库/展示（需真实店铺验收） | 综合体验星级、成长层级、评价分排名、商品体检分、服务体验分、询单转化率、官方3分钟人工回复率；无字段显示“待接入”，不写假分；本地3分钟与官方口径分开 |

## Web 端功能

以下 9 类页面及后端权限：

1. **概览**：消息量、回复率、3 分钟响应、平均响应、转人工、趋势、店铺表现、告警。
2. **会话**：查看真实消息、人工回复、转人工。
3. **店铺与账号**：可视化登录拼多多账号、验证、删除、单账号/全部启停、Keychain 状态。
4. **告警**：连接、Cookie、LLM、回复和后台任务异常，支持解决告警。
5. **运营报告**：基于真实运营数据生成日报，并可写入 Obsidian。
6. **知识库**：平台规则、产品知识、客服知识三板块；Obsidian 正文主存与 SQLite 永久兼容/索引/离线安全层协同。产品表包含商品Id、商品名称、价格、销量、规格/摘要、来源、同步状态、同步时间和操作；客服表包含标题、内容、标签、状态、来源、同步状态、更新时间和操作。
7. **团队与权限**：owner/admin/manager/agent/viewer 角色和店铺授权。
8. **操作审计**：账号、权限、启停、回复、告警、设置等高价值操作留痕。
9. **系统设置**：LLM、完整 Prompt、Skill、builtin/Hermes Agent、学习提案审核、Obsidian、自动启动与日报配置。

前端隐藏按钮只用于改善体验，真正的权限控制由 FastAPI 在每个请求上执行。

## 知识库原则

**PyQt、SQLite 与 Obsidian 共存，禁止破坏式替换。**

- Obsidian Markdown 是三类知识正文的权威主存：`platform` 平台规则、`product` 产品知识、`cs` 客服知识。
- SQLite 永久保留，用于 PyQt 兼容、结构化索引/映射、店铺与商品等业务数据和离线待同步记录。管理端可以显示带来源标签的 SQLite 记录，但 Agent 与自动回复绝不会把它们当作知识正文兜底。
- Vault 健康时，新增和更新先写 Obsidian，再刷新 SQLite 兼容投影；读取时以 Markdown 正文为准并合并 SQLite 字段。
- Vault 不可用时，新增或更新写入 SQLite 并标记为 `offline_pending`，恢复后再由人工触发安全同步；删除操作会被阻止，避免只删 SQLite 后被 Markdown 重新恢复。
- 新建 Markdown 使用 UUID 作为权威 ID，`sqlite_id` 只是兼容映射；继续识别 `sqlite-*` 与 `legacy-sqlite-*` 历史 ID。
- SQLite → Obsidian 的历史迁移是非破坏性迁移：不会清表、DROP、覆盖人工修改的 Markdown，也不会删除 SQLite 原数据。
- 旧目录名“平台规格”只保留读取兼容；所有新界面、目录和文档统一使用“平台规则”。

常用命令：

```bash
source .venv/bin/activate
python mac_cli.py obsidian-init --vault "/path/to/your/vault"
python mac_cli.py obsidian-scan --verbose
python mac_cli.py obsidian-search "退款时效" --shop-id 店铺ID
python mac_cli.py migrate-sqlite-to-obsidian
```

详见 [`docs/OBSIDIAN.md`](docs/OBSIDIAN.md)。


## Agent、Prompt、Skill 与 Hermes

- 默认运行后端仍为 `builtin`，可在 Web 端显式切换到 OpenAI-compatible Hermes Agent；即使生产回复保持 `builtin`，Hermes 也可作为独立观察者生成待审核建议。
- Prompt 支持角色、语气、回复风格、语言与术语策略、少样本示例、行为指令、禁答规则和转人工规则；数据库中的激活 PromptProfile 可覆盖 `config.json` 兼容配置。
- Skill 支持内容、触发短语、所需工具、成功标准、作用域、优先级、风险级别、来源、启用/停用和版本快照；运行时只注入管理员已启用的 Skill，工具依赖声明不会扩大工具权限。
- 自进化固定走“观察/反馈 → 生成提案 → 人工审核 → 显式发布 → 版本与回滚”流程。
- `proposal_only` 强制为 `true`，`auto_publish` 强制为 `false`。Hermes 或任何学习流程都不能绕过审核自动修改生产 Prompt、Skill、平台规则、产品知识、客服知识或回复策略。
- 知识类和平台规则类提案即使审核通过，也必须回到知识库由人工确认落稿，系统不会自动写入生产知识。

## 凭据与安全边界

- 拼多多密码与 Cookie 加密保存在当前 macOS 用户的登录 Keychain。
- SQLite 的账号表只保存 `credential_ref` 和凭据结构版本，不保存新账号的明文密码/Cookie。
- 旧明文凭据只允许单向迁移；成功写入 Keychain 后立即清空旧字段。
- API 与 Web 端不会返回拼多多密码、Cookie、Keychain 引用或 LLM API Key。
- 删除账号、店铺或渠道时，会在 SQLite 删除成功后清理关联 Keychain 项。
- Web 使用 Bearer token。
- 服务默认仅监听 `127.0.0.1`，不会直接暴露到局域网。

## 快速安装与运行

### 1. 安装 Python 与浏览器依赖

```bash
cd /Users/lee/Projects/pdd-mac-customer-agent
bash scripts/setup_mac.sh
```

要求：Python 3.11+、`uv`、Playwright Chromium。

### 2. 安装常驻本机服务

```bash
bash scripts/install_operations_service.sh
bash scripts/operations.sh status
```

LaunchAgent 标签为 `com.pdd.operations.server`，默认地址为：

```text
http://127.0.0.1:18765
```

### 3. 打开 Web 管理后台

```bash
bash scripts/operations.sh open-web
```

首次访问会引导创建 owner 管理账号。

## 常用运维命令

```bash
bash scripts/operations.sh status
bash scripts/operations.sh start
bash scripts/operations.sh stop
bash scripts/operations.sh restart
bash scripts/operations.sh open-web
```

开发模式也可直接运行：

```bash
source .venv/bin/activate
python -m uvicorn server.app:app --host 127.0.0.1 --port 18765 --reload
```

## 拼多多账号与 Runtime

在 Web 端“店铺与账号”页面点击“添加拼多多账号”：

1. 系统打开可见的拼多多商家后台浏览器。
2. 用户自行完成滑块、图形验证码或短信验证。
3. 登录成功后，账号和店铺信息写入本地；敏感凭据进入 Keychain。
4. Runtime 默认不因“添加账号”自动启动，需在页面明确点击启动。

真实买家消息的人工回复必须由操作者确认具体内容后发送。AI 自动回复应在真实人工回复链路验收成功后再单独启用。

## 测试与构建

```bash
uv run pytest tests/ -q
uv run python -m compileall -q server core database utils tests
for f in web/js/*.js; do node --check "$f"; done
```

## 项目结构

```text
pdd-mac-customer-agent/
├── Agent/                       # AI Agent 与工具
├── Channel/pinduoduo/           # 登录、WebSocket、拼多多 API 与消息发送
├── Message/                     # 消息队列与处理器链
├── core/runtime_manager.py      # 脱离 UI 的账号运行管理器
├── database/                    # 账号、运营数据、RBAC、审计与旧知识迁移
├── server/                      # FastAPI 统一服务
├── web/                         # 响应式 Web SPA（唯一功能端）
├── utils/credential_store.py    # macOS Keychain 凭据存储
├── utils/obsidian_bridge.py     # Obsidian Markdown 读写与检索
├── ui/                          # PyQt 应急兜底端（冻结维护）
├── scripts/                     # 安装、LaunchAgent、构建与运维脚本
└── tests/                       # Python、安全、RBAC、Web↔后端 API 契约测试
```

## 风险与限制

1. 拼多多商家后台登录、WebSocket 与消息发送属于非官方自动化链路，可能受验证码、风控和页面/API 变化影响。
2. 退款、纠纷、投诉等高风险意图应优先转人工，不建议在未验收规则前全自动处理。
3. 店铺质量快照（经典 DSR + 综合体验星级/成长层级/评价分排名/商品体检分/服务体验分/询单转化率/官方3分钟人工回复率）已接采集与展示，真实店铺字段命中率需你方验收。平台官方口径与本地客服运行指标（含本地3分钟回复率）必须分开显示。
4. 当前 **AI 自动回复稳定性未达标**：真实流量回复失败率 34.5%、平均首响 3.8 分钟，均越过平台 3 分钟考核线。阶段 1 收敛前不建议依赖全自动回复。

## License

沿用上游项目的 MIT License。
