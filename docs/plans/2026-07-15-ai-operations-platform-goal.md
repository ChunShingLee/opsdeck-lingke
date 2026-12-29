# 拼多多 AI 客服与运营平台 vNext Goal

> 整理日期：2026-07-15  
> 来源：产品方向讨论（自动回复、Hermes 深接、DSR/看板、售后工单、运营诊断）  
> 用途：作为后续实现与验收的总目标文档

---

## 1. 一句话目标

把当前系统从「拼多多自动回复工具」，升级为：

**本机多店 AI 客服与运营平台** —— 能稳定处理消息，也能用 Agent 赋能售后、工单、投诉和店铺运营；支持自动、半自动、人工+AI 建议三层协作；并且越用越像你的店铺 SOP 与运营大脑。

---

## 2. 为什么要做

### 2.1 现在的问题

1. **自动回复不稳定**  
   消息能接入，但 AI 回复链路会失败，最后还是人工回。

2. **Hermes 接得太浅**  
   当前更像把 Hermes 当模型中转站，没有吃到它真正强项：
   - 会自己长本事（skill）
   - 记忆分层
   - 真能干业务活
   - 模型可换
   - 多入口同一人格

3. **运营能力没闭环**  
   DSR/质量、订单、售后、工单等数据已开始采集，但：
   - 看板体验不完整
   - 缺少诊断与行动建议
   - 缺少自动/半自动处理工作流

4. **产品定位被缩窄**  
   用户感知成「只会自动回消息」，但初衷本就是客服 + 运营平台。

### 2.2 正确产品定位

不是：

```text
买家消息 → 调一个模型 → 回一句话
```

而是：

```text
店铺经营信号（消息/订单/物流/售后/工单/投诉/DSR）
        ↓
Agent 诊断 + 执行建议 + 可复用 SOP
        ↓
自动执行 / 半自动确认 / 人工决策
        ↓
结果回流 → 沉淀 skill / 知识 / 记忆
```

---

## 3. 成功长什么样

### 3.1 客服侧

- 多店 24 小时接入消息
- 常见售前/规则问题自动回复
- 风险问题转人工，不乱回
- 人工可在会话中心接管、改写、发送
- 关键政策/价格类回答优先依据知识库，不靠瞎编

### 3.2 运营侧

- 一屏看清：会话质量、DSR/店铺质量、售后、工单、投诉、告警
- DSR/物流/服务等指标可追踪，有数据就展示，没数据明确「待接入」，绝不造假分
- 每日/定期自动诊断：哪里差、为什么、该做什么
- 生成可执行待办，而不是只出一堆报表文字

### 3.3 售后与工单侧

- 订单 / 售后 / 工单 / 投诉统一工作台
- AI 给出：
  - 问题分类
  - 风险判断
  - 处理建议
  - 回复草稿
  - 证据清单 / 下一步
- 低风险可自动或半自动，高风险必须人工确认

### 3.4 Agent 进化侧

- 难活、踩坑、人工纠正后，能沉淀为 skill / SOP
- 记忆分层清楚：店铺口径、买家画像、环境事实、会话检索
- 模型可换，不锁死某一家
- 同一套人格与能力服务：自动回复、工作台、诊断、后续多入口

---

## 4. 三层处理模型（核心原则）

| 层级 | 适用场景 | 系统行为 | 人的角色 |
|------|----------|----------|----------|
| **自动** | 低风险、高重复、有明确知识/规则 | 直接执行并记录 | 抽查与纠偏 |
| **半自动** | 中风险、需确认但可模板化 | AI 起草，一键确认/修改后执行 | 审核并拍板 |
| **人工 + AI 建议** | 高风险：投诉、纠纷、敏感售后、异常指标决策 | AI 给判断与草案，不擅自执行 | 最终决策与负责 |

硬约束：

1. 发给买家的关键内容必须可审计
2. 学习结果默认 **提案制**，人工审核后才发布
3. 知识类/平台规则类变更，不能静默自动写生产
4. 官方平台指标与本地运行指标必须分开展示，不混口径

---

## 5. Hermes 在本项目中的正确定位

### 5.1 Hermes 是什么

Hermes Agent = 本机 AI 执行体 / Agent 运行时，不是模型官网，也不是单纯聊天 Bot。

它真正强在：

1. **会自己长本事**：难活与纠错可沉淀为 skill
2. **记忆分层**：用户画像、环境事实、会话检索、可插拔 memory
3. **干活半径大**：终端、文件、浏览器、MCP、cron、子代理等
4. **模型解耦**：换模型不影响工作流
5. **多入口同一 agent**：Desktop / CLI / 网关 / API

### 5.2 本项目该怎么用 Hermes

**要：**

- 把 Hermes 当「能力引擎 / 运营 Agent 中枢」
- 用它做诊断、建议、技能沉淀、复杂工作流
- 本项目继续负责拼多多连接、权限、风控、发送、审计、多店隔离

**不要：**

- 只把 Hermes 当 `chat/completions` 模型中转站
- 让 Hermes 绕过审核直接改生产策略/知识
- 让 Hermes 在高风险售后场景先斩后奏

### 5.3 推荐架构边界

```text
[本项目：业务壳]
- 拼多多消息/账号连接
- 店铺与权限
- 运营数据落库
- 发送与风控
- 工作台与审计

        ⇄

[Agent 层：Hermes 深接 或 等价自建]
- 思考与规划
- skill 加载与沉淀
- 记忆
- 工具调用与诊断
- 自动/半自动动作草案
```

两条可选技术路线：

1. **Deep Hermes**：Hermes 作为执行与进化中枢  
2. **Self-contained Hermes-style**：本项目自建同等学习环与工作流，Hermes 仅作观察者/增强器

无论选哪条，验收标准都按「业务闭环」而不是「接口 ping 通」。

---

## 6. 能力地图（目标范围）

### A. 消息与自动回复

- 多店接入、连接健康、启停控制
- AI 自动回复 + 失败转人工
- 知识库检索（商品/客服/平台规则）
- 会话中心：查看、接管、回复、转交

### B. 运营看板与质量

- 消息量、自动回复率、响应时长、转人工率、失败率
- 店铺质量快照：
  - 经典 DSR（描述/物流/服务）有源才显示
  - 扩展指标：综合体验星、成长层级、评价分排名、商品体检分、服务体验分、询单转化、官方 3 分钟回复率等
- 告警中心：连接、Cookie、LLM、同步、质量异常

### C. 售后 / 工单 / 投诉工作台

- 订单、售后、工单、申诉统一列表与详情
- AI 建议处理路径
- 半自动回复/处理草稿
- 状态流转、责任人、内部备注、证据清单

### D. 诊断与优化

- 定时/手动诊断店铺指标
- 输出：问题、原因假设、影响、动作建议、优先级
- 可生成日报，但重点是「行动」，不是空泛总结
- 可写入 Obsidian，形成运营知识沉淀

### E. 学习与进化

- 观察反馈 → 生成提案 → 人工审核 → 显式发布 → 版本回滚
- skill / prompt / 知识候选都能沉淀
- 越用越接近店铺真实 SOP

### F. 知识系统

- Obsidian 作为知识正文权威源
- SQLite 保留索引、业务、兼容与离线队列
- Agent 运行时 fail-closed：知识不可用时不拿脏数据硬回

---

## 7. 现状基线（2026-07-15）

### 已有基础

- FastAPI 本机服务、认证、RBAC、审计
- 自动回复 runtime 框架
- 消息记录与部分运营聚合
- DSR/质量快照采集与落库（扩展指标已有真实数据）
- 订单/售后/工单/申诉同步与存储
- 日报生成与 Obsidian 输出
- Prompt / Skill / 学习提案治理骨架
- builtin / Hermes 后端切换入口

### 明显缺口

1. Hermes 深接未完成，仍偏模型中转
2. 运营看板与质量页体验不完整，用户感知「没看板」
3. 售后/工单/投诉尚未形成 AI 工作流
4. 缺「诊断 → 待办 → 执行 → 回流」闭环
5. skill 沉淀还没变成日常生产能力
6. 自动回复稳定性与 Agent 可用性仍需加固
7. **信息架构杂乱**：重要能力沉在系统设置；多端（Swift/Web/PyQt）不统一；UI 未产品化

---

## 8. 分阶段 Goal（建议按这个设）

## Goal 0：方向冻结与验收标准

**目标**：把产品边界和成功标准写死，避免继续做成「只会回消息」。

完成标准：

- [ ] 确认本文件为 vNext 总目标
- [ ] 确认三层处理模型（自动/半自动/人工+建议）
- [ ] 确认 Hermes 深接原则：能力引擎，不是模型中转
- [ ] 确认安全边界：审核发布、可审计、不造假分

---

## Goal 1：运营可见 —— 真正的看板与数据可信

**目标**：先让运营「看得见、信得过」。

范围：

1. 总览看板
   - 会话 KPI
   - 店铺质量/DSR
   - 售后/工单/投诉摘要
   - 告警与待办
2. 质量页
   - 官方口径与本地口径分离
   - 无数据明确「待接入」
3. 同步状态透明
   - DSR、订单、售后、工单最近同步时间与失败原因

完成标准：

- [~] 打开客户端能一屏看清店铺健康度（轻工具栏 → **今日运营唯一工作面**（标题+上下文同排 · 紧凑优先级 strip · **优先处理工作清单** · 健康/Agent 单行 meta）→ 安静明细；续 36–45 去掉英雄内设置链/双叙事/迷你 KPI 墙/chip 墙/页脚叠层与双次级卡；主页收敛为**单一优先处理工作面**；经营明细离场（parity only，overview-46））
- [x] DSR/质量有数据就展示，无数据不造假（「待接入」；无模拟分）
- [~] 自动回复只是总览中的一块，不再是唯一焦点（待办中枢置顶；会话/售后 KPI 合并为 **经营健康**；**Agent 执行与进化** 收为紧凑 pulse）

实现注记（2026-07-15）：

- Web/Swift 概览新增 **运营待办中枢**（标题 **今日待办**）：核心卡仅待处理告警、开放诊断待办、售后处理台、待审核学习提案（`settings.manage`）、自动回复阻断；分层/二次命中/待回填折叠进处理台副文案；`人工+AI 处理台` / `待官方回填` 仍以 KPI/a11y 深链保留，不再各占一张首屏卡
- KPI 标题统一为 **本地3分钟回复率**（caption：本地实际响应口径）；店铺表列 **3分钟(本地)**；官方 3 分钟仅在平台质量区
- 待审提案计数：`GET /api/agent/learning/proposals?status_filter=pending_review`（权限不足则不展示该卡）
- Swift 支持 `navigatePDD` 从中枢跳转告警/售后/学习/自动化
- **店铺表 / 质量区 polish**：Web/Swift 增加「店铺质量区」与「数据同步透明」；质量状态区分 **待接入 / 部分接入 / 已接入**；店铺表展示最近采集时间；无数据仍写「待接入」不造假分
- **同步状态透明**：`GET /api/system/status` 与 `GET /api/dashboard` 返回 `data_sync`（DSR + 订单/售后/工单/申诉最近同步时间、状态、失败原因）与 `quality_completeness`

- **概览 Agent 执行与进化条（Web + Swift）**
  - 运营待办中枢下方展示能力中枢摘要：生产后端 / 受控执行 / 共用人格 / 学习流水线
  - **续 10**：同一条露出 `evolution_feedback`（Skill/记忆命中、热门项、二次处理更快提示），不只 Agent 页
  - 安全锁 pill：禁 auto_publish、禁平台自动提交、三层协作
  - next_actions 可直达工作台执行计划 / 学习审核 / Agent 中枢
  - Web：`agentOpsStrip` + `data-dashboard-agent-ops` + `data-dashboard-evolution`；Swift：`dashboardAgentOpsStrip` + `capabilityHub.evolutionFeedback`
  - 权限：`settings.manage` 才拉取 `/api/agent/capability-hub`；失败 fail-closed 不挡看板
  - 产品感知：概览即运营平台入口，而不是「只有自动回复 KPI」

- **概览空状态 / 运营起步引导（Web + Swift）**
  - 无店铺或无经营信号时，概览展示「运营起步引导 / 运营信号尚未形成」：连接店铺 → 自动化 → 质量与诊断 → 处理与进化
  - 露出三层协作 + 不造假分；店铺表空状态提供「店铺与账号 / 自动化」快捷入口
  - Swift 多店策略面板补齐与 Web 一致的快捷跳转（店铺与账号 / 团队 / 设置）
  - 测试：`test_dashboard_ops_guide_parity`
  - Goal 1 / 1.5 仍记 **[~]**：引导与空状态加深，非整平台完成

