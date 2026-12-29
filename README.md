<div align="center">

# 瓴客 OpsDeck · 拼多多多店智能客服与店铺运营操作系统

**面向拼多多商家的本地优先多店 AI 客服与经营中台 — AI 接住重复咨询，风险强制找人，售后、订单、知识库与店铺质量在同一套工作流里闭环**

[![Python](https://img.shields.io/badge/Python-3.11%2B-141413?style=flat-square&logo=python&logoColor=3776AB)](pyproject.toml)
[![Backend](https://img.shields.io/badge/FastAPI-Uvicorn_%7C_SQLAlchemy-141413?style=flat-square&logo=fastapi&logoColor=009688)](server/app.py)
[![Automation](https://img.shields.io/badge/Runtime-Playwright_%7C_WebSocket-141413?style=flat-square)](Channel/pinduoduo/)
[![Knowledge](https://img.shields.io/badge/Knowledge-Obsidian_%2B_SQLite-7C3AED?style=flat-square)](docs/OBSIDIAN.md)
[![Security](https://img.shields.io/badge/Security-macOS_Keychain_%7C_5--Tier_RBAC-1F6FEB?style=flat-square)](utils/credential_store.py)
[![API](https://img.shields.io/badge/REST_API-120%2B_Endpoints-0EA5E9?style=flat-square)](server/app.py)
[![Tests](https://img.shields.io/badge/Test_Suite-36_Modules_%2F_333_Cases-10B981?style=flat-square)](tests/)

[为什么选择 瓴客 OpsDeck](#-为什么选择-瓴客-opsdeck) · [界面预览](#-界面预览) · [核心能力矩阵](#-核心产品能力全景) · [系统架构](#-系统架构与核心流水线) · [安全与治理](#-安全边界与治理原则) · [快速开始](#-快速安装与运行) · [macOS 运维指南](README_MAC.md) · [Obsidian 知识库规范](docs/OBSIDIAN.md)

</div>

<p align="center">
  <img src="docs/assets/screenshots/01-war-room.png" alt="瓴客 OpsDeck 经营作战室预览" width="100%" />
  <br />
  <sub><strong>瓴客 OpsDeck 经营作战室（War Room · Quiet Minimal）</strong>：多店在线运行态势、核心响应 KPI、P0 告警与待办优先级队列、单店启停矩阵一屏掌控（示例数据）</sub>
</p>

---

## 为什么选择 瓴客 OpsDeck？

拼多多用**三分钟回复率、综合体验星级与售后处理时效**直接决定店铺流量与权重。多店经营团队在扩量过程中普遍面临四重结构性瓶颈：重复咨询（运费险、尺码、发货时效、物流催促）淹没客服精力；大促与夜间班次难以线性扩编；通用大模型客服缺少知识与风控边界，极易编造政策、乱承诺赔付或泄漏内部指令；多店账号凭据、会话记录与团队权限缺乏隔离与可追溯审计。

**瓴客 OpsDeck 不是简单的关键词应答脚本，而是一套「治理层高于模型」的本地优先多店智能运营系统：**

- **自动 / 半自动 / 人工三层协作闭环**：低风险高频咨询由 AI 依据已发布知识自动接待；中风险售后、工单与申诉由工作台聚合订单与物流上下文，产出处理方案、回复草稿与证据清单供人工确认；投诉、纠纷、仅退款与超额补偿等高风险意图强制转人工。
- **治理层始终高于模型**：内建**回复守卫（Reply Guard）**（剥离推理模型 `<think>` 思考链、拦截内部指令措辞泄漏、自动去除买家端冗余 Markdown）、**双向敏感词与合规拦截引擎**（入站/出站检测与处置解耦）、**多模态视觉分流**（区分纯表情贴图与商品/破损/快递单咨询意图）以及**提案制自进化锁**（`proposal_only=true`、`auto_publish=false`），确保生产环境**零未经审核的策略或知识变更**。
- **Obsidian + SQLite 双引擎知识体系**：以 Obsidian Markdown 作为平台规则、产品知识与客服话术的权威正文主存与 Agent 运行时唯一知识源（Fail-Closed 机制，杜绝脏读过时缓存）；SQLite 同步承担结构化索引、商品同步与离线待同步安全队列。
- **本地优先与金融级凭据安全**：核心运行引擎与 120+ REST API 常驻本机 FastAPI 服务（默认仅监听 `127.0.0.1`），店铺密码与 Cookie 直接加密写入当前用户 **macOS Keychain**（不经命令行传参、SQLite 仅存不透明引用、接口绝不回传明文），配套 5 级 RBAC、店铺级隔离与全量操作审计。

### 核心目标角色与典型场景

| 目标角色 | 日常痛点 | 瓴客 OpsDeck 解决方案 |
| :--- | :--- | :--- |
| **店主 / 经营负责人** | 多店服务质量与售后风险分散在各后台，异常总在掉分之后才发现 | 经营作战室聚合多店消息量、回复率、待处理售后、经典 DSR 与官方评分快照，自动生成日报并推送飞书 |
| **多店运营经理** | 商品规格频繁变动、客服口径漂移、跨店复制 SOP 成本高 | Obsidian 三板块知识库 + 商品一键同步 + 提案制学习中心，将人工纠偏沉淀为经审核发布的店铺 SOP |
| **售前 / 售后专员** | 重复询单占用大半时间，处理售后需要跨页查订单、核物流、写话术 | 三栏智能会话中枢 + 售后四阶段看板，聚合买家画像、订单与物流上下文，AI 起草建议回复一键采纳或修正发送 |
| **系统管理员 / 运维** | 账号密码与 Cookie 明文外泄风险高，多客服共用账号难以追责 | macOS Keychain 原生加密凭据、5 级 RBAC 权限矩阵、单店授权隔离、Runtime 启停控制与全链路审计日志 |

---

## 界面预览

> 以下界面截图采集自仓库内置的 Quiet Minimal 作战台交互预览（[`docs/ui-previews/war-room/`](docs/ui-previews/war-room/README.md)），采用虚构示例数据，不含任何真实店铺与买家信息。Web 管理台支持暗色 / 浅色双主题切换与 `⌘K` 全局命令面板。

| 智能会话中枢（三栏 IM + AI 草稿协同） | 售后协同工作台（四阶段看板 + 人工拍板） |
| :---: | :---: |
| ![智能会话中枢](docs/assets/screenshots/02-chat-center.png) | ![售后协同工作台](docs/assets/screenshots/03-aftersales-kanban.png) |
| 多店实时消息流、买家与订单上下文聚合、AI 建议草稿一键采纳或修正发送 | 待处理 / 半自动协同 / 待官方回填 / 已完成四阶段流转，不擅自提交平台退款 |

| Obsidian + SQLite 双引擎知识库 | 多店账号与 macOS Keychain 凭据管理 |
| :---: | :---: |
| ![双引擎知识库](docs/assets/screenshots/04-knowledge.png) | ![多店账号与凭据管理](docs/assets/screenshots/05-accounts.png) |
| 平台规则 / 产品知识 / 客服知识三板块治理、商品同步、禁答边界与同步状态 | 可视化登录验证、Keychain 零明文状态指示、单店 Runtime 就绪门禁与启停控制 |

---

## 核心产品能力全景

Web 管理台提供 **5 大能力域 · 13 个权限门控业务模块**，覆盖拼多多多店从接待、履约售后、知识治理到经营复盘的全链路：

### 1. 指挥中心与经营洞察
- **经营作战室（War Room）**：聚合多店在线状态、消息量、自动回复率、本地 3 分钟响应率、转人工率、P0/P1 紧急告警、待处理售后与待审学习提案，按优先级驱动团队注意力。
- **店铺诊断与待办行动（`diagnosis_service`）**：规则优先、可选 Hermes 增强的店铺诊断引擎，自动识别回复异常、售后积压与知识缺口，生成可追踪的行动待办与 `pending_review` 学习提案。
- **数据洞察与店铺质量快照**：同步采集并展示经典 DSR 与扩展官方服务质量指标（综合体验星级、成长层级、评价分排名、商品体检分、服务体验分、询单转化率、官方 3 分钟人工回复率）；**官方口径与本地运行口径严格分离展示**，缺失字段明确标示、绝不伪造分数。
- **定时运营日报与飞书推送**：基于真实运行指标定时或按需生成 Markdown 运营日报，支持自动写入 Obsidian 知识库，并通过带签名校验的飞书自定义机器人推送日报摘要与关键告警。

### 2. 智能会话与交易售后工作台
- **多店智能会话中枢**：基于 WebSocket 长连接与断线重连机制实时收发买家消息；提供线程化三栏会话视图、买家与订单上下文聚合、人工即时回复与一键转人工。
- **订单中心**：同步多店订单数据并与会话上下文关联，避免客服凭印象答复发货与物流状态。
- **售后协同工作台（售后 / 工单 / 申诉）**：统一同步售后单、平台工单与申诉记录；支持批量预览、AI 建议方案生成、处理计划推演、回复草稿与证据清单输出、结果回填与学习案例捕获；**关键平台写操作不自动提交**，高风险动作始终由人工确认。

### 3. AI 智能体引擎与安全治理中枢
- **工具增强型客服 Agent**：内置发货时效查询、商品列表检索、商品知识查询、客服知识检索、商品链接发送与会话转人工等工具链，兼容 OpenAI 协议主流大模型（OpenAI、DeepSeek、火山引擎/豆包、Qwen 等）及自定义网关。
- **多模态视觉路由（`vision_handler`）**：自动识别买家发送的图片与视频封面帧，经视觉模型分流判定「纯表情/贴图」还是「商品/破损/快递单/聊天截图」咨询意图；识别失败时优雅引导买家文字描述并写入审计日志，消除生硬模板话术。
- **回复守卫与输出清洗（`reply_guard` + `reply_sanitizer`）**：在发送前强制剥离推理模型 `<think>...</think>` 思考链、拦截“根据要求/内部指令/不要报错”等 Prompt 泄漏措辞、自动清洗买家端冗余 Markdown 标记；命中风险直接拦截不发送并转人工留痕。
- **敏感词与合规拦截引擎（`core/sensitive_word`）**：检测层与处置层彻底解耦，支持入站/出站双向规则匹配（如诱导加微信、私下交易等平台红线）、规则批量导入与在线试测。
- **转人工规则与技能学习中心**：独立管理转人工关键词库、完整 Prompt Profile（角色、语气、风格、少样本示例、禁答与转人工规则）、Skill（触发短语、工具依赖、作用域、优先级、风险级别、版本快照）与 Agent Memory；支持 `builtin` / `Hermes` 运行模式切换及「**观察/反馈 → 生成提案 → 人工审核 → 显式发布 → 版本快照与回滚**」自进化闭环。

### 4. 双引擎知识库（Obsidian + SQLite）
- **三板块知识治理**：统一管理**平台规则**（违禁、发货、售后 SOP）、**产品知识**（商品 ID、价格、销量、规格卖点、禁答边界）与**客服知识**（物流、退换货、优惠与标准话术），支持全局与单店覆写。
- **多渠道知识入库**：支持本地文档上传解析（PDF / Word / Excel）、网页 URL 采集任务以及从拼多多商家后台同步商品资料。
- **Fail-Closed 共存架构**：Vault 健康时先写 Obsidian 权威正文再刷新 SQLite 结构化索引；Vault 不可用时，管理端写入进入 SQLite 离线待同步队列，而 Agent 运行时立即 Fail-Closed 不回退读取过期缓存，彻底避免输出失效口径。

### 5. 多店运行时、团队权限与安全运维
- **多店可视化登录与 Runtime 控制**：调用可见 Chromium 窗口完成人工扫码/滑块/短信验证；支持账号有效性核验、Cookie 刷新与单店/全店 Runtime 启停控制（添加账号默认不自动开启自动回复）。
- **5 级 RBAC 与店铺隔离**：内建 `owner`、`admin`、`manager`、`agent`、`viewer` 五级角色与细粒度权限控制，非超管成员严格限制在授权店铺范围内访问数据与执行操作。
- **告警中心与操作审计**：集中监控连接断开、Cookie 失效、LLM 异常、回复拦截与后台任务告警；所有认证、配置修改、提案审批、人工回复、账号变更与敏感拦截均留存可检索审计日志。

---

## 系统架构与核心流水线

### 系统总体架构

```mermaid
flowchart TB
    subgraph Clients["客户端与交互面"]
        WEB["Web 作战台 SPA (主功能端)<br/>13 大模块 · 双主题 · ⌘K 命令面板"]
        CLI["CLI / PyQt 应急入口<br/>只读监控 + 账号启停兜底"]
    end

    subgraph ControlPlane["本机 FastAPI 控制面 (127.0.0.1:18765)"]
        AUTH["Bearer 会话鉴权 · 5 级 RBAC · 店铺隔离"]
        API["120+ REST API · 系统设置 · 运维控制 · 审计日志"]
        OPS["作战室聚合 · 店铺诊断 · 售后协同 · 日报调度"]
    end

    subgraph Runtime["多店实时运行与 AI 治理引擎"]
        RM["RuntimeManager (多店生命周期管理)"]
        CH["拼多多通道层<br/>Playwright 登录 · WebSocket 长连接 · 商品/订单/售后/DSR API"]
        PIPE["消息消费与多模态流水线<br/>预处理 · 视觉分流 · 敏感词 · 转人工规则"]
        AGENT["AI Agent 与安全治理<br/>CustomerAgent / Hermes · ReplyGuard · 提案制学习"]
    end

    subgraph Storage["本地优先存储与安全边界"]
        OBS[("Obsidian Vault<br/>知识权威主存 & Agent 运行时")]
        DB[("SQLite (SQLAlchemy)<br/>会话 · 订单 · 售后 · 指标 · 索引 · 审计")]
        KC[("macOS Keychain<br/>密码与 Cookie 原生加密存储")]
    end

    subgraph External["外部协同生态"]
        LLM["OpenAI 兼容 LLM / 视觉模型"]
        FS["飞书自定义机器人<br/>日报摘要 & 关键告警推送"]
    end

    WEB --> AUTH
    CLI --> AUTH
    AUTH --> API
    API --> OPS
    API --> RM
    RM --> CH
    CH --> PIPE
    PIPE --> AGENT
    AGENT --> OBS
    AGENT --> LLM
    OPS --> DB
    OPS --> FS
    RM --> KC
    CH --> DB
```

### AI 消息处理与安全治理流水线

```mermaid
flowchart LR
    IN["买家消息<br/>文本 / 商品卡 / 图片 / 视频"] --> PRE["预处理与媒体分流<br/>VisionHandler 识别表情 vs 业务意图"]
    PRE --> IN_GUARD["入站安全检测<br/>敏感词引擎 + 转人工关键词"]
    IN_GUARD -- "命中高风险 / 纠纷退款" --> HANDOFF["强制转人工<br/>携带订单/会话上下文 + 告警审计"]
    IN_GUARD -- "低中风险放行" --> CTX["上下文构建<br/>Obsidian 知识检索 + 订单/商品 Tool Calling"]
    CTX --> LLM_GEN["LLM / Hermes 生成回复"]
    LLM_GEN --> OUT_GUARD["出站安全守卫<br/>ReplyGuard 剥离 think / 拦截指令泄漏<br/>ReplySanitizer 去 Markdown + 出站敏感词"]
    OUT_GUARD -- "拦截异常" --> HANDOFF
    OUT_GUARD -- "校验通过" --> SEND["安全发送至拼多多<br/>落库指标 · 反馈沉淀待审提案"]
```

---

## 安全边界与治理原则

| 安全域 | 强制机制与工程边界 |
| :--- | :--- |
| **凭据零明文存储** | 拼多多密码与 Cookie 经 macOS Security Framework 直接写入登录 Keychain（不调用 `security` CLI 传参）；SQLite 仅保存不透明 `credential_ref` 与版本号；API 与前端永不回传密码、Cookie 或 LLM Key；删除账号时联动清理 Keychain 项。 |
| **生产零自动变更** | 学习治理强制锁定 `proposal_only = true`、`auto_publish = false`。模型观察、对话反馈与店铺诊断仅产出 `pending_review` 提案，须管理员审批并显式发布；知识与规则提案审核后亦须人工确认落稿。 |
| **高风险强制转人工** | 退款、仅退款、投诉、纠纷、超额补偿、责任认定与低置信问题默认升级人工处理；系统绝不越权向拼多多平台自动提交退款或赔付写操作。 |
| **知识运行时 Fail-Closed** | Agent 与自动回复严格以 Obsidian 权威正文为准；Vault 离线或校验异常时拒绝回退读取历史 SQLite 缓存，防止向买家输出过时价格或错误售后政策。 |
| **本地网络与权限隔离** | FastAPI 服务默认仅绑定 `127.0.0.1` 回环地址，不直接暴露局域网；Web 与兜底客户端共享同一套 Bearer Token 会话、5 级 RBAC 权限校验与店铺级数据隔离。 |

---

## 技术栈与项目结构

### 核心技术栈

| 分层 | 技术选型 |
| :--- | :--- |
| **后端服务与控制面** | Python 3.11+、FastAPI、Uvicorn、Pydantic、SQLAlchemy、SQLite |
| **Web 前端与交互** | 响应式 Quiet Minimal SPA（暗/浅双主题、`⌘K` 全局命令面板）、Vue 3 组件演进 |
| **电商通道与自动化** | Playwright（Chromium 可视化登录验证）、WebSockets 长连接、aiohttp / requests |
| **AI 与知识引擎** | OpenAI 兼容 SDK（LLM + 多模态视觉模型）、Hermes 治理协同、Obsidian Markdown + jieba / tiktoken、pypdf / python-docx / openpyxl |
| **系统安全与运维** | `pyobjc-framework-Security`（macOS Keychain 原生绑定）、LaunchAgent 常驻守护、飞书签名 Webhook、Loguru 结构化日志 |
| **测试与代码质量** | Pytest + pytest-timeout（36 个测试模块 / 333 项用例覆盖安全、RBAC、治理、视觉、守卫与 API 契约）、Ruff |

### 项目目录结构

```text
opsdeck-lingke/
├── Agent/                       # AI 客服 Agent、工具链、LLM 容错客户端、回复清洗与 Hermes 学习接入
├── Channel/pinduoduo/           # 拼多多可视化登录、WebSocket 长连接、消息收发与商品/订单/售后/DSR API
├── Message/                     # 异步消息队列、消费引擎、视觉分流、敏感词与 AI 处理器流水线
├── core/                        # 多店 RuntimeManager、回复守卫、敏感词规则引擎、日报调度与 DI 容器
├── database/                    # SQLAlchemy 模型、运营指标、售后协同、店铺诊断、知识库与 Agent 治理服务
├── server/                      # FastAPI 统一服务、120+ REST API、5 级 RBAC、鉴权安全与管理路由
├── web/                         # Web 作战台管理端（13 大业务模块与 Quiet Minimal 样式体系）
├── utils/                       # macOS Keychain 凭据保险箱、Obsidian 双向桥接、飞书通知与运行时工具
├── ui/                          # 轻量 PyQt 应急兜底桌面端（共享 FastAPI 会话与 RBAC）
├── scripts/                     # macOS 一键安装、LaunchAgent 服务注册、运维控制与可选打包脚本
├── docs/                        # Obsidian 共存规范、界面预览原型、架构设计文档与截图资源
└── tests/                       # 36 组单元测试与契约测试（安全、RBAC、治理、守卫、视觉与 Web API）
```

---

## 快速安装与运行

> 详细配置、Obsidian 接入与排查步骤请参阅 [macOS 本地部署与运维指南](README_MAC.md)。

### 1. 克隆仓库并安装环境依赖（macOS）

要求：macOS 13+、Python 3.11+（初始化脚本会自动配置 `uv` 虚拟环境与 Playwright Chromium）。

```bash
git clone https://github.com/ChunShingLee/opsdeck-lingke.git
cd opsdeck-lingke
bash scripts/setup_mac.sh
```

### 2. 安装并启动本机常驻服务

```bash
bash scripts/install_operations_service.sh
bash scripts/operations.sh status
```

默认注册用户级 LaunchAgent `com.pdd.operations.server`，服务监听于 `http://127.0.0.1:18765`。

### 3. 打开 Web 作战台

```bash
bash scripts/operations.sh open-web
```

首次访问会自动引导创建 `owner` 管理账号；登录后可依次在「系统设置」配置大模型与 Obsidian Vault，在「店铺与账号」通过可视化浏览器登录接入拼多多店铺。

### 4. 常用运维与开发命令

```bash
# 常驻服务启停与健康检查
bash scripts/operations.sh status
bash scripts/operations.sh start
bash scripts/operations.sh stop
bash scripts/operations.sh restart

# 开发模式运行（热重载）
source .venv/bin/activate
python -m uvicorn server.app:app --host 127.0.0.1 --port 18765 --reload
```

### 5. 运行测试与静态校验

```bash
uv run pytest tests/ -q
uv run python -m compileall -q server core database utils tests
for f in web/js/*.js; do node --check "$f"; done
```

---

## 文档导航

| 文档 | 内容说明 |
| :--- | :--- |
| [**macOS 本地部署与运维指南**](README_MAC.md) | 环境初始化、LaunchAgent 常驻服务、账号接入、安全边界与日常运维命令 |
| [**Obsidian 双引擎知识库规范**](docs/OBSIDIAN.md) | Obsidian + SQLite 共存架构、目录约定、三板块模型与非破坏性同步机制 |
| [**作战台 Quiet Minimal 交互预览**](docs/ui-previews/war-room/README.md) | 13 个核心页面的本地静态交互原型与设计原则（支持直接浏览器打开体验） |
| [**脚本与打包工具说明**](scripts/README.md) | `scripts/` 目录下的安装、服务管理与可选桌面端构建脚本说明 |

---

## 使用边界与声明

1. 本系统面向拼多多商家自用与团队协同运营场景，登录验证环节遵循人工交互原则（滑块、图形验证码与短信验证均由操作者在可见浏览器中完成）。
2. 退款、仅退款、投诉、赔付等高风险业务动作受系统安全边界保护，默认升级人工确认，不建议在未完善店铺知识与规则校验前放开全自动处理。
3. 本仓库不含任何真实店铺凭据、买家数据、运行期 SQLite 数据库或 API 密钥。

---

## License

Copyright © 2026 **瓴客 OpsDeck**. 本项目采用 [MIT License](https://opensource.org/licenses/MIT) 开源许可。
