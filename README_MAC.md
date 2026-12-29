# 拼多多客服运营平台 · macOS 使用说明

本项目基于 [JC0v0/Customer-Agent](https://github.com/JC0v0/Customer-Agent) 改造，当前 macOS 主交付形态为：

- 后台：Python/FastAPI 本机常驻服务
- 管理端：响应式 Web SPA
- 运行引擎：拼多多登录、WebSocket、消息发送与 AI Agent
- 知识库：Obsidian Markdown 正文主存 + SQLite 永久兼容/索引/离线安全层
- 敏感凭据：macOS Keychain

**Web 管理后台是唯一功能端。** PyQt 客户端与现有 SQLite 数据长期保留，降级为「只读监控 + 账号启停」应急兜底入口，不再要求与 Web 功能对齐，也不会被删除或清空。

SwiftUI Mac 原生端已于 2026-07-26 下线归档，源码见 tag `archive/swiftui-mac-client`；调整原因见 [docs/plans/2026-07-26-refactor-goal.md](docs/plans/2026-07-26-refactor-goal.md)。

## 一、安装依赖

```bash
cd /Users/lee/Projects/pdd-mac-customer-agent
bash scripts/setup_mac.sh
```

脚本会：

1. 安装或使用 `uv`。
2. 创建 Python 3.11 虚拟环境 `.venv`。
3. 安装项目依赖。
4. 安装 Playwright Chromium。
5. 检查 macOS 路径和配置加载。

## 二、安装本机后台服务

```bash
bash scripts/install_operations_service.sh
```

该脚本安装并启动用户级 LaunchAgent：

```text
com.pdd.operations.server
```

默认监听：

```text
http://127.0.0.1:18765
```

查看状态：

```bash
bash scripts/operations.sh status
```

手动控制服务：

```bash
bash scripts/operations.sh start
bash scripts/operations.sh stop
bash scripts/operations.sh restart
```

服务日志：

```text
temp/logs/api-server.log
temp/logs/api-server-error.log
```

## 三、使用 Web 管理后台

```bash
bash scripts/operations.sh open-web
```

或直接访问：

```text
http://127.0.0.1:18765
```

首次打开时创建 owner。后续可在“团队与权限”中创建 admin、manager、agent、viewer，并为非管理员角色分配可访问店铺。

## 四、Web 端已实现页面

Web 端与后端共用同一套 FastAPI API 与 RBAC：

1. 概览
2. 会话
3. 店铺与账号
4. 告警
5. 运营报告
6. 知识库
7. 团队与权限
8. 操作审计
9. 系统设置

“店铺与账号”页面支持：

- 可视浏览器登录拼多多账号
- 验证账号
- 删除账号
- 单账号启动/停止
- 全部启动/停止
- 显示验证状态、Keychain 凭据状态、启动条件和 Runtime 状态

## 五、拼多多凭据如何保存

新账号登录成功后：

- 密码和 Cookie 写入当前 macOS 用户的登录 Keychain。
- SQLite 只保存一个不可用于直接登录的 `credential_ref` 与版本号。
- Web 端与 API 均不会返回密码、Cookie 或该引用。
- Keychain 锁定或记录缺失时，Runtime 会显示未就绪，而不是回退到 SQLite 明文。
- 删除账号、店铺或渠道后，系统会继续清理关联 Keychain 项。

如看到“凭据不可用”：

1. 确认当前用户已解锁登录钥匙串。
2. 在“店铺与账号”重新添加账号。
3. 不要手工把密码写回数据库或配置文件。

## 六、SQLite 与 Obsidian 共存知识库

配置示例：

```json
{
  "obsidian": {
    "enabled": true,
    "vault_path": "/Users/lee/Documents/Obsidian Vault",
    "root": "PDD客服"
  }
}
```

常用命令：

```bash
source .venv/bin/activate
python mac_cli.py obsidian-init --vault "/path/to/your/vault"
python mac_cli.py obsidian-scan --verbose
python mac_cli.py obsidian-search "退款" --shop-id 店铺ID
python mac_cli.py migrate-sqlite-to-obsidian
```

说明：

- 知识库固定为平台规则、产品知识和客服知识三个板块。旧“平台规格”目录名只用于兼容读取，不再作为产品文案。
- Obsidian 是三类知识正文权威主存；Vault 健康时先写 Markdown，再刷新 SQLite 兼容投影。
- SQLite 永久保留，负责 PyQt 兼容、结构化索引/映射、业务数据和离线待同步队列，任何同步都不会清表或删除旧数据；Vault 不可用时，知识型自动回复会明确暂停，而不是读取 SQLite 旧正文。
- Vault 不可用时，新增/更新会写入 SQLite 并标记离线待同步；删除会被阻止，防止 Obsidian 正文与 SQLite 状态分叉。
- `obsidian-init`：初始化平台规则、产品知识、客服知识目录结构。
- `obsidian-scan`：扫描、校验和统计 Markdown，不会删除或覆盖 SQLite。
- `migrate-sqlite-to-obsidian`：将历史 SQLite 三板块非破坏性迁移到 Obsidian；已有 Markdown 人工修改会跳过，不覆盖。
- `obsidian-search`：直接搜索当前 Vault。
- 已移除旧的 `obsidian-import` / `obsidian-export` 双向覆盖语义。

详见 [`docs/OBSIDIAN.md`](docs/OBSIDIAN.md)。

## 七、Agent、Prompt、Skill 与 Hermes

Web 设置页提供完整 Agent 治理入口：

- 运行后端可选择 `builtin` 或 OpenAI-compatible Hermes Agent；默认保持 `builtin`，切换必须由管理员显式保存。
- Hermes 可配置 endpoint、model 和可选 API Key，并可在设置页执行健康检查；API 响应只返回“是否已配置”，不会回传 Key。
- Hermes 也可在 `builtin` 继续承担生产回复时作为独立观察者，从人工反馈生成 `pending_review` 提案。
- 完整 Prompt 包含角色、语气、回复风格、语言与术语策略、少样本示例、行为指令、禁答规则和转人工规则。
- Skill 支持触发短语、所需工具、成功标准、作用域、优先级、风险级别、来源、启用/停用和版本快照；运行时只加载已启用 Skill，依赖声明不会授予工具权限。
- 自进化采用“观察/反馈 → 生成提案 → 人工审核 → 显式发布 → 版本与回滚”。`proposal_only=true`、`auto_publish=false` 为强制安全锁。
- 知识类和平台规则类提案不能由 Agent 自动写入生产知识，必须回到知识库人工确认。

## 八、添加拼多多账号

在 Web 端“店铺与账号”页面操作：

1. 点击“添加拼多多账号”。
2. 输入账号后，系统打开可见 Chromium。
3. 如果出现滑块、图形验证码或短信验证，由用户在浏览器中完成。
4. 登录成功后返回店铺与账号信息。
5. 明确点击“启动”后才启动 Runtime；添加账号本身不会自动启动。

不要在无人值守情况下尝试绕过验证码。真实消息回复也必须在确认回复对象和具体内容后执行。

## 九、开发运行与测试

直接启动 API：

```bash
source .venv/bin/activate
python -m uvicorn server.app:app --host 127.0.0.1 --port 18765 --reload
```

运行 Python 回归：

```bash
source .venv/bin/activate
uv run pytest tests/ -q
uv run python -m compileall -q server core database utils tests
for f in web/js/*.js; do node --check "$f"; done
```

## 十、兼容 CLI / PyQt（应急兜底）

兼容命令仍保留：

```bash
source .venv/bin/activate
python mac_cli.py list
python mac_cli.py start --shop-id 店铺ID
python mac_cli.py start-all
python mac_cli.py gui
```

这些入口复用同一套拼多多核心代码。新管理能力只在 Web 端维护。未确认前不要停止或删除仍在使用的旧 PyQt 进程。

## 十一、待完成项

- 真实账号重新验证、店铺/账号信息读取与 Cookie 刷新已通过；验证码/短信仅在实际风控触发时由操作者配合。
- 验证真实 WebSocket 长连接、断线重连和买家消息接收。
- 经操作者批准后验证第一条精确人工回复，再单独批准 AI 回复。
- 完成 manager/agent/viewer 的浏览器端 E2E 权限矩阵。
- **AI 自动回复稳定性攻坚（阶段 1，最高优先）**：真实流量回复失败率 34.5%、平均首响 3.8 分钟，均越过平台 3 分钟考核线。目标：失败率 <5%、3 分钟达标率 ≥90%。
- 店铺质量快照（经典 DSR + 扩展官方评分）采集/落库/展示已落地，待真实店铺字段命中验收；本地3分钟与官方3分钟分开展示。更完整的历史任务仍可继续迭代。