- **概览 IA 去重叠 / 像运营平台（2026-07-15 Goal 1 清理）**
  - 问题：主页概览堆叠过多重叠板块，观感「四不像」，不像运营平台首页
  - 目标层级：运行阻断（若有）→ **运行状态轨**（多店+质量口径）→ 冷/静引导（按需）→ **今日待办** → **经营健康**（会话四 KPI only）→ **Agent 执行与进化** 紧凑 pulse → **诊断与行动**（诊断主列+告警侧栏）→ **质量与同步**（双栏合并）→ 趋势 + 店铺表
  - Web：`multiShopPolicyStrip(..., {compact:true})`；待办中枢瘦身；会话 KPI + 售后 KPI 合并为 **经营健康**；`agentOpsStrip` 收为 `.agent-ops-pulse`；去掉顶部重复 DSR GroupBox（改状态 meta）
  - Swift：`DashboardView` 同序；`dashboardQualityStatus` / `dashboardHealthSection` / 紧凑 `MultiShopPolicyPanel(compact: true)` / 紧凑 `dashboardAgentOpsStrip`；修复重复 `@ViewBuilder` 与 `opsTodoHub` 编译
  - 深链不丢：`人工+AI 处理台`、`待官方回填` 保留在 commerce KPI / accessibility，不重回首屏独立待办卡；不新增独立 runtime KPI 卡
  - 验证：`node --check web/app.js`；`ClientAPICoverageTests` 全绿（含 `test_overview_ops_todo_hub_parity` / `test_workbench_detail_panel_parity`）；`swift build --product PDDOperations`
  - Goal 1 / 1.5 / 5 仍记 **[~]**：首屏更像运营平台，但整平台与 Deep Hermes 全量 runtime 未关

- **概览 IA 再瘦身（用户反馈：四不像 / 重叠 / 不美观 · 2026-07-15）**
  - 问题：状态条拆成多条、经营 KPI 与售后深链抢首屏、店铺质量区与数据同步又各占一整卡，观感像功能堆叠
  - 改动：
    1. **运行状态轨**合一：多店运行 + 质量与口径（Web `dashboardStatusBar` / Swift `dashboardStatusRail`），去掉两条细 strip 叠放
    2. **经营健康**主 KPI 只保留会话四项；售后处理台 / 售后工单 / 人工+AI / 待官方回填 收成下方 chip 深链条（`health-commerce-strip`）
    3. **质量与同步**合并为一张二级卡（Web `qualitySyncPanel` / Swift `qualitySyncPanel`），内含店铺质量区 + 数据同步透明；独立 GroupBox 实现保留供 parity
    4. CSS：主区块（今日待办/经营健康）加重，次区块降噪；状态轨与 health chip 对齐间距
  - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/5 仍 **[~]**
  - 验证：`node --check web/app.js`；`tests.test_client_parity` 相关概览用例；`swift build --product PDDOperations`

- **概览 IA 去重叠再收敛（用户：四不像 / 重叠 / 不美观 · 2026-07-15 续）**
  - 问题：售后入口在「今日待办」与「经营健康」重复；诊断与告警双卡；质量区再叠一层；Agent/DSR notice 抢首屏，观感仍像功能堆叠
  - 改动：
    1. **经营健康**只保留会话四 KPI；去掉 `health-commerce-strip` 售后 chip 墙（售后只走待办中枢；Swift 同步去掉 health chip 深链行）
    2. **诊断与行动**合并：Web `dashboard-attention`（主列诊断/待办 + 侧栏「需要关注」告警）；Swift `diagnosisAttentionPanel` + `dashboardAlertsAside`
    3. **质量与同步**双栏并排（质量区 | 同步透明），限制快照行数，不再竖向连开两张卡
    4. **Agent pulse** 更密：单卡 `agent-ops-bar`；顶部 DSR 文案移出 runtime notice，只在状态轨/质量区出现
    5. Swift **运行状态轨**改为单行 HStack（多店+质量+快捷入口），不再叠 MultiShop GroupBox + 质量条
  - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**
  - 验证：`node --check web/app.js`；`tests.test_client_parity` 19/19；`swift build --product PDDOperations`

