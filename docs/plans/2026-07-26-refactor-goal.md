# 拼多多智能运营系统 · 重构落地 Goal

> 制定日期：2026-07-26
> 关系：本文是 [2026-07-15-ai-operations-platform-goal.md](./2026-07-15-ai-operations-platform-goal.md)（产品愿景）的**执行层补充**。
> 愿景不变，本文只回答一件事：**当前代码离那个愿景差在哪，按什么顺序改。**

---

## 0. 一句话

产品方向是对的，问题出在**执行结构**：一个后端被三个前端撕成三份，核心的「智能回复」在真实流量上三条挂一条，而工程基线（测试、CI、版本）不存在，导致上面两个问题都没人发现。

**重构目标：把「三端并行、回复不稳、单体堆积」收敛成「Web 单端 + 达标的回复内核 + 分层后端」。**

---

## 1. 体检结论（2026-07-26 实测，非估算）

### 1.1 规模

| 部分 | 行数 | 备注 |
|---|---:|---|
| Python | 53,852 | 含 8k 行测试 |
| Swift（SwiftUI Mac 端） | 13,089 | 其中 `PDDOperationsApp.swift` 单文件 10,016 行 |
| Web（vanilla JS + CSS） | 3,437 | |
| PyQt UI | 8,269 | 含在 Python 内 |
| **UI 层合计** | **24,795** | **三份实现，同一套后端能力** |

`server/app.py` 单文件 4,014 行，承载 130+ 路由 + Pydantic 模型 + 业务逻辑 + 定时任务。
`database/diagnosis_service.py` 3,829 行，`database/knowledge_service.py` 1,735 行。

### 1.2 P0 · 核心功能在业务口径上不达标

数据源：`temp/channel_shop.db`，`message_records` 全量 84 条真实消息。

| 指标 | 实测值 | 判定 |
|---|---:|---|
| 回复失败率 | **34.5%**（29/84） | 每三条消息挂一条 |
| ├ `llm_request_failed` | 26 条 | 模型服务调用失败 |
| ├ `empty_reply` | 2 条 | 模型返回空 |
| └ `initialization_failed` | 1 条 | Agent 初始化失败 |
| 平均首响 | **230,624 ms（3.8 分钟）** | 已越过平台考核线 |
| 最大首响 | **11,076,744 ms（3.08 小时）** | 无超时熔断 |
| 平台考核线 | 3 分钟回复率 ≥ 90% | **结构性不达标** |
| 最后一条消息 | 2026-07-23 | 已 3 天无真实流量，系统未在服役 |

告警库佐证：`operational_alerts` 中 `llm/error` 6 条、`connection/error` 7 条（4 条未解决）、`account/error` 3 条。

**根因**：`config.json` 中 LLM 走单一第三方中转 `new.youyangai.top`（`gpt-5.6-terra`），
`agent.reply_timeout_seconds=60` 但实测远超——说明超时未真正生效或未覆盖全链路；
且**无重试、无多供应商降级、无熔断、无首响预算**。失败即挂起，不是即时转人工。

> 这是本次重构的**第一优先级**。UI 再漂亮，回复挂 1/3 都不成立。

### 1.3 P1 · 三端 parity 是最大结构税

- `tests/test_client_parity.py`（1,200 行）+ `test_pyqt_rbac_parity.py` 靠 **grep 三端源码字符串**来"保证"功能一致。
- 该套测试**当前 22 个用例全部失败**：它读取的 `web/app.js` 在前端拆分为 `web/js/*.js` 后已不存在，抛 `FileNotFoundError`。
- 没人发现，因为 **`pytest` 根本不在 `pyproject.toml` 依赖里**，30 个测试文件从未在本地跑通。

全量测试实测：**27 failed / 250 passed**，其中 26 个失败源自 parity 与路径漂移。

### 1.4 P2 · 后端单体

- `server/app.py`：路由、请求模型、业务逻辑、后台调度全在一个文件。
- `database/` 目录名义是数据层，实际塞了 12 个领域服务（diagnosis / commerce / knowledge / governance / memory …），职责倒置。

### 1.5 P3 · 「交互混乱」的根因是渲染模型，不是审美

