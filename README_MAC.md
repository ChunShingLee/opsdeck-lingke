# 瓴客 OpsDeck · macOS 本地部署与运维指南

本文档面向 **macOS 本地常驻部署场景**，说明如何完成环境初始化、LaunchAgent 服务注册、Obsidian 知识库接入、多店拼多多账号管理与日常运维排查。

## 运行架构概览

瓴客 OpsDeck 在 macOS 上采用 **本地优先（Local-First）** 架构运行：

- **统一控制面**：本机 FastAPI 服务（默认仅监听 `127.0.0.1:18765`），承载认证鉴权、5 级 RBAC、店铺隔离、运营指标、知识库同步、售后协同、审计日志与 120+ REST API。
- **Web 作战台（主功能端）**：响应式 SPA，提供作战室、智能会话、订单中心、售后工作台、技能学习中心、知识库、转人工规则、数据洞察、店铺与账号、告警中心、系统设置、团队与权限、操作审计 13 大核心模块。
- **多店运行引擎**：常驻服务内的 `RuntimeManager`，负责多店铺 WebSocket 长连接、消息队列消费、多模态视觉分流、AI Agent 回复与安全守卫。
- **知识存储**：Obsidian Markdown 作为权威正文主存与 Agent 运行时唯一知识源；SQLite 保留为结构化索引、业务数据与离线待同步队列。
- **凭据保险箱**：拼多多密码与 Cookie 加密写入当前 macOS 用户登录 Keychain（经 `pyobjc-framework-Security` 原生调用，不经命令行传参）；SQLite 仅保存不透明引用。
- **应急桌面入口**：保留轻量 PyQt 桌面端与 CLI，用于只读监控与账号启停兜底，复用同一套 FastAPI 鉴权与 RBAC 边界。

---

## 一、安装运行环境与依赖

前置条件：macOS 13+、Python 3.11+（`setup_mac.sh` 会自动检测或安装 `uv` 与 Playwright Chromium）。

```bash
git clone https://github.com/ChunShingLee/opsdeck-lingke.git
cd opsdeck-lingke
bash scripts/setup_mac.sh
```

初始化脚本会自动完成：
1. 检测或安装 `uv` 包管理器；
2. 创建 Python 3.11 虚拟环境 `.venv` 并同步 `uv.lock` 依赖；
3. 安装 Playwright Chromium 浏览器；
4. 校验 macOS 运行路径与基础配置加载。

---

## 二、注册本机常驻服务（LaunchAgent）

```bash
bash scripts/install_operations_service.sh
```

该脚本会注册并拉起用户级 LaunchAgent：

- 服务标签：`com.pdd.operations.server`
- 默认监听：`http://127.0.0.1:18765`（可通过环境变量 `PDD_OPS_PORT` 调整）

常用运维命令：

```bash
bash scripts/operations.sh status    # 健康检查（GET /api/health）
bash scripts/operations.sh start     # 启动服务
bash scripts/operations.sh stop      # 停止服务
bash scripts/operations.sh restart   # 重启服务
bash scripts/operations.sh open-web  # 在默认浏览器打开 Web 作战台
```

服务日志位置：

```text
temp/logs/api-server.log
temp/logs/api-server-error.log
```

---

## 三、首次登录与团队初始化

执行 `bash scripts/operations.sh open-web` 打开 `http://127.0.0.1:18765`：

1. 首次访问自动进入引导流程，创建 `owner` 最高权限管理员账号；
2. 登录后在「**团队与权限**」按需创建成员并分配角色与授权店铺：
   - `owner`：全盘最高权限，支持初始化与关键配置治理；
   - `admin`：成员管理、账号管理、知识与技能治理、审计查看、系统设置；
   - `manager`：授权店铺运营监控、运行控制、售后协同、知识维护与日报生成；
   - `agent`：授权店铺会话接待、人工回复、告警处理、订单与售后查看；
   - `viewer`：授权店铺只读看板、会话与报告查看。

---

## 四、配置模型、视觉路由与通知

在 Web 端「**系统设置**」或本地 `config.json` 中配置：

- **主对话模型**：兼容 OpenAI Chat Completions 协议（如 OpenAI、DeepSeek、火山引擎/豆包、Qwen 或自建 API 网关）；
- **视觉模型（可选）**：用于买家发送图片或视频封面时的多模态分流，区分「纯表情/贴图」与「破损/商品/快递单/截图」业务意图；
- **飞书告警与日报通知（可选）**：配置飞书自定义机器人 Webhook 与签名密钥后，可在页面执行测试推送，自动接收每日运营摘要与关键告警。

---

## 五、接入 Obsidian 双引擎知识库

在「**系统设置**」配置本地 Obsidian Vault 绝对路径，或在 `config.json` 中配置：

```json
{
  "obsidian": {
    "enabled": true,
    "vault_path": "/path/to/your/Obsidian Vault",
    "root": "PDD客服"
  }
}
```

- 推荐目录结构与共存同步机制见 [docs/OBSIDIAN.md](docs/OBSIDIAN.md)。
- 知识分为 **平台规则**、**产品知识**、**客服知识** 三大板块，支持文档上传（PDF / Word / Excel）、URL 采集入库以及从拼多多后台一键同步商品资料。
- **Fail-Closed 安全约束**：当 Vault 不可访问时，Agent 运行时拒绝回退读取过期 SQLite 正文，防止输出过时口径；管理端写入会安全落入 SQLite 离线待同步队列，待 Vault 恢复后人工触发同步。

---

## 六、添加拼多多店铺账号与启动 Runtime

在 Web 端「**店铺与账号**」页面操作：

1. 点击「**添加拼多多账号**」，输入账号后系统将拉起可见的 Chromium 浏览器窗口；
2. 如遇滑块、图形验证码或短信验证，由操作者在浏览器窗口中人工完成；
3. 登录成功后，店铺与账号基础信息写入本地，敏感密码与 Cookie 加密写入 **macOS Keychain**；
4. **安全默认行为**：添加账号不会自动启动自动回复 Runtime，需在页面确认就绪状态后显式点击启动。

---

## 七、AI 治理与安全运行边界

- **提案制自进化**：`proposal_only = true` 与 `auto_publish = false` 为强约束锁。任何对话反馈、诊断洞察或 Hermes 观察结果仅生成 `pending_review` 提案，必须经管理员审核并显式发布后才生效，且支持版本快照回滚。
- **回复守卫（Reply Guard）**：自动剥离推理模型的 `<think>` 思考链、拦截内部指令措辞泄漏与冗余 Markdown，命中风险时直接拦截并转人工、写入审计日志。
- **敏感词与转人工红线**：支持入站/出站双向敏感词检测（如诱导加微信、线下交易），投诉、纠纷、退款与超额补偿默认升级人工处理；系统不擅自向平台提交退款或赔付写操作。

---

## 八、开发模式与质量校验

开发联调（支持热重载）：

```bash
source .venv/bin/activate
python -m uvicorn server.app:app --host 127.0.0.1 --port 18765 --reload
```

命令行兼容工具（复用统一核心与凭据体系）：

```bash
source .venv/bin/activate
python mac_cli.py list
python mac_cli.py start --shop-id <店铺ID>
python mac_cli.py start-all
```

运行全量测试与静态语法检查：

```bash
uv run pytest tests/ -q
uv run python -m compileall -q server core database utils tests
for f in web/js/*.js; do node --check "$f"; done
```