- **概览 IA 主工作面收敛（用户：四不像 / 重叠 / 不美观 · 2026-07-15 续 2）**
  - 问题：上一轮仍是多张独立卡竖向堆叠（状态轨卡、待办、健康、Agent、诊断、质量、趋势…），首屏信息密度高、主次不清
  - 改动：
    1. **主工作面**合一：Web `dashboard-primary-surface` 内嵌 今日待办 + 经营健康 KPI + Agent 执行与进化（Agent 不再独立成卡）；Swift 同序 `VStack` + `dashboard-primary-surface`
    2. **运行状态**降为 meta ribbon（非卡片）：多店/质量一行文案 + 快捷入口
    3. **质量与同步**改为次级 compact footer（inline chip，不再双迷你看板）
    4. 诊断人格条更紧凑；诊断与行动仍为次级主区，趋势/店铺表垫底
  - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；不做 overview 再堆新 KPI 卡
  - 验证：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`





---

## Goal 1.5：信息架构与多端统一 —— 像产品，不像设置仓库

**目标**：把「能用的能力」从系统设置解放出来，统一多端体验。

范围：

1. 侧栏按工作任务重组（工作台 / 客服自动化 / 交易售后 / 知识与 Agent / 管理）
2. Prompt、Skills、学习进化、自动化、报告提升为一等页面
3. 系统设置瘦身：只留连接、密钥、环境、高级开关
4. Swift 主端先落地，Web 对齐；PyQt 冻结扩展
5. 统一指标命名、空状态、「待接入」与权限隐藏语义

完成标准：

- [~] 30 秒内能找到：看店、回话、处理售后、审提案（侧栏分组已落地；概览中枢直达售后/告警/学习）
- [~] 设置页不再承载业务主流程（Prompt/Skill/学习已一等入口；**运行/诊断定时→自动化，日报定时→运营报告**；设置仅凭证/路径/通知）
- [x] Swift 与 Web 导航分组与页面名一致
- [~] 用户感知从「自动回复工具」变为「运营平台」（中枢+三层协作标签已露出；体验仍可继续产品化）

说明：与 Goal 1 并行推进最划算——看板可见 + 导航正确，才能建立日常使用习惯。

实现注记（2026-07-15）：

- 指标命名对齐：本地 3 分钟 vs 官方 3 分钟（KPI / 店铺表 / 质量区）
- 概览默认首页 + 待办驱动入口（Web `ops-todo-hub` 标题 **今日待办** / Swift `opsTodoHub`；经营健康合并 KPI；首屏不再堆叠分层独立卡）
- **业务日程迁出系统设置（IA）**：Web/Swift「自动化」承载 `auto_start_all` + 每日自动诊断；「运营报告」承载日报定时；系统设置瘦身为 LLM/Hermes 凭证、Obsidian 路径、飞书通知；PyQt 冻结不扩新 IA

- **多页运营空态 + 多店授权范围条（体验）**：Web `opsEmpty` / `multiShopScopeHint` 覆盖会话、告警、自动化、知识、订单、售后/工单/申诉/处理台、报告；Swift `OpsEmptyView` + `MultiShopScopeBanner` 对齐关键 assigned 无可见店提示「当前角色暂无可见店铺」；空态 CTA 导向自动化/店铺与账号/诊断/团队，强调不自动提交平台；测试 `test_ops_empty_multi_shop_parity`

---

## Goal 2：处理得了 —— 售后/工单/投诉工作台

**目标**：从「看数据」进入「处理业务」。

范围：

1. 统一工作台列表与详情
2. AI 生成处理建议与回复草稿
3. 半自动确认流
4. 内部备注、优先级、状态流转、审计

完成标准：

- [~] 售后/工单/投诉可以在系统内处理，而不是跳回拼多多盲做（草稿/AI建议/预览/半自动交接 + **官方结果回填** 已闭环；平台提交仍官方页人工）
- [x] 每条高风险单据都有 AI 建议，但默认不自动执行（suggest + collaboration_tier；永不 auto-submit）
- [x] 所有关键动作可追溯（save/suggest/preview/confirm/result 审计；草稿正文不进审计）

实现注记（2026-07-15）：

- 系统内闭环：`draft → 安全预览 → 半自动交接(awaiting_official) → 人工官方提交 → POST /api/commerce/workbench/result 回填 official_submitted/closed/ignored`
- Web：处理台状态筛选（处理中/待回填/已归档）+「回填官方结果」；概览中枢直达处理台 open 队列；**统一详情面板**（列表行/「详情」→ chips + AI建议 + 草稿 + 举证 + 备注 + 结果 + 动作）
- Swift：`CommerceWorkbenchResultView` + 筛选条 + 中枢跳转处理台；**`CommerceWorkbenchDetailView` sheet**（详情只读编排既有动作，不新增平台写接口）
- 硬约束保持：`platform_mutated=false` / `can_submit=false`；**无**平台退款/申诉/工单写接口
- **批量分诊（内部）已落地**：`POST /api/commerce/workbench/batch` + `batch_triage_work_items`（分配负责人 / 优先级覆盖 / 内部分诊阶段 `new|collecting_evidence|draft_ready|ignored` / 追加备注）；软失败按条返回；审计仅汇总字段，不含草稿/备注正文；**禁止**批量 confirm/result/平台提交
- Web：列表多选 + 批量条；Swift：`workbenchSelection` + `submitWorkbenchBatch` 同能力
- Goal 2 仍记 **[~]**：列表/结果回填/详情/批量内部分诊已通；多店策略体验与飞书入口等可继续加深，不把整平台标完成

---

## Goal 3：自动回复稳定与知识可依赖

**目标**：售前与规则问答先稳，再谈更强 Agent。

范围：

1. 自动回复链路稳定性
2. 知识库命中与 fail-closed
3. 风险拦截与转人工
4. 会话中心人工接管体验

完成标准：

- [~] 常见问题可稳定自动回复（LLM 瞬时重试 + Prompt/Skill 热加载已落地；命中率仍依赖知识/模型配置）
- [x] 模型/知识不可用时不乱回，明确转人工（fail-closed + 失败原因写 `error_message`/告警）
- [x] 人工接管路径顺畅（会话中心展示失败原因；人工回复可回流学习）

说明：

- 此阶段允许暂时用更稳的 `builtin` 保生产
- Hermes 深接可以并行准备，但不以牺牲稳定性为代价

实现注记（2026-07-15）：

- `LLMClient.chat`：瞬时错误有限次退避重试（默认 3 次），硬错误立即失败；最终仍 `AIReplyUnavailableError`
- `CustomerAgent`：已发布 Prompt/Skill 约 30s 热加载；读取失败保留上次成功配置
- `operations_service.recent_messages` 暴露 `error_message`；Web/Swift 会话中心展示失败原因

---

## Goal 4：Agent 真正下场 —— 诊断 + 行动闭环

**目标**：让 Agent 开始赋能运营，而不是只聊天。

范围：

1. 店铺诊断 Agent  
   输入：DSR/质量、会话、售后、物流相关信号  
   输出：问题、原因、优先级、动作建议
2. 行动系统  
   待办、草稿、半自动执行项
3. 日报升级  
   从“统计摘要”升级为“诊断 + 建议 + 待办”

完成标准：

- [x] 每天/按需能产出可执行诊断（规则诊断 + 可选 Hermes 增强）
- [x] 每条建议能落到待办或工作台动作（ActionItem + 半自动交接）
- [x] 诊断 findings 可沉淀为 **pending_review 学习提案**（本地模板，proposal_only，永不自动发布；去重）
- [~] 用户感觉系统在「帮你经营」，不是「只记流水」（定时诊断+告警已落地；**诊断空态分流 + 待办深链** 已补；多入口体验仍可继续打磨）

实现注记（2026-07-15）：

- `DiagnosisService.diagnose_shop(..., create_learning_proposals=...)`
- 默认在 `learning.enabled` 时为 `reply_failures` / `high_transfer` / `slow_reply` / `service_score_low*` / `logistics_score_low*` 生成 skill 提案
- 证据含 `kind=diagnosis` + `finding_code` + `diagnosis_id`；同 code 已有 pending 则跳过
- Web 运行诊断 toast 展示「学习提案 N」
- **诊断体验加深（Goal 4 experience）**：
  - Web/Swift 区分「尚未运行诊断」vs「已诊断且健康」空态，并给出自动化/售后/学习入口
  - 开放待办与 findings 按 `category`/`code` 深链：售后工作台 / 会话中心 / 告警 / 知识库 / 自动化 / 运营报告 / 学习进化
  - 仍不自动提交平台、不批量确认；「完成」仅关闭内部待办
  - Goal 4 仍记 **[~]**：行动闭环核心已通，经营感体验可继续产品化

---

## Goal 5：Hermes 深接 / 自进化工作流

**目标**：吃到 Hermes（或等价体系）真正优势。

范围：

1. skill 沉淀环  
   难单/纠错 → 候选 skill → 审核 → 发布 → 下次自动命中
2. 记忆分层  
   店铺口径 / 买家画像 / 环境事实 / session 检索
3. Hermes 角色二选一落地
   - Deep Hermes：执行与进化中枢
   - 或 Self-contained：本项目内建同等能力
4. 多入口同一人格基础  
   自动回复、工作台、诊断共用同一套 policy/skill/memory

完成标准：

- [~] 同类问题第二次处理明显更快更稳（发布后热加载 + **trigger 相关 Skill 排序** + **命中 Skill SOP 注入工作台草稿** + **详情/列表「二次处理命中」UI** + **列表「运行时命中」chip** + **列表「同时命中」dual-hit 合并 chip** + **列表 last_pipeline / Hermes 脉冲** + **有流水线 / 停人工筛选** + **AI建议反馈** + **工作台 second_hit / runtime_hits 筛选与概览深链** + **协作分层 tier_* 筛选** + 分层记忆注入已具备；仍依赖审核发布/启用记忆）
- [x] 人工纠正能沉淀，不只留在聊天记录里（会话中心纠正 → feedback + pending_review skill 提案；可选禁用态 shop SOP 记忆候选）
- [~] Hermes/Agent 不再被感知为模型中转站（ops enhance / feedback / **记忆分层** / skill 命中 / 工作台确认回流 / **共用人格** / **能力中枢** / **受控执行计划** 已有；step-status runtime 已落地；Deep Hermes 全量执行 runtime 仍可加深）

实现注记（2026-07-15）：

- `POST /api/conversations/reply` 成功后：`_record_manual_reply_learning`
  - 对 failed / AI 原回复等场景写 `AgentFeedback`
  - 同步创建 `skill` 学习提案（`pending_review`，永不自动发布）
  - 纯人工首触且无 AI 痕迹则跳过，避免噪声
  - 额外写入 **禁用态** `shop_sop` 记忆候选（须人工启用才进入运行时）
- Web toast / Swift learningNote 提示「已记录反馈 / 已生成待审提案」
- **记忆分层（Self-contained）**：`AgentMemory` + `AgentMemoryService`
  - 类型：`shop_sop` / `buyer_profile` / `env_fact`
  - 运行时只注入 `enabled=true` 且作用域匹配的记忆；读取失败 fail-closed
  - `MessageBuilder` 注入「已审核/已启用的分层记忆」
  - API：`GET/POST /api/agent/memories`、enable/disable（`settings.manage`）
- **Skill 相关命中**：`MessageBuilder.select_relevant_skills` 按 `trigger_phrases` 与买家问题排序，限制本轮注入数量，并保留少量高优先级全局 Skill
- **工作台确认回流**：`POST /api/commerce/workbench/confirm` → `_record_workbench_confirm_learning`
  - feedback + pending_review skill 提案 + 禁用态 shop SOP 记忆候选
  - 永不自动提交平台；学习失败不阻断确认成功
- **工作台结果回填回流（2026-07-15）**：`POST /api/commerce/workbench/result` → `_record_workbench_result_learning`
  - 官方结果回填后同样 proposal_only：feedback + pending_review skill + 禁用态 `shop_sop` 记忆
  - 输入：结果阶段 / 结果备注 / 草稿与 AI 建议摘录；审计仅 learning id，不含草稿/结果正文
  - 学习失败不阻断结果保存；永不 auto_publish、永不平台写
  - Web toast / Swift `CommerceWorkbenchResultResponse.learning` 轻量露出
- **记忆运营 UI（Web + Swift）**：学习进化页可列出/筛选/启用停用/新建分层记忆；学习候选默认禁用，人工启用后才注入运行时
  - Web：`renderLearning` + `createAgentMemory` / `toggleAgentMemory`
  - Swift：`memoriesSection` + `memoryEditor` + `/api/agent/memories`
  - 工作台确认 toast / 状态提示可带 `learning.proposal_id` / `memory_id`
- **多入口同一人格（Self-contained 深化）**：`database/agent_context.py`
  - `build_shared_agent_context`：加载已审核 Prompt + 相关 Skill（`MessageBuilder.select_relevant_skills`）+ 启用态分层记忆
  - 工作台 `suggest_work_item` / `apply_work_item_suggestion` 经 `apply_persona_to_workbench_suggestion` 注入 `shared_persona`、内部备注与「须遵守的店铺口径/记忆」
  - 诊断 Hermes 增强与工作台 Hermes 增强 payload 携带同一 `agent_context`（`HermesCapabilityClient._safe_agent_context`）
  - 与 governance 注入同一 DB 的 memory 服务；读取失败 fail-closed，永不 `auto_executable` / 不自动发布
  - 测试：`tests/test_agent_context.py` + diagnosis/hermes 回归
- **工作台详情露出共用人格（Web + Swift）**
  - Web：`workbenchDetailPanel` 展示 `shared_persona`（Prompt/Skill/记忆摘要 + 「共用人格」pill）
  - Swift：`CommerceWorkbenchSharedPersona` + `sharedPersonaBlock` 于 `CommerceWorkbenchDetailView`
  - 样式：`workbench-persona`；parity：`test_workbench_detail_panel_parity`
  - PyQt 冻结：不扩新 IA；仅后端字段透传
- **诊断 metrics 记录并展示共用人格**
  - `diagnose_shop` → `metrics_snapshot.shared_persona` / `agent_persona`（规则诊断即写入；Hermes hybrid 可刷新摘要）
  - Web 概览诊断区 + Swift `diagnosisPersonaStrip` 展示；不自动发布、不自动提交平台
- **能力/进化中枢表面（operator hub）**
  - `build_agent_capability_hub` + `GET /api/agent/capability-hub`（`settings.manage`，只读）
  - 聚合：生产后端 / ops_enhance / 共用人格 surfaces / 学习流水线计数 / 安全锁（proposal_only、禁 auto_publish、禁平台自动提交）/ next_actions
  - Web：`renderAgent` 面板 `data-agent-capability-hub`；Swift：`AgentCapabilityHub*` + `capabilityHubSection`
  - 目标感知：Agent 页读作「执行 + 进化中枢」，而非模型中转设置；Deep Hermes 执行中枢仍可继续加深
- **受控执行计划（governed workbench plan）**
  - 后端：`DiagnosisService.plan_work_item_execution` / `apply_work_item_execution_plan`
    - 规则优先：`verify → draft → review → handoff → record_result → learn`
    - 可选 Hermes hybrid：`HermesCapabilityClient.plan_governed_execution`（`ops_enhance` / `enhance=true`）
    - 硬约束：`auto_executable=false`、`platform_auto_submit=false`、proposal_only 学习；handoff / result_backfill / review 强制 `owner=human`
  - API：`POST /api/commerce/workbench/plan`（按资源 `manage` 权限；审计不写草稿正文）
  - 持久化：计划摘要嵌套写入 `ai_suggestion.execution_plan`（列表/详情 reload 可读）；响应另带顶层 `execution_plan`
  - 能力中枢：`execution` 块 + next action `run_workbench_plan`
  - Web：详情 `data-execution-plan` / 按钮 `data-workbench-plan` / hub `data-agent-execution`
  - Swift：`CommerceWorkbenchExecutionPlan*` + 列表/详情「执行计划」；hub 受控执行摘要
  - 测试：`ExecutionPlanTests` + hermes/agent_context/client_parity 覆盖；**不**自动提交平台
  - **运行时 Skill/记忆命中反馈（2026-07-15）**
    - `AgentSkill` / `AgentMemory`：`hit_count` + `last_hit_at`（仅计数，不改 content/enabled）
    - `record_skill_hits` / `record_memory_hits`；`build_shared_agent_context(..., record_hits=)`
    - 自动回复 `MessageBuilder` 与工作台 `plan_work_item_execution` 记录命中
    - 能力中枢 `evolution_feedback` + 执行计划嵌套 `runtime_hits`
    - Web：`data-evolution-feedback` / `data-runtime-hits`；Swift 解码并轻量展示
    - **不** auto_publish、**不**自动提交平台

  - **执行计划 step-status runtime（受控推进）**
    - 步骤状态：`pending|active|done|skipped|blocked` + 进度 `progress.percent`
    - 事件驱动：`plan_created` / `draft_ready` / `handoff_confirmed` / `result_recorded` / `learning_captured` / `manual_advance`
    - 内部推进 API：`POST /api/commerce/workbench/advance`（仅 Agent 内部步骤；**拒绝** handoff/record_result 强制完成）
    - 半自动确认 / 结果回填自动同步进度；**永不**自动提交平台
    - Web：进度条 + 步骤状态 pill + `data-workbench-advance`
    - Swift：顶层 `executionPlan` + 进度/状态 pill + 详情/列表「推进内部步骤」
  - **Agent-owned step 真实执行（rules-first）**
    - `advance` 对 `verify`：内部核验举证/事实，写 `internal_note` + readiness，记录 runtime hits
    - `advance` 对 `draft`：`suggest_work_item` 生成/刷新草稿，必要时置 `draft_ready`
    - `advance` 对 `learn`：proposal-only feedback/proposal/memory 候选（禁用态，永不 auto_publish）
    - 响应附带 `step_execution` / `execution_plan.last_execution` 结果摘要；审计不含 draft body
    - 确认交接在学习回流后同步 `learning_captured` 进度（与结果回填对齐）
    - Web toast / Swift `statusMessage` 展示执行结果，仍永不平台提交
  - **run-until-human 内部流水线（2026-07-15）**
    - `DiagnosisService.run_work_item_execution_until_human`：连续执行 Agent 拥有步骤（verify/draft…），在 `review` / `handoff` / `record_result` / `owner=human` 前停下
    - `POST /api/commerce/workbench/advance` 支持 `mode=until_human|single`（默认 single 兼容旧客户端）；`ensure_plan` / `max_steps`；审计含 mode/stop_reason，**不含** draft body
    - 缺计划时自动 `apply` 且 `seed_draft=False`，让后续 draft 步骤仍做真实生成
    - 响应：`steps_executed` / `stop_reason` / `stop_step` / `outcome_note` / `last_pipeline`；`platform_mutated=false`、`can_submit=false`
    - Web：详情主按钮「内部执行到人工」`data-workbench-run-until-human` + 可选「单步推进」
    - Swift：详情/列表「内部执行到人工」`runExecutionUntilHuman` + 单步推进；`statusMessage` 展示停因
    - **永不**平台写操作 / **永不**批量确认交接 / 学习仍 proposal-only
  - **Hermes 步骤辅助 + last_pipeline 表面（2026-07-15 续）**
    - `HermesCapabilityClient.assist_work_item_step`：初版仅 `verify`/`draft`（续 5 已扩 `learn`），JSON-only，fail-closed；禁止 handoff/submit/auto_publish
    - `DiagnosisService` verify/draft 规则优先，可选 Hermes 润色；**禁止**将缺举证升级为 ready；`hermes_assisted` 进入 `last_execution` / `steps_executed` / 审计（仍不含 draft body）
    - `run_until_human` 与单步 `advance` 均透传 `enhance`；能力中枢暴露 `hermes_step_assist` / `step_kinds_assisted` / `pipeline_summary` / `run_until_human`
    - Web：详情 `data-last-pipeline` + `data-human-gate`；Swift 详情同款「最近内部流水线 / 人工门禁」与 Hermes 辅助计数 toast
  - **last_execution 就绪度表面 + enhance-aware 客户端（2026-07-15 续 2）**
    - 嵌套 `execution_plan.last_execution` 持久化 `readiness` / 轻量 `verify` / `hermes_assisted`（reload 可见；审计仍无 draft body）
    - Web/Swift 详情「最近内部步骤」+ 核验就绪度 pill（ready/partial/blocked_evidence）；toast 带就绪度摘要
    - 客户端在 `ops_enhance` 开启时对 advance/until_human **显式传 `enhance=true`**（关则省略，服务端用配置默认）
    - Goal 5 / Goal 2 仍记 **[~]**：执行反馈表面加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **last_execution 学习闭环表面（2026-07-15 续 3）**
    - `last_execution.learning`：proposal/feedback/memory id 轻量表面（`proposal_only`，无草稿正文）
    - `result_recorded` / `learning_captured` / `handoff_confirmed` 进度同步写入可重载 `last_execution`
    - Web/Swift 详情：学习沉淀条、learn 步「沉淀学习提案」CTA、toast 露出提案号
    - Goal 5 / Goal 2 仍记 **[~]**：闭环表面加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **结果回填后一键沉淀学习提案（2026-07-15 续 4）**
    - `DiagnosisService.capture_work_item_learning`：显式 proposal-only 学习捕获；已有表面则复用（`force` 可强制）
    - `POST /api/commerce/workbench/capture-learning`：资源 manage 权限；审计 ids，不含草稿/结果正文
    - 无草稿/结果备注也可仅靠结果阶段提示；`result_note` 进入提案正文；永不 auto_publish / 平台提交
    - 嵌套 `execution_plan.last_execution` 在 capture 后落库，二次调用返回 `already_captured`
    - Web：详情 `data-workbench-capture-learning`「一键沉淀学习提案」；结果 toast 提示可沉淀
    - Swift：详情/列表 capture CTA + `CommerceWorkbenchCaptureLearningRequest`；详情 `liveItem` 即时刷新学习表面（`onReload` 同步列表）
    - 验证：`ExecutionPlanTests.test_capture_work_item_learning_after_result` + `CommerceHTTPTests.test_workbench_capture_learning_is_manager_only_and_never_submits` + parity + `swift build` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：学习闭环产品化加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **Hermes learn 步骤辅助（2026-07-15 续 5）**
    - `HermesCapabilityClient.assist_work_item_step` 扩展支持 `verify`/`draft`/`learn`；learn schema：`title`/`rationale`/`proposed_content`/`memory_title`/`memory_content`/`outcome_note`；仍拒绝 handoff/submit
    - `DiagnosisService._execute_learn_step`：规则沉淀优先，可选 Hermes 润色提案字段；异常 fail-closed 回落模板；`hermes_assisted` 写入 outcome / `last_execution`
    - `_capture_workbench_learning(..., hermes_assist=)`：可覆盖标题/理由/正文/记忆候选，**始终**追加安全约束与「Hermes 辅助输出未自动发布」；提案 `pending_review`，记忆 `enabled=False`；永不 auto_publish / 平台提交
    - 能力中枢 `step_kinds_assisted=["verify","draft","learn"]`；Web/Swift 文案「Hermes verify/draft/learn」
    - 验证：`HermesCapabilityClientTests.test_assist_work_item_step_learn_schema_and_rejects_handoff` + `ExecutionPlanTests.test_learn_step_hermes_assist_proposal_only_fail_closed` + agent_context / diagnosis / commerce / parity + `swift build` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：Deep Hermes 步骤辅助加深到 learn；全量 runtime 与经营产品化仍可继续

  - **工作台 learn 触发词沉淀与二次命中排序（2026-07-15 续 6）**
    - `DiagnosisService._infer_workbench_skill_triggers`：从 Hermes assist / 标题理由 / 证据标签 / 资源类型默认词推断 `trigger_phrases`
    - `_capture_workbench_learning`：提案 evidence + memory metadata 写入触发词；rationale 追加「建议触发词…」；仍 `pending_review`、`proposal_only`、`auto_publish=false`
    - `AgentGovernanceService.publish_proposal` skill 路径：作者 payload 无触发词时从 evidence 合并；显式 publish 默认 `enabled=True`
    - Hermes learn schema 可选 `trigger_phrases` 字段（供人工发布后二次命中排序）
    - 发布后 `MessageBuilder.select_relevant_skills` 对相似查询优先命中该 SOP Skill
    - 验证：`ExecutionPlanTests.test_workbench_learning_infers_trigger_phrases_for_publish` + `AgentGovernanceTests.test_publish_skill_merges_evidence_trigger_phrases` + hermes_learning / diagnosis / commerce / parity + `swift build` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理排序闭环加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **二次处理草稿注入已发布 Skill SOP（2026-07-15 续 7）**
    - `apply_persona_to_workbench_suggestion`：对 trigger 命中的已启用 Skill 注入 `【命中已发布 Skill SOP】` 到草稿；internal_note 标注「二次处理命中 Skill」；`shared_persona.skill_sop_injected` / `top_skill_name` 可观测
    - 仅草稿/建议层注入，**永不** auto_executable / 平台提交；记忆块 `【须遵守的店铺口径/记忆】` 仍保留
    - 闭环：learn 推断 trigger → 人工审核发布 → 同类单据 suggest 优先命中并带出 SOP 正文
    - 验证：`SharedAgentContextTests.test_apply_persona_annotates_workbench_draft_without_auto_execute` + `ExecutionPlanTests.test_published_workbench_skill_shapes_second_handling_draft` + diagnosis / agent_context / governance / commerce / parity + `swift build` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理更快更稳产品闭环加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **二次处理 Skill SOP 命中 UI 表面（2026-07-15 续 8）**
    - 工作台详情显式展示「二次处理命中」，而不只埋在草稿正文：`shared_persona.skill_sop_injected` 为权威开关，`top_skill_name` 为命中 Skill 名
    - Web：`workbenchDetailPanel` → `.workbench-second-hit` + `data-skill-sop-injected` + 紫色 pill「二次处理命中」；未注入时 muted 说明「本轮未注入 Skill SOP 正文…」
    - Swift：`CommerceWorkbenchSharedPersona.skillSopInjected` / `topSkillName`；`sharedPersonaBlock` 同步 pill 文案与安全提示（仅建议不自动提交平台）；故意不依赖 `top_skill_id` 解码，避免类型漂移
    - 硬约束不变：展示层只读观测，**永不** auto_submit / 平台写接口；草稿正文仍不进审计
    - 验证：`ClientAPICoverageTests.test_workbench_detail_panel_parity` + agent_context / diagnosis / commerce / agent_governance + `swift build --product PDDOperations` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理「看得见」的产品闭环已补；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **列表行 / AI建议反馈二次命中表面（2026-07-15 续 9）**
    - 列表不点详情也能看到二次命中：Web `workbenchSecondHitChip` → `.workbench-second-hit-chip`；Swift 列表 `workbenchSecondHitLabel` + `workbench-second-hit-chip`
    - AI 建议反馈显式带出命中：Web toast `AI建议已生成 … · 二次处理命中 {skill}`；Swift 列表/详情 `statusMessage` 同步
    - 权威字段仍为 `shared_persona.skill_sop_injected` / `top_skill_name`；无命中时保留「已生成建议」
    - 硬约束不变：仅展示与反馈，不 auto_submit / 不平台写；草稿正文不进审计
    - 顺手修复 Web `renderOrders` 模板字面量缺 `}` 的语法破损（`commerceSafetyNotice()${...}`）
    - 验证：`ClientAPICoverageTests.test_workbench_detail_panel_parity` + client_parity / agent_context / diagnosis / commerce / agent_governance + `swift build --product PDDOperations` 通过
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理扫视与反馈闭环加深；Deep Hermes 全量 runtime 与经营产品化仍可继续

  - **概览 Agent 条露出进化反馈 / 二次处理（2026-07-15 续 10）**
    - Dashboard `agentOpsStrip` / `dashboardAgentOpsStrip` 不只展示后端/执行/人格/学习计数，还直接露出 `evolution_feedback`
    - Web：`agentOpsEvolutionSummary` → `.agent-ops-evolution` + `data-dashboard-evolution` / `data-evolution-feedback`；紫色 pill「二次处理 / 进化」+ Skill/记忆命中 + 热门 Skill/记忆
    - Swift：同一 `capabilityHub.evolutionFeedback` 在概览条展示命中总数、热门项与「二次处理更快」提示；`dashboard-evolution-feedback`
    - 文案统一：命中=注入/选用次数，不等于平台成功；永不 auto_publish / 永不自动提交平台
    - 验证：`ClientAPICoverageTests.test_dashboard_agent_ops_strip_parity` + node --check + agent_context + `swift build --product PDDOperations`
    - Goal 5 / Goal 1 仍记 **[~]**：经营可见性加深；Deep Hermes 全量 runtime 与整平台完成仍未关

  - **工作台二次处理命中筛选 + 概览深链（2026-07-15 续 11）**
    - 处理台筛选在阶段维之外增加 `second_hit` / `ai_suggested`：只读扫视「已注入 Skill SOP」与「已有 AI 建议」单据
    - Web：`workbenchItemHasSecondHit` / `filterWorkbenchItems` + 紫色 `chip-purple`；概览进化条「查看二次处理命中」→ `data-workbench-filter=second_hit`
    - Swift：`workbenchItemHasSecondHit` / `filteredWorkbenchItems` + `workbench-filter-second-hit`；`preferredWorkbenchFilter = "second_hit"` 深链
    - 硬约束不变：筛选仅列表过滤，不批量 confirm/result/平台写；二次处理仍依赖审核发布 Skill
    - 验证：`test_dashboard_agent_ops_strip_parity` + `test_workbench_detail_panel_parity` + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理从「看得见」到「筛得出来」；Deep Hermes 全量 runtime 与整平台完成仍未关

  - **工作台协作分层筛选 + 诊断深链（2026-07-15 续 12）**
    - 处理台筛选增加三层协作键：`tier_auto` / `tier_semi_auto` / `tier_human_ai`（`tier_*` 前缀，避免与 `workflow_status` 碰撞）
    - 分层解析：`item.collaboration_tier || ai_suggestion.collaboration_tier || execution_plan.collaboration_tier`
    - Web：`workbenchItemCollaborationTier` + 筛选条计数芯片（绿/橙/紫 tone）；诊断 `diagnosisRoute` 带 `collaboration_tier` 时落到对应分层
    - Swift：同名 helper + `filteredWorkbenchItems` / `workbenchFilterBar`；`diagnosisRoute(... collaborationTier:)` 深链
    - 硬约束不变：仅列表过滤与深链，不批量 confirm/result/平台写；三层协作是产品法，不改变执行权限
    - 验证：`test_workbench_detail_panel_parity` 协作分层断言 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 仍记 **[~]**：三层协作从标签可见到可筛选；Deep Hermes 全量 runtime 与整平台完成仍未关

  - **处理台筛选空态 + 概览协作分层深链（2026-07-15 续 13）**
    - 处理台在「源队列有单据但当前筛选为 0」时区分空态：说明当前筛选标签、源队列条数，CTA「查看处理中 / 查看全部」（可选人工+AI）
    - Web：`workbenchFilterLabel` / `workbenchFilterEmpty` + `data-ops-empty=workbench-filter-empty`；搜索无匹配单独 `workbench-search-empty`
    - Swift：`workbenchListEmptyView` / `workbenchFilterEmptyView` + a11y `workbench-filter-empty`
    - 概览运营待办中枢：commerce summary 增加开放队列分层计数 `workbench_tier_auto|semi_auto|human_ai`；处理台副文案露出分层；`human_ai>0` 时增加「人工+AI 处理台」卡片深链 `tier_human_ai`
    - 硬约束不变：仅只读筛选与导航深链，不批量 confirm/result/平台写
    - 验证：`test_workbench_detail_panel_parity` 筛选空态/分层深链断言 + `test_commerce_api` summary 权限掩码 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：协作分层从可筛选到空态可理解与概览可直达；Deep Hermes 与整平台完成仍未关

  - **售后 KPI 分层表面 + 搜索空态对齐（2026-07-15 续 14）**
    - 售后中心 KPI 条不只报总数：`处理中` 副文案露出开放队列协作分层（人工+AI / 半自动 / 自动）；可点击深链到处理台 `open`
    - `workbench_tier_human_ai > 0` 时额外露出 **人工+AI** KPI 卡，深链 `tier_human_ai`；文案明确「只读筛选深链 · 不自动提交平台」
    - Web：`commerceKPIs` → `.commerce-kpi-link` / `.commerce-kpi-human` + `data-workbench-filter`
    - Swift：`CommerceSummaryStrip` 同步深链（`commerce-kpi-workbench-open` / `commerce-kpi-workbench-human-ai`）；`enableWorkbenchDeepLinks` 可关
    - 处理台空态三分：源空 / 筛选空 / 搜索空（`workbench-search-empty`）；搜索压空时 CTA 清空搜索语境，不批量提交平台
    - 硬约束不变：KPI 与空态均为只读导航/扫视，不 confirm/result/平台写
    - 验证：`test_workbench_detail_panel_parity` KPI/搜索空态断言 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：分层从概览待办到售后 KPI 同源可达；Deep Hermes 与整平台完成仍未关

  - **处理中 open 同源 + 待回填表面（2026-07-15 续 15）**
    - 修复 KPI/中枢「处理中」与工作台筛选 `open` 不一致：`work_items_in_progress` 对齐 open 队列（含 `new`），并显式返回 `work_items_open`
    - 新增 `workbench_awaiting_official`：开放队列中待官方结果回填计数；KPI/运营待办中枢可深链 `awaiting_official`
    - Web：`commerceKPIs` 待回填卡 `.commerce-kpi-awaiting`；概览中枢「待官方回填」
    - Swift：`CommerceSummary.workItemsOpen` / `workbenchAwaitingOfficial` + `openWorkbenchCount`；`commerce-kpi-workbench-awaiting`
    - 权限掩码：跨资源权限不全时 `work_items_open` / `workbench_awaiting_official` 一并归零
    - 硬约束不变：仅只读计数与筛选深链，不批量 confirm/result/平台写
    - 验证：`test_workbench_detail_panel_parity` open/awaiting 断言 + `test_commerce_api` 权限掩码 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：处理中数字可信、待回填可直达；Deep Hermes 与整平台完成仍未关

  - **二次处理命中 / AI建议 open 队列计数与深链（2026-07-15 续 16）**
    - `commerce_service.summary()` 对开放队列有界扫描 `ai_suggestion_json`：返回 `workbench_second_hit`（`shared_persona.skill_sop_injected`）与 `workbench_ai_suggested`（非空建议）
    - 语义与列表筛选 `second_hit` / `ai_suggested` 对齐；失败关闭解析；不落库新列、不平台写
    - 权限掩码：跨资源权限不全时两计数与其他 workbench 聚合一并归零
    - Web：KPI `.commerce-kpi-second` / `.commerce-kpi-ai`；中枢卡；进化条按钮带队列计数并可深链 `ai_suggested`
    - Swift：`CommerceSummary.workbenchSecondHit` / `workbenchAiSuggested`；`CommerceSummaryStrip` + 中枢 + 进化条同构深链
    - 硬约束不变：仅只读计数与筛选深链，不批量 confirm/result/平台写；命中≠平台成功
    - 验证：`test_workbench_detail_panel_parity` second/ai 断言 + `test_commerce_api` 权限掩码 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：二次处理从「可筛选」到「概览/KPI 可知有多少」；Deep Hermes 与整平台完成仍未关

  - **二次命中 ↔ 运行时命中对比表面（2026-07-15 续 17）**
    - `commerce_service.summary()` 开放队列扫描扩展 `workbench_runtime_hits`：`plan/runtime_hits` 或 `shared_persona.runtime_hits` 有 Skill/记忆记录即计；与列表扫视同源语义；失败关闭解析；不落库新列、不平台写
    - 权限掩码：跨资源权限不全时 `workbench_runtime_hits` 与其他 workbench 聚合一并归零
    - Web：处理台 `workbenchEvolutionContrastStrip`（列表同源二次命中↔运行时命中对照 + 开放队列 totals）+ 详情 `data-second-runtime-contrast`；概览 Agent 进化条露出开放队列运行时命中单据数
    - 修复：补 `commerceSummary()` 并写入 `state.commerceSummary`；`workbenchLayout` 显式透传 summary，保证对比条开放队列 totals 可用；仪表盘 `dash.commerce` 同步缓存
    - Swift：`CommerceSummary.workbenchRuntimeHits` + 处理台 contrast strip / 详情 a11y + 概览进化条同构文案
    - 硬约束不变：仅只读对照与筛选扫视，不 confirm/result/平台写；命中≠平台成功；无独立 runtime KPI 卡（避免堆叠）
    - 验证：`test_workbench_detail_panel_parity` second/runtime contrast + commerceSummary wiring + `test_commerce_api` 权限掩码 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：二次处理从「可知数量」到「二次命中 vs runtime_hits 可对照」；Deep Hermes 与整平台完成仍未关

  - **运行时命中可筛选 / 深链（2026-07-15 续 18）**
    - 处理台筛选新增 `runtime_hits`：与列表扫视 / summary `workbench_runtime_hits` 同源语义（`plan.runtime_hits` 或 `shared_persona.runtime_hits` 有 Skill/记忆记录）
    - Web：`filterWorkbenchItems` + 筛选条 chip `运行时命中`（`.chip-runtime`）+ 对比条「筛运行时命中」+ 概览进化条 `data-workbench-filter=runtime_hits` 深链
    - Swift：`filteredWorkbenchItems` / filter label / chip + a11y `workbench-filter-runtime-hits` + 对比条按钮 + Agent 进化条 `preferredWorkbenchFilter = "runtime_hits"`；`SharedPersona.runtimeHits` 解码补齐，列表判定与后端 fail-closed 对齐
    - 硬约束不变：仅只读筛选与深链，不 confirm/result/平台写；命中≠平台成功；不新增独立 runtime KPI 卡
    - 验证：`test_workbench_detail_panel_parity` runtime_hits filter/deep-link 断言 + node --check + related unittests + `swift build`
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：二次处理从「可对照」到「runtime_hits 可筛可直达」；Deep Hermes 与整平台完成仍未关

  - **列表行 runtime_hits chip（2026-07-15 续 19）**
    - 目标：不点详情也能扫到「运行时命中」，与二次处理命中 chip 并列；扫视层补齐 second_hit ↔ runtime_hits 对照
    - Web：`workbenchRuntimeHitsChip` + `workbenchListEvolutionChips`；列表「类型/单号」列同时可露二次命中 + 运行时命中；无命中但有 AI 建议时仍显示「已生成建议」；搜索可命中 runtime skill/记忆名
    - Swift：`workbenchRuntimeHitsLabel` + 列表 `workbench-runtime-hits-chip` a11y；绿色文案；help 强调 plan/runtime_hits 有记录 ≠ 平台成功
    - 样式：`.workbench-runtime-hits-chip` / `.pill.green`；筛选 chip 仍用既有 `.chip-runtime`
    - 硬约束不变：仅只读扫视与筛选，不 confirm/result/平台写；命中≠平台成功；不新增独立 runtime KPI 卡
    - 验证：`test_workbench_detail_panel_parity` list-chip 断言 + `ClientAPICoverageTests` 全绿 + `node --check` + `swift build --product PDDOperations`
    - Goal 5 / Goal 2 仍记 **[~]**：二次处理从「可筛可直达」到「列表一眼可见 runtime_hits」；Deep Hermes 全量 runtime 与整平台完成仍未关
  - **列表行 dual-hit「同时命中」（2026-07-15 续 20）**
    - 目标：二次处理命中 + 运行时命中同时存在时，列表合并为一枚 **「同时命中」** chip，避免双行堆叠；仅单信号时仍分别显示二次/运行时 chip
    - Web：`workbenchDualHitChip` 优先于 `workbenchListEvolutionChips` 单独 chip；`data-dual-hit` + top skill / skill·记忆计数 title；不等于平台成功
    - Swift：`workbenchItemHasDualHit` / `workbenchDualHitLabel` + 列表 `workbench-dual-hit-chip` a11y；紫绿混合语义；help 强调 SOP 注入 + runtime_hits 同时具备
    - 样式：`.workbench-dual-hit-chip`（紫→绿轻渐变边框/底）
    - 硬约束不变：filter-only 扫视，不改 second_hit / runtime_hits 筛选语义；不 confirm/result/平台写；不新增 KPI 卡
    - 验证：`test_workbench_detail_panel_parity` dual-hit 断言 + `node --check` + `ClientAPICoverageTests` + `swift build --product PDDOperations`
    - Goal 5 / Goal 2 仍记 **[~]**：二次/运行时对照从「并列可见」到「双命中合并扫视」；Deep Hermes 全量 runtime 与整平台完成仍未关
  - **列表行 last_pipeline / Hermes 脉冲（2026-07-15 续 21）**
    - 目标：详情已有 `data-last-pipeline` / Hermes 辅助，列表补齐只读脉冲；不点详情也能扫到「内部流水线 / 最近步骤 / 停人工 / Hermes」
    - Web：`workbenchPipelineMeta` + `workbenchPipelinePulseChip` 挂在 `workbenchListEvolutionChips`；`data-last-pipeline-pulse` + mode/stop/hermes title；搜索可命中 step kinds / Hermes
    - Swift：`workbenchPipelinePulseLabel` + 列表 `workbench-pipeline-pulse-chip` a11y；蓝色文案；help 强调永不提交平台、Hermes 仅步骤辅助
    - 样式：`.workbench-pipeline-pulse-chip`（蓝色轻底）
    - 硬约束不变：只读扫视；不 confirm/result/平台写；不新增概览 KPI 卡；不改筛选语义
    - 验证：`test_workbench_detail_panel_parity` pipeline-pulse 断言 + `node --check` + `ClientAPICoverageTests` + `swift build --product PDDOperations`
    - Goal 5 / Goal 2 仍记 **[~]**：执行反馈从「详情可见」到「列表扫视」；Deep Hermes 全量 runtime 与整平台完成仍未关
  - **有流水线 / 停人工筛选（2026-07-16 续 22）**
    - 目标：列表脉冲从「看得见」到「筛得出来」；`has_pipeline` / `waiting_human` 只读筛选，对齐 second_hit / runtime_hits 模式
    - Web：`workbenchItemHasPipeline` / `workbenchItemWaitingHuman` + filter bar 蓝色 chip + 对比条快捷按钮「筛有流水线 / 筛停人工」
    - Swift：同名 helper + `filteredWorkbenchItems` / `workbenchFilterBar` a11y `workbench-filter-has-pipeline` / `workbench-filter-waiting-human`
    - 样式：`.chip-pipeline`；不新增概览 KPI / summary 字段（客户端列表计数即可）
    - 硬约束不变：filter-only；不 confirm/result/平台写；命中≠平台成功
    - 验证：`test_workbench_detail_panel_parity` pipeline-filters 断言 + `node --check` + `ClientAPICoverageTests` + `swift build --product PDDOperations`
    - Goal 5 / Goal 2 仍记 **[~]**：执行反馈从「列表扫视」到「可筛选门禁队列」；Deep Hermes 全量 runtime 与整平台完成仍未关


  - **学习提案列表可达性（2026-07-16 续 23）**
    - 目标：从概览/处理台「学习已生成」直达 Learning，并带上状态筛选 + 聚焦提案，而不是裸 nav
    - Web：`proposalStatusFilter` / `focusProposalId` + `data-proposal-filter` / `data-proposal-id` 深链；Learning 页提案区上移并支持 filter chips / focus banner
    - Swift：`LearningLaunchPreference` + 学习页 filter chips / focus；概览待审卡写 `pending_review`
    - 硬约束：proposal-only · 永不 `auto_publish`；客户端筛选，不静默发布
    - Goal 5 / Goal 2 仍记 **[~]**

  - **概览去堆叠 / 信息架构收敛（2026-07-16 续 24）**
    - 用户反馈：主页概览「什么都接入、板块重叠、不美观」——从功能堆叠改回运营平台首屏
    - 结构：`业务概览` 页头 + 轻量状态轨 → **单一主表面**（今日待办 → 经营健康 → 紧凑 Agent 脉冲）→ 诊断与行动 / 告警 → 质量与同步元信息条 → 趋势 / 店铺表
    - Web：去掉双卡片堆叠感；`qualitySyncPanel` 收成单条 meta strip；`agentOpsStrip` 深链上移标题行、进化说明压缩；主表面分割线与间距统一
    - Swift：同构主表面（待办 / Divider / 健康 / Agent）；质量区从 GroupBox 双栏收成紧凑 strip；Agent 脉冲去重复长文
    - 保留：待办中枢深链、三层协作、不造假分、禁 auto_publish / 禁平台自动提交、二次处理命中可达
    - **不再继续堆 KPI / 不再把设置项搬进概览**；明细下沉处理台 / 店铺表 / Agent 页
    - 验证：`node --check web/app.js` + `python3 -m unittest tests.test_client_parity -q`（19）+ `swift build --product PDDOperations`
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**：首屏可读性收敛，整平台与 Deep Hermes 完成仍未关

  - **概览再收敛 + 学习提案深链补齐（2026-07-16 续 25）**
    - 用户再次反馈：概览仍像「什么都接入的四不像 / 重叠 / 不美观」
    - 主表面改为 **今日待办 hero** + 次级 `dashboard-pulse-rail`（经营健康 KPI 缩小 + Agent 脉冲更密）；进化文案只保留一行 headline
    - Swift 质量与同步从 GroupBox 双迷你看板改为与 Web 同构的 **inline meta strip**（`shop-quality-panel` / `data-sync-strip`），完整快照表不再占首屏
    - 续 23 补齐：处理台「打开提案 #N / 审核待审提案」；诊断空态与运营引导学习入口统一 `pending_review` 深链（Web + Swift）
    - 测试：`test_learning_proposal_deep_link_parity` + overview primary-surface / pulse-rail 断言
    - 验证：`node --check web/app.js` + `python3 -m unittest tests.test_client_parity -q` + `swift build --product PDDOperations`
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨

  - **Learning 运行时命中反馈闭环（2026-07-16 续 30）**
    - 目标：学习页不只审核/启用，还要看见「发布 → 启用 → hit_count」是否接到处理台二次/运行时命中
    - Web：`runtimeHitMeta` + `data-learning-evolution-loop` 指标条；Skill/记忆「运行时命中」列与处理台 `second_hit` / `runtime_hits` 深链；Agent Skills 表同步 hit 列；cache bust `learning-30`
    - Swift：`AgentSkill` / `AgentMemory` 解码 `hit_count`/`last_hit_at`；Learning 闭环条 + skills/memories 命中文案与 deep link（`navigatePDD`）
    - 校验：`test_learning_runtime_hit_feedback_parity` + node --check + swift build
    - Goal 5 / Goal 2 / Goal 1 仍记 **[~]**：闭环从「可筛可对照」到「学习页可见命中反馈」；Deep Hermes 全量 runtime 与整平台完成仍未关

  - **发布产物可回链 + 下一步命中验证（2026-07-16 续 31）**
    - 目标：显式发布后运营能立刻知道「写进了哪个 Skill/Prompt/知识」，并跳到运行时命中 / 处理台二次命中验证，而不是只 toast「已发布」
    - 后端：`publish_proposal` 回写 `target_resource_id`，返回 `published_resource_summary`（id/name/type/enabled/hit_count）
    - Web：发布 toast 含资源号；已发布提案行 `data-proposal-published` + 滚到 Skill 命中 / 二次命中深链；cache bust `learning-31`
    - Swift：`LearningPublishResponse` + 已发布 meta / 二次命中 deep link；筛选聚焦 published
    - 校验：`test_publish_skill_merges_evidence_trigger_phrases` 加强 + `test_learning_publish_resource_next_step_parity` + node/swift
    - Goal 5 / Goal 2 仍记 **[~]**：闭环从「命中可见」到「发布产物可回链验证」；Deep Hermes 全量 runtime 与整平台完成仍未关





  - **概览美学与层级再收敛（2026-07-16 续 26）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——不是缺功能，是层级仍像多块迷你看板叠放
    - **今日待办** 成为唯一英雄；`dashboard-pulse-rail` 收成轻量脉搏：经营健康改为 4 个 pulse metric（不再用大 KPI 卡），Agent 收成一行 dense strip + 一行进化 headline
    - 质量/同步进一步压成 footer meta line（店铺质量区 + 数据同步透明同一薄条），明细继续下沉店铺表
    - Web：`health-metric` / `agent-ops-line` / `quality-meta-line`；Swift：`healthPulseMetric` + compact `dashboardAgentOpsStrip` + `qualityMetaCluster`/`syncMetaCluster`
    - 深链与护栏保留：二次处理命中 / AI建议 / 运行时命中 / 学习 pending_review；禁 auto_publish / 禁平台自动提交；不造假分
    - 验证：`node --check web/app.js` + `python3 -m unittest tests.test_client_parity -q`（20 OK）+ `swift build --product PDDOperations`
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨


  - **概览去四不像 / 唯一英雄面（2026-07-16 续 27）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是 hero 与 pulse 仍被包进同一大卡，健康像迷你 KPI 墙、质量/同步仍像双栏看板
    - **结构**：页头 + 状态轨 → **今日待办唯一英雄卡** → **扁平脉搏条**（经营健康 inline 四指标 + Agent 单行含进化）→ 诊断与行动（无告警时不占侧栏）→ 质量/同步安静单行 → 趋势 / 店铺表
    - Web：`hero-only` 主表面；`health-inline` 取代 health-metric 卡墙；Agent 进化并入 `agent-ops-line`；`quality-meta-line.single`；诊断区去掉「诊断共用人格」堆叠；cache bust `overview-27`
    - Swift：`opsTodoHub` 单独 elev；pulse rail 独立轻容器；`healthInlineMetric`；Agent/质量单行；诊断 persona strip 下沉
    - 硬约束不变：不造假分、禁 auto_publish、禁平台自动提交、二次/AI/运行时深链保留
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨

  - **概览去四不像 / 行动优先去重叠（2026-07-16 续 28）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是告警/诊断双栏、质量 chip 墙、Agent 按钮农场与待办英雄抢首屏
    - 层级：标题 → 轻状态轨 → 冷/静引导 → **今日待办唯一英雄** → 轻脉搏（健康+Agent 单行）→ **今日行动**（有开放待办时不堆 findings）→ 趋势/店铺 → 质量/同步脚注
    - Web：`compact-actions`；质量脚注 `quiet-line footnote`；Agent 深链只在有命中时露出；cache bust `overview-28`
    - Swift：同序；`diagnosisMainColumn` 有 actions 时不再并列 findings；告警侧栏移出概览；`syncMetaCluster` 摘要化
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨


  - **概览去四不像 / 唯一英雄合面（2026-07-16 续 29）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是「今日待办」与「今日行动」仍是两张独立卡，脉搏/Agent 也像迷你控制台
    - **结构**：页头 + 无框状态轨 → **唯一英雄面（今日待办卡 + 内嵌今日行动）** → **无框脉搏元信息**（经营健康 + Agent 单行）→ 趋势/店铺表 → 质量/同步脚注
    - Web：`hero-only.unified` + `hero-actions-inline`；`dashboard-pulse-rail.bare`；Agent `bare` 扫视行；cache bust `overview-29`

  - **概览去四不像 / 唯一英雄合面（2026-07-16 续 29）** 落地补充：
    - Swift：`opsTodoHub` 与 `heroActionsInline` 同卡；`diagnosisMainColumn` 去重复标题/运行诊断；脉冲区去背景框
    - 硬约束不变：不造假分、禁 auto_publish、禁平台自动提交、二次/AI/运行时/学习深链保留；告警仍只在待办入口
  - **概览去四不像 / 运营首屏去堆叠（2026-07-16 续 32）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是优先级卡墙 +「今日待办/今日行动」双叙事 + 状态轨按钮农场 + Agent 密字段仍像多块迷你看板
    - **单一英雄**：`今日运营` 主表面 = 优先级 chips + 一条「优先处理」队列；去掉第二块行动看板叙事
    - 状态轨改为纯 meta（链接降噪）；经营健康 / Agent 保持 bare 扫视行，Agent 默认只露学习+命中+门禁
    - Web：`overview-32` + `ops-priority-chip` + `overview-hero`；Swift：chip 化 `opsTodoCard` + 同文案；cache bust `overview-32`
    - **不再继续往概览堆 KPI / 设置项**；明细下沉处理台 / 店铺表 / Agent 页
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨

  - **概览去四不像 / 单一工作面（2026-07-16 续 34）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是页内双标题 + 状态轨按钮农场 + 工具栏多主按钮 + Agent 控制台感仍像多块迷你看板叠放
    - **结构**：轻工具栏（仅「运行诊断」主按钮，运行控制收进菜单）→ 纯 meta 状态行 → **今日运营唯一英雄**（优先级 chips + 优先处理队列）→ **一行扫视**（经营健康 + Agent 短语）→ 趋势/店铺表（同步评分下沉店铺区）→ 质量/同步脚注
    - Web：`overview-34`；去掉页内重复大标题；状态轨/Agent 链接降噪；cache bust `overview-34`
    - Swift：工具栏去「同步评分/启停」堆叠；状态轨去卡片描边；Agent 边框按钮改为无边框短语行；同步评分保留在店铺表现区
    - 硬约束不变：不造假分、禁 auto_publish、禁平台自动提交、二次/AI/运行时/学习深链与 parity 标记保留
    - Goal 1 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨

  - **概览去四不像 / 英雄内嵌上下文（2026-07-16 续 35）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是工具栏文案 + 游离状态轨 + 今日运营英雄 + 健康/Agent 扫视行仍像多块横条叠放
    - **结构**：轻工具栏（周期 + 运行诊断；运行控制收纳）→ **今日运营唯一抬升面**（标题 → 多店/质量上下文 → 优先级 chips → 优先处理 → 经营健康/Agent 脚注）→ 趋势/店铺表
    - Web：`overview-35`；状态轨不再独立成条；健康/Agent 收进英雄 footer；去掉页内「先清优先级…」重复 lead；cache bust `overview-35`
    - Swift：去掉页内双标题；`dashboardStatusRail` 移入 `opsTodoHub`；pulse 收进 primary surface
    - 硬约束不变：不造假分、禁 auto_publish、禁平台自动提交、二次/AI/运行时/学习深链与 parity 标记保留
    - Goal 1 / Goal 1.5 / Goal 2 / Goal 5 仍记 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨

  - **概览去四不像 / 单工作面优先级优先（2026-07-16 续 36）**
    - 用户再次反馈：主页「什么都接入、四不像、重叠、不美观」——根因是英雄内仍叠标题叙事 + 状态轨设置链 + chip 墙 + 优先处理 + 健康/Agent 脚注，观感仍像多块迷你看板
    - Web：`overview-36`——标题与多店/质量上下文同排；设置链 hidden 保 parity；优先级改为横向 pill；优先处理作为工作面主体；健康+Agent 仅底部分隔脚注；Agent 可见文案收为「执行与进化」
    - Swift：同构标题行布局；状态轨设置按钮视觉隐藏；Agent 标语收束
    - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；不做 overview 再堆新 KPI 卡
    - 验证：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`

  - **学习发布 → 知识库一键启用草稿（2026-07-16 续 33）**
    - 缺口：Swift 聚焦禁用知识行已有「启用草稿」；Web 仅有编辑表单勾选 + 学习页深链「去知识库启用草稿」，缺少列表一键启用
    - Web：`knowledgeActions` 对 focused + `enabled===false` 且非 product 显示主按钮「启用草稿」（`data-enable-knowledge` / `knowledge-enable-draft`）；`enableKnowledgeDraft` → `PATCH {enabled:true}` 后清 focus 并重载
    - 产品律：知识/平台规则发布后仍默认禁用，须显式启用；永不 auto_publish
    - 验证：`node --check web/app.js`；`pytest tests/test_client_parity.py -k "learning_publish or knowledge"`
    - Goal 5 仍记 **[~]**：publish→enable 闭环 Web 对齐；Deep Hermes 全量 runtime 未关

  - **概览再收敛 / 去迷你 KPI 墙（2026-07-16 续 37）**
    - 用户继续反馈主页「四不像 / 重叠 / 不美观」——健康四格 + Agent 行 + 质量同步脚注仍像多块迷你看板
    - Web：`overview-37`——经营健康收成一句短语；质量/同步脚注 hidden 保 parity；运行就绪时工具栏不再堆启停；副文案去掉「运营待办中枢」双叙事
    - Swift：同构健康短语；qualitySyncPanel 视觉隐藏；标题副文案「先清优先级」
    - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**
    - 验证：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`


  - **概览再收敛 / 工作清单优先（2026-07-16 续 38）**
    - 用户继续反馈主页「四不像 / 重叠 / 不美观」——优先级 chip 墙、优先处理队列、健康/Agent 脚注仍像多块迷你看板叠放
    - Web：`overview-38`——优先级收成紧凑 stat strip（非 KPI 卡墙）；「优先处理」成为英雄唯一叙事中心；健康+Agent 合并为一条 meta scan；默认隐藏无信号的 Agent 中枢按钮；cache bust `overview-38`
    - Swift：同构 compact priority strip + worklist 标题层级；健康/Agent 同脚注分隔；无信号时 Agent 中枢视觉隐藏
    - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；不做 overview 再堆新 KPI 卡
  - **概览只留优先处理工作面（2026-07-16 续 39）**
    - 用户反馈：主页「什么都接入、四不像、重叠、不美观」——续 38 仍有「今日运营 + 优先处理」双标题与 chip/工作清单/元信息叠层
    - Web：`overview-39`——英雄唯一标题改为「优先处理」；chip 收成右上角 quiet queue summary；去掉工作清单内重复 kicker；多店/质量/经营健康/Agent 合并为一条 footer scan；cache bust `overview-39`
  - **概览去叠层 / 文本队列 + 单短语页脚（2026-07-16 续 40）**
    - 用户反馈：主页仍「什么都接入、四不像、重叠、不美观」——续 39 仍有 chip 墙 + 工作清单 + 多店/健康/Agent 三段页脚叠层
    - Web：`overview-40`——优先级收成「数字+短标签」文本链接（告警/待办/售后/学习），不再 pill 墙；页脚多店·质量·经营健康·Agent 压成一条连续短语（隐藏 UPPERCASE kicker）；工作清单仍是唯一叙事面；cache bust `overview-40`
    - Swift：opsTodoHub 队列同为文本链接；footer 三块并成一条 HStack 短语扫描；不恢复 KPI/按钮农场
    - Goal 1 仍 [~]：美感与「像运营平台」继续迭代，不因此标 complete

  - **概览再收口 / 非零队列 + 更短页脚（2026-07-16 续 41）**
    - 用户仍反馈「什么都接入、四不像」：续 40 结构对了，但零值队列与页脚长句仍显杂
    - Web：`overview-41`——队列只显示非零项（待办始终保留为工作清单锚点）；页脚多店/质量压短（如 `3 店 · 运行 2/3`、`待接入 · 不造假分`）；健康指标短标签；Agent 安全 pill 仅异常时露出，`暂无运行时命中` 不再占位；cache bust `overview-41`
    - Swift：同构——`multiShopCompactLine`、非零 `opsQueueLink`、Agent 学习/进化/安全门禁静默化；parity 长文案仍 hidden 保留
    - Goal 1 仍 [~]：继续 worklist-first，不回 KPI 墙；Goal 1/1.5/2/5 不标 complete

    - Swift：同构——`opsTodoHub` 标题「优先处理」；status rail 下沉到 pulse footer；`heroActionsInline` 不再重复标题
    - 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；不做 overview 再堆新 KPI 卡
    - 验证：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`