现有 CSS 设计系统（`web/styles.css`，628 条规则、双主题令牌、⌘K 命令面板、骨架屏、pulse 状态点）**质量不错，是资产，本次保留复用**。

问题在渲染架构：全局可变状态 `S` + 字符串拼 HTML + `innerHTML` 全量重渲染。直接后果：

```js
// web/js/app.js:182-183 —— 每次打字都全量重渲染，再手动把光标抢回来
if(t.id==='kb-q'){S.ui.kbQ=t.value;var pos=t.selectionStart;$('#view').innerHTML=vKB();
  var nq=$('#kb-q');if(nq){nq.focus();try{nq.setSelectionRange(pos,pos);}catch(_){}}}
```

同类补丁在 `conv-q`、`audit-q` 重复出现。这就是"交互混乱"的机械来源。

**现存 bug**：作战室主 CTA `data-arg="aftersales"`（`views-main.js:30`、`:67`），
但路由表注册的是 `ROUTES.aftersale`（`views-work.js:418`）。
`go()` 找不到路由静默回落 `warroom` —— **点「售后工作台」跳回作战室**。
根因是路由靠裸字符串约定，无任何校验。

### 1.6 P4 · 工程基线缺失

- `pytest` 不在依赖，无 dev 依赖组，无 CI。
- 仅 3 个 commit，**85 个文件未提交** —— 没有回滚安全网。
- 前端无构建、无模块系统，靠 `?v=opsdeck-15` 手改版本号刷缓存。

---

## 2. 已确认的方向决策（2026-07-26）

| 决策项 | 结论 |
|---|---|
| **交付端** | **Web 为唯一功能端**。SwiftUI Mac 端下线归档。 |
| **PyQt** | **保留作兜底**，但降级为「只读监控 + 账号启停」应急入口，**不再要求功能对齐**，不再接新业务功能。 |
| **Web 技术栈** | **Vite + Vue 3 组件化重写**。`styles.css` 的设计令牌层整体保留。 |
| **重写方式** | **不做大爆炸重写**。分阶段、每阶段可独立验收、随时可停。 |

---

## 3. 落地阶段

### 阶段 0 · 安全网与止血（2–3 天）

目标：**先能回滚、先能跑测试**，再动任何结构。

1. 建立 baseline commit —— 85 个未提交文件先入库，作为回滚锚点。
2. `pyproject.toml` 增加 dev 依赖组：`pytest`、`pytest-timeout`、`ruff`；确保 `uv run pytest` 开箱可跑。
3. 归档 SwiftUI 端：打 tag `archive/swiftui-mac-client` 后从主线移除 `native/`。
4. 删除 `test_client_parity.py` / `test_pyqt_rbac_parity.py` 中的三端对齐断言，改为**只校验 Web 与后端 API 契约**。
5. 修复 `aftersales` 路由 bug；为路由跳转加**开发期断言**（`go()` 遇未知路由时告警而非静默回落）。
6. `README.md` / `README_MAC.md` 更新端定位，去掉「三端对齐」承诺。

**验收门**：`uv run pytest tests/ -q` → **0 failed**；`git status` 干净。

---

### 阶段 1 · 核心回复达标（1–2 周）★ 最高优先

目标：让「智能回复」在平台考核口径上真正成立。这是产品的命脉。

1. **LLM 调用韧性层**（`Agent/CustomerAgent/custom/llm_client.py`）
   - 分级超时：连接 / 首 token / 全响应，各自独立且**强制生效**。
   - 指数退避重试（仅对可重试错误：超时、5xx、限流）。
   - **多供应商 failover**：主供应商失败自动切备用，配置化，不锁死单一中转。
   - 熔断器：连续失败达阈值后短路，直接走转人工，避免消息堆在队列里等 3 小时。

2. **首响 SLA 架构**（`Message/handlers/`）
   - `instant_reply` 秒级兜底已存在（`config.json` 已启用），确认其在**所有**路径先发。
   - AI 回复设 **3 分钟硬预算**；超预算立即转人工并落 `transferred`，**不允许再出现 3 小时挂起**。
   - 失败即转人工，而非标记 `failed` 后无人接手。