---

- **概览露出执行/进化中枢（不只 Agent 页）**
  - Dashboard 读取同一 `GET /api/agent/capability-hub` 摘要
  - 与工作台「执行计划」、学习提案审核形成总览→处理→进化闭环入口
  - Goal 5 仍记 **[~]**：表面与受控规划已加深，Deep Hermes 全量 runtime 未关


## Goal 6：持续运营自动化

**目标**：形成长期自动运转能力。

范围：

- 定时诊断
- 异常告警
- 日报/周报
- 可扩展到飞书等入口
- 多店规模化策略

完成标准：

- [x] 系统可长期挂机运行（API 常驻 loop：自动拉店 + DSR 同步 + 每日定时诊断 + 日报）
- [x] 关键异常能主动找人（定时诊断高优 findings → warning 告警；一般可行动发现 → info；DSR 全失败 warning）
- [~] 多店扩展时策略与权限仍清晰（权限模型 + 多店策略可见性已补；飞书出站入口已落地，完整多入口产品化仍可扩展）

实现注记（2026-07-15）：

- 配置：`automation.auto_diagnosis_enabled`（默认 true）、`automation.auto_diagnosis_time`（默认 `08:30`）
- `server.app.maybe_run_scheduled_diagnosis`：每日一次、fail-closed 时间解析；调用 `diagnose_shop(shop_id=all, actor=scheduler, create_actions=True)`
- 学习提案仍走 `learning.enabled` / proposal_only；**永不**自动提交平台售后/工单
- 设置暴露：Web / Swift / PyQt `AutomationReportCard`；`GET /api/settings` + `GET /api/system/status`
- **多店策略与权限可见性**：`GET /api/system/status.multi_shop`（`build_multi_shop_ops_policy`）
  - 角色范围 / 授权店铺数 / 可见店铺 / 账号运行·就绪·阻断
  - 自动拉店 / 每日诊断 / 日报策略摘要
  - 明确 `start_all` / 诊断按店铺授权隔离；学习提案制；不自动提交平台
  - Web：概览紧凑条 + 自动化完整条（`multiShopPolicyStrip`）
  - Swift：`MultiShopPolicyPanel` 在 Dashboard + AutomationView
- **飞书出站通知入口（outbound-only）**
  - 配置：`notifications.*`（`feishu_enabled` / webhook / secret / 日报与告警开关 / `alert_min_severity`）
  - `utils/feishu_notify.py`：HTTPS 主机白名单、可选签名、fail-closed；`public_notification_settings` 永不回显 webhook/secret
  - 日报生成与关键告警（默认 warning+）可推送摘要；`POST /api/notifications/feishu/test` 需 `settings.manage`
  - Web / Swift 设置页「飞书通知入口」+ 多店策略条显示就绪态；**不**扩大平台写权限，**不**自动提交售后/工单
  - PyQt 冻结：不新增飞书 IA（仍可通过 API/config 配置）

---

## 9. 推荐执行顺序（先做什么）

按业务价值，不按技术炫技：

```text
Goal 0 方向冻结
   ↓
Goal 1 运营看板可见
   ↓
Goal 1.5 信息架构与多端统一（可与 Goal 1 并行）
   ↓
Goal 2 售后/工单工作台
   ↓
Goal 3 自动回复稳定
   ↓
Goal 4 诊断与行动闭环
   ↓
Goal 5 Hermes/自进化深接
   ↓
Goal 6 长期自动化
```

原因：

1. 先让你每天用得上（看见、处理）
2. 再保证自动回复不掉链子
3. 最后才把 Agent 进化能力做深  
否则容易继续停在「接了 Hermes 但没业务价值」。