3. **指标一等公民化**
   - 首响 P50 / P90、回复失败率、3 分钟达标率 提升为看板核心指标 + 告警阈值。
   - 本地口径与官方口径继续分开展示（沿用现有原则，不混口径）。

4. **回归验收**：基于回放或真实流量。

**验收门**：回复失败率 **< 5%**；3 分钟达标率 **≥ 90%**；无单条响应 > 180s。

---

### 阶段 2 · Web 单端组件化重写（2–3 周）

目标：根治全量重渲染与交互漂移，把 UI 统一成一套设计语言。

1. 引入 Vite + Vue 3 + TypeScript 工具链；`styles.css` 的 `:root` 令牌层抽为 `tokens.css` 原样复用（双主题保留）。
2. **类型安全路由表**替代裸字符串 `data-act` / `data-arg`，从机制上消灭 `aftersales` 类漂移。
3. 沉淀基础组件层：表格、抽屉、对话框、空态、错误态、骨架屏、Toast、⌘K —— 现有实现已有雏形，收敛为组件。
4. 13 个视图逐个迁移（作战室 → 智能会话 → 售后工作台 → 订单 → 知识库 → 技能学习 → 数据洞察 → 店铺账号 → 告警 → 转人工规则 → 设置 → 团队 → 审计）；**每迁完一个，下线对应旧 view**，全程可用。
5. 用响应式状态替代全局可变 `S`，删除所有 `focus()` + `setSelectionRange()` 补丁。

**验收门**：13 视图全部迁移；输入框无光标丢失；所有导航目标可静态校验；无 `innerHTML` 全量重渲染。

---

### 阶段 3 · 后端分层（约 2 周）

目标：让 4,014 行的 `server/app.py` 和 3,829 行的 `diagnosis_service.py` 可维护。

1. `server/app.py` → `server/routers/` 按域拆分：`auth` / `dashboard` / `conversations` / `commerce` / `knowledge` / `agent` / `runtime` / `admin`。请求模型下沉到各自 `schemas.py`。
2. 业务逻辑从 `database/*_service.py` 上提到 `domain/`；`database/` 回归纯持久化职责。
3. `diagnosis_service.py` 按诊断维度拆分。
4. 后台调度（`service_automation_loop`）从 app.py 独立。

**约束**：纯结构调整，**API 契约与行为零变更**，靠现有 250 个通过的测试兜底。

**验收门**：单文件均 < 800 行；测试全绿；API 响应逐路由 diff 无变化。

---

### 阶段 4 · 运营能力补完（持续）

在稳固地基上，按 [2026-07-15 愿景文档](./2026-07-15-ai-operations-platform-goal.md) 第 6 节能力地图推进：
数据分析深化、售后/工单/投诉自动化闭环、诊断→行动项闭环、Agent 技能沉淀。

**前置条件**：阶段 1–3 全部验收通过。在回复内核不达标前投入此处，等于在流沙上盖楼。

---

## 4. 不做什么（防止范围蔓延）

- **不做大爆炸重写**：任何阶段中断，系统仍可用。
- **不动数据库结构与 Obsidian 共存架构**：现有知识库原则（Obsidian 主存 + SQLite 永久兼容、非破坏式迁移）保持不变。
- **不删 SQLite 历史数据**，不清表。
- **不在阶段 1 之前做新功能**。
- **不删 PyQt**：降级保留为应急兜底端。
- **不改变安全底线**：生产写操作不自动化、学习结果提案制、关键回复可审计、官方与本地指标不混口径。

---

## 5. 进度

| 阶段 | 状态 | 验收门 |
|---|---|---|
| 0 · 安全网与止血 | 未开始 | 测试 0 failed，git 干净 |
| 1 · 核心回复达标 | 未开始 | 失败率 <5%，3 分钟达标率 ≥90% |
| 2 · Web 单端重写 | 未开始 | 13 视图迁移完，无光标丢失 |
| 3 · 后端分层 | 未开始 | 单文件 <800 行，契约零变更 |
| 4 · 能力补完 | 阻塞中 | 依赖阶段 1–3 |