---

## 10. 非目标（先不做/明确不做）

为了防止范围失控，以下暂不作为当前主目标：

1. 把系统做成通用万能 Agent 聊天壳
2. 让 AI 无审核自动改生产知识/策略
3. 伪造 DSR 或其他官方指标
4. 一开始就接过多外部 IM 通道而忽略拼多多主场景
5. 为了“接 Hermes”而牺牲发送安全与可审计性

---

## 11. 关键决策（后续实现前需拍板）

1. **Hermes 路线**  
   - A. Deep Hermes（推荐，如果你已重度使用 Hermes）  
   - B. Self-contained Hermes-style（更可控，工程更重）

2. **生产自动回复默认后端**  
   - 稳定优先：`builtin`  
   - 能力优先：Deep Hermes  
   - 可阶段性：生产 builtin，诊断/学习走 Hermes

3. **售后动作自动化边界**  
   - 哪些可自动  
   - 哪些必须半自动  
   - 哪些永远人工

4. **看板首屏信息架构**  
   - 总览优先显示哪些 KPI  
   - 官方指标与本地指标如何分区

---

## 12. 可用的 Goal 表述（可直接创建）

### 总 Goal

```text
把 瓴客 OpsDeck（opsdeck-lingke）建设为本机多店 AI 客服与运营平台：
稳定自动回复 + 售后/工单半自动处理 + 运营指标诊断优化；
Hermes/Agent 负责执行、记忆与 skill 进化，而不是模型中转；
形成“自动 / 半自动 / 人工+AI建议”三层协作，并持续沉淀店铺 SOP。
```

### 当前最适合先开的执行 Goal

```text
完成 AI 运营平台 vNext 的第一阶段：
1) 可用的运营看板（含 DSR/质量、会话、售后摘要、告警）
2) 信息架构与多端统一：导航重组，业务能力迁出系统设置；Swift 主端优先，Web 对齐
3) 售后/工单/投诉工作台最小闭环（列表+详情+AI建议+人工确认）
4) 自动回复稳定性加固
并明确 Hermes 深接边界：能力引擎，不是 chat 中转站。
```

---

## 13. 验收口号（用来判断有没有做成）

做成了，应该能说：

> 这个系统不只是帮我回买家消息，  
> 而是帮我看店、处理售后、发现问题、给动作，  
> 并且越用越懂我的店。

没做成，通常会表现为：

> 接了很多模块/模型，  
> 但日常还是靠人盯拼多多后台，  
> AI 只是偶尔回两句或给段没用的总结。

---

## 14. 信息架构与多端统一（用户补充目标）

> 补充日期：2026-07-15  
> 问题陈述：多端不够统一，UI 不够精美，功能杂乱；很多重要能力被下放到「系统设置」。

### 14.1 现状问题

| 问题 | 表现 | 影响 |
|------|------|------|
| **功能杂乱** | 侧栏扁平罗列：概览/会话/订单/售后/店铺/告警/报告/知识/团队/审计/设置 | 找不到「今天该干什么」 |
| **设置成垃圾桶** | LLM、Hermes 后端、Prompt、Skills、学习提案、Obsidian、自动启停、报告配置、API 地址全塞系统设置 | 核心业务能力被当成「高级配置」 |
| **多端不统一** | Swift 原生 / Web SPA / 旧 PyQt 壳并存，命名与信息层级不一致 | 学一遍用不了另一端；体验割裂 |
| **UI 不够产品化** | 更像功能堆砌的管理后台，而非运营工作台 | 日常不愿打开，仍回拼多多后台 |

### 14.2 设计原则

1. **按工作任务分组，不按技术模块分组**  
   看店 → 回话 → 处理售后 → 让系统变强 → 管权限与底层。
2. **一级导航只放日常高频入口**；低频/危险配置沉底。
3. **系统设置只留「连接、密钥、环境、高级开关」**，不放业务能力本身。
4. **Swift 与 Web 共用同一套 IA 与页面语义**；PyQt 仅兼容，不再扩功能。
5. **主端优先 Swift 原生 Mac**（产品主入口）；Web 做能力与命名对齐的第二端。
6. **官方指标 vs 本地指标** 文案、空状态、同步状态全端一致，绝不造假分。

### 14.3 目标信息架构（推荐侧栏）

```text
工作台（看）
  ├─ 概览              店铺健康、会话 KPI、质量/DSR、待办与告警
  └─ 运营报告          日报/诊断摘要入口（可从概览下钻）

客服与自动化（回）
  ├─ 会话中心          消息、接管、回复、失败队列
  └─ 自动化            启停、连接健康、策略、营业时间、后端健康

交易与售后（处理）
  ├─ 订单中心
  └─ 售后工作台        售后 / 工单 / 投诉统一处理（列表+详情+AI建议）

知识与 Agent（变强）
  ├─ 知识库            商品/客服/平台规则 + Obsidian 同步状态
  ├─ Agent 能力        Prompt 版本、Skills、运行后端（builtin/Hermes）状态
  └─ 学习进化          反馈、提案审核、发布（提案制）

管理
  ├─ 店铺与账号
  ├─ 告警中心
  ├─ 团队与权限
  ├─ 操作审计
  └─ 系统设置          仅：API、认证、LLM Key/Base、路径、通知、高级开关
```

### 14.4 必须从「系统设置」迁出的能力

| 现沉在设置里的内容 | 迁到 |
|--------------------|------|
| 自动回复启停 / 连接健康 / 后端选择与连通性 | **自动化** |
| PromptProfile 版本管理 | **Agent 能力** |
| Skills 管理 | **Agent 能力** |
| 学习反馈 / Hermes 生成提案 / 审核发布 | **学习进化** |
| Obsidian 路径与导入状态（业务视角） | **知识库**（路径类仍可在设置有镜像入口） |
| 运营报告生成与历史 | **运营报告**（定时开关可在报告页） |
| 店铺质量/DSR 解释 | **概览 / 质量区**（不是设置） |

**系统设置最终只保留：**

- 本机 API 地址 / 启动方式
- 登录与安全相关
- LLM API Base / Key（凭证）
- 数据目录、日志、高级调试
- 可选：默认时区、主题等外观

### 14.5 多端统一策略

| 端 | 角色 | 策略 |
|----|------|------|
| **Swift 原生** | 主产品 | 先按新 IA 改导航与页面；视觉优先打磨 |
| **Web** | 同权管理端 | 导航结构、页面名、指标名、空状态与 Swift **一一对齐** |
| **PyQt** | 兼容遗留 | 冻结功能扩展；仅维护启动/迁移路径 |

统一清单（验收用）：

- [x] 侧栏分组与页面命名全端一致
- [~] 同一指标在各端标签文案一致（KPI 已统一「本地3分钟回复率」；店铺表「3分钟(本地)」）
- [~] 空状态与「待接入」文案一致（质量区已对齐；**诊断空态 never-run/healthy 已对齐**；**多页 opsEmpty / MultiShopScopeBanner 已对齐**；边角页可继续扫）
- [~] 权限隐藏规则一致（导航与中枢卡按权限隐藏）
- [x] 关键动作（启停、发布提案、发送）在各端都可审计

### 14.6 视觉与交互原则（精美但不花）

1. **一屏一主任务**：概览看健康；会话回消息；工作台处理单；Agent 管进化。
2. **状态优先于配置**：连接/同步/告警/待审核数量永远比表单显眼。
3. **三层处理可见**：自动 / 半自动 / 人工+建议 在工作台用标签与按钮语义体现。
4. **待办驱动**：告警、待审核提案、失败回复、超时售后进「待办」，可从概览直达。
5. **少层级、少弹层**：主路径尽量页内完成；设置类才用 Sheet。
6. **可信数据**：无数据写「待接入/暂无」，带最近同步时间；禁止占位假分。

### 14.7 Goal：IA / UI 信息架构与多端统一

**目标表述（可直接创建执行 Goal）：**

```text
梳理并落地 AI 运营平台的信息架构与多端统一：
1) 按「工作台 / 客服自动化 / 交易售后 / 知识与Agent / 管理」重组导航
2) 把 Prompt、Skills、学习进化、自动化、报告从系统设置提升为一等入口
3) 系统设置只保留连接、密钥、环境与高级开关
4) Swift 主端先落地，Web 对齐同一 IA；PyQt 仅兼容
使产品看起来像运营平台，而不是「自动回复 + 杂项设置」。
```

**完成标准：**

- [~] 新用户 30 秒内能找到：看店、回话、处理售后、审提案（侧栏 + 概览中枢）
- [~] 系统设置内不再出现 Prompt/Skill/学习主流程（已迁出）；业务日程主入口也已迁出到自动化/运营报告
- [x] Swift 与 Web 导航分组一致
- [~] 概览成为默认首页，设置不再是「功能仓库」（仍可继续打磨空状态与引导）

**实现注记（2026-07-15 IA schedule slice）：**

- Web：`renderAutomation`「运行与定时策略」；`renderReports`「日报定时」；`renderSettings` 仅凭证/路径/飞书
- Swift：`AutomationView` / `ReportsView` 同构表单；`SettingsView(system)` 去掉自动拉店/诊断/日报开关
- 局部 PATCH：`AutomationPolicyPatch` / `ReportSchedulePatch`
- 校验：`tests/test_client_parity.py::test_ia_schedule_homes_parity`

**建议排期：** 与 Goal 1（看板可见）并行或紧随其后；不必等 Hermes 深接完成。

---

**实现注记（2026-07-16 overview-42）：**

- 用户反馈概览「什么都接入、四不像、重叠、不美观」后继续收敛：
  - 标题只保留一处「优先处理」；诊断摘要作副标题，不再叠第二块「优先处理」
  - 队列为纯文字链（`2 告警 · 3 待办`），非 KPI/chip 墙
  - 页脚以经营健康为常驻；多店/质量/Agent **仅在有注意点时**出现（待接入、未全量运行、待审学习、安全异常等）
  - 隐藏「暂无运行时命中」等噪声；parity 词表仍 hidden 保留
- Web：`overview-42`（`web/app.js` / `web/styles.css` / cache `20260716-overview-42`）
- Swift：`overviewMetaPhrase` health-first + `attentionOnly` status rail + `agentStripHasSignal`
- Goal 1/2/5 仍为 **[~]**，本切片不标记完成

---


**实现注记（2026-07-16 overview-43）：**
- 用户仍反馈「什么都接入、四不像、重叠、不美观」：续 42 页脚仍在堆 健康/多店/质量/Agent；队列「待办」与工作清单重复
- 收口原则：**主卡只做优先处理工作面**
  - 工具栏：周期 + 经营健康 whisper + 运行诊断
  - 主卡：唯一标题「优先处理」+ 跨页队列（告警/售后/学习/阻断，非零）+ 干净待办行（色条 + 文案层级，无 pill 墙）
  - **去掉**主卡页脚的多店/质量/Agent 扫视板；parity 隐藏保留
  - 待办数不再镜像在队列头（工作清单本身就是待办）
- Web：`overview-43`（`web/app.js` / `web/styles.css` / cache `20260716-overview-43`）
- Swift：toolbar health whisper + hidden `overviewMetaPhrase` + queue 无常驻待办 + work-row 色条
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；不做 overview 再堆新 KPI 卡


**实现注记（2026-07-16 overview-44）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：续 43 仍把经营健康塞进工具栏，趋势/店铺两块次级卡像第二套看板
- 收口原则：**主页只保留一个工作面**
  - 工具栏：周期 + 运行诊断（健康 KPI 离屏，parity 隐藏）
  - 主卡：唯一标题「优先处理」+ 非零跨页队列 + 干净待办行；有待办时副文案只显示「N 项待处理」
  - 次级：合并为单一「经营明细」卡（健康一句 caption + 趋势 + 店铺表），不再双卡竞争
  - 冷启动引导仅 cold/quiet 时出现；多店/质量/Agent 仍 off-face
- Web：`overview-44`（`web/app.js` / `web/styles.css` / cache `20260716-overview-44`）
- Swift：toolbar 无健康 whisper；`overviewDetailCard` 取代并列 trend/shop 看板
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**



**实现注记（2026-07-16 overview-45）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：续 44 仍有两张并排看板卡（优先处理 + 经营明细），视觉上仍像 KPI/明细堆叠
- 收口原则：**整页只允许一个 elevated 工作面**
  - 工具栏：周期 + 运行诊断
  - 主卡：优先处理（跨页队列文字链 + 干净待办行）
  - **经营明细折叠进主卡底部**（`details` / Swift `DisclosureGroup`），默认有待办时收起；空待办时展开作引导
  - 不再出现第二张独立明细卡；健康一句在折叠 summary；趋势/店铺表在展开后
  - 多店/质量/Agent 仍 off-face（parity 隐藏）
- Web：`overview-45`（`web/app.js` / `web/styles.css` / cache `20260716-overview-45`）
- Swift：`overviewDetailFold` 取代独立 `overviewDetailCard`
- 校验：`node --check web/app.js`；`tests.test_client_parity` 22 绿；`swift build --product PDDOperations`
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；**停止继续堆 overview 功能**，仅在用户再投诉时打磨


**实现注记（2026-07-16 overview-46）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：续 45 仍把「经营明细」折叠在主卡底部，视觉上仍像第二套经营看板
- 收口原则：**概览只做优先处理工作清单**
  - 工具栏：周期 + 运行诊断
  - 主卡：优先处理（跨页文字队列 + 待办行）
  - **经营明细/趋势/店铺表/健康 KPI 全部离场**（parity 隐藏，不再折叠展示）
  - 明细与报告仍在「运营报告」与 API 数据中，不占首页
- Web：`overview-46`（cache `20260716-overview-46`）
- Swift：`overviewDetailFold` 改为 hidden parity dump；去掉 `overviewDetailExpanded`
- 校验：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；**停止继续堆 overview 功能**



**实现注记（2026-07-16 overview-47）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：根因不是再缺功能，而是 **markup 叠了 overview-40..46 全套历史 class**，导致 KPI 卡皮肤 / 渐变英雄 / 双看板 / 队列 chip 多层 CSS 同时生效；冷启动引导还作为第二张卡压在工作清单上方
- 收口原则：**概览只做优先处理工作清单（pure worklist）**
  - 工具栏：周期 + 运行诊断
  - **唯一主卡**：优先处理（非零跨页文字队列 + 待办行）
  - 冷/静默引导 **嵌入主卡内部**，不再单独成板
  - 经营明细 / 趋势 / 店铺 / 健康 KPI / Agent 条：parity 隐藏，绝不占脸
  - **只挂 `overview-47`**，禁止再叠 40–46
- Web：`web/app.js` + `web/styles.css` + cache `20260716-overview-47`
- Swift：引导移入主表面；`overviewDetailFold` 仍 hidden
- 校验：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；**停止继续堆 overview 功能**

**实现注记（2026-07-16 overview-48）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：overview-47 虽去掉 40–46 叠层，但主卡仍挂 `card panel hero-only unified overview-hero ...` 历史 class 汤，基础 KPI/渐变皮肤与队列 chip 语义仍互相打架；冷启动引导的协作 pill 墙也像第二套功能说明板
- 收口原则：**概览只做优先处理工作清单（pure worklist）**
  - 工具栏：周期 + 运行诊断
  - **唯一主卡** `worklist-surface`：标题 + 非零文字队列 + 待办行
  - 冷/静默引导 **嵌入主卡内部** 为安静步骤列表，**去掉 face 上的协作 pill 墙**
  - 经营明细 / 趋势 / 店铺 / 健康 KPI / Agent 条：parity 隐藏，绝不占脸
  - **只挂 `overview-48`**；主卡不再带 hero/unified/card/panel 叠层
- Web：`web/app.js` + `web/styles.css` + cache `20260716-overview-48`
- Swift：主表面圆角/间距收紧；引导改为列表；协作标签 hidden parity
- 校验：`node --check web/app.js`；`tests.test_client_parity`；`swift build --product PDDOperations`
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；**停止继续堆 overview 功能**

## 15. 附：与现有文档关系

- 继承并扩展：`docs/plans/2026-07-13-operations-platform-design.md`
- 多端架构背景：`docs/plans/2026-07-14-multiclient-architecture.md`
- 知识原则：`docs/OBSIDIAN.md`
- UI 历史记录：`docs/UI_UPGRADE.md`
- 本文负责：**产品总目标 + Hermes 正确定位 + 分阶段 Goal + IA/多端统一**

后续具体实现计划应从本文拆出独立实施任务，不再重新争论方向。

**实现注记（2026-07-16 overview-49）：**
- 用户继续反馈主页「什么都接入、四不像、重叠、不美观」：overview-48 虽收敛结构，但 `styles.css` 仍保留 overview-32..47 全套历史皮肤 + 基础 `.ops-todo-card` KPI 卡墙 + `hero-only` 渐变，class 稍有泄漏就会叠回多套板块
- 本轮彻底治理，不再叠功能：
  - **删除 overview-32..48 全部历史 CSS**（约 5k 行死代码）
  - 主页只挂 **`overview-49`**：toolbar + 单一 `worklist-surface`（优先处理 + 文本队列 + 工作行）
  - 队列按钮去掉 `ops-priority-chip/stat/queue-link` class 汤；基础 `ops-todo-card` 改为文本链接默认皮肤
  - 经营健康 / 多店 / Agent / 经营明细 / 趋势 仍 **hidden parity only**
  - 冷启动引导仍嵌在同一工作面内，无 pill 墙
  - Swift 工具栏：仅未就绪时显示运行控制（与 Web 安静工具栏对齐）
- Web：`web/app.js` + `web/styles.css` + cache `20260716-overview-49`
- Swift：`PDDOperationsApp.swift` overview-49 注释与安静工具栏
- 不变：不造假分、proposal-only、不自动提交平台；Goal 1/1.5/2/5 仍 **[~]**；**停止继续堆 overview 功能**

**实现注记（2026-07-16 续 50 · workbench→记忆深链）：**
- 闭环补齐：**处理台「去启用记忆 #id」→ 学习页定位/高亮该记忆 → 人工启用后才注入自动回复**
- Web：
  - 已有 `state.focusMemoryId` / 记忆行 `data-memory-row` / 定位 banner / 清除
  - 补齐 `data-view-link` 读取 `data-memory-id` 写入 `focusMemoryId`
  - 补齐 focus 后 `scrollIntoView`；CSS 扩展 `tr[data-memory-focused="1"]`
- Swift：
  - `LearningLaunchPreference.preferredFocusMemoryId`
  - 学习页 `@State focusMemoryId` + 消费 launch pref
  - 记忆列表高亮 / banner / 清除
  - 工作台 learning surface：`去启用记忆 #id`（`workbench-enable-memory`）
- 约束不变：记忆候选默认待启用；永不 `auto_publish`；不自动提交平台
- 验证：parity（含 memory deep-link）+ `node --check web/app.js` + Swift build
- cache：`20260716-memory-focus`
- Goal 1 / 1.5 / 2 / 5 仍为 **[~]**（深链闭环前进，产品目标未宣称完成）

