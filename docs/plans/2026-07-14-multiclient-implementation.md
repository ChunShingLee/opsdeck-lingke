# 多端运营平台 Implementation Plan

> **For Hermes:** 按任务逐项实现、逐项运行验证，不以页面能打开代替业务验收。

**Goal:** 把现有拼多多客服工具升级为有认证、权限、店铺隔离、审计、Web 后台和 SwiftUI Mac 原生客户端的可运行平台。

**Architecture:** Python 客服核心作为本机服务运行；FastAPI 统一暴露受权 API；Web SPA 与 SwiftUI 客户端共享 API。PyQt 继续保留兼容，不再复制新业务逻辑。

**Tech Stack:** Python 3.11、FastAPI、SQLAlchemy、SQLite、原生 HTML/CSS/JS、SwiftUI、URLSession、Keychain、launchd。

---

### Task 1: 后台身份与权限数据层
- 修改 `database/models.py`
- 新建 `server/security.py`、`server/rbac.py`
- 增加 AdminUser、UserShopAccess、AuthSession、AuditLog
- 测试密码哈希、令牌撤销、角色权限与店铺授权

### Task 2: 脱离 PyQt 的客服运行管理器
- 新建 `core/runtime_manager.py`
- 复用 `PDDChannel.start_account/stop_account`
- 支持单账号/全部启停、状态查询、失败告警
- 测试无真实账号时的状态和错误路径

### Task 3: FastAPI 统一服务
- 新建 `server/app.py`、`server/dependencies.py`、`server/repository.py`
- 登录/退出/me、仪表盘、趋势、店铺、消息、告警、用户、授权、审计、运行控制、报告
- 所有资源按角色和店铺授权过滤
- OpenAPI、健康检查和错误响应验证

### Task 4: 独立 Web 管理后台
- 新建 `web/index.html`、`web/styles.css`、`web/app.js`
- 页面：登录、概览、会话、店铺、告警、团队权限、审计
- 响应式、权限驱动按钮、真实 API、空态与错误态
- 浏览器验证登录与各角色可见性

### Task 5: SwiftUI Mac 原生客户端
- 新建 `native/PDDOperations/Package.swift` 与 Swift 源码
- 原生登录、侧栏、工具栏、指标卡、表格、启停与告警操作
- Keychain 保存令牌，URLSession 调用 API
- `swift build -c release` 与 `.app` 打包验证

### Task 6: 常驻服务与交付
- 新建 LaunchAgent 安装脚本、统一启动/停止/状态脚本
- 启动 API，创建初始 owner，验证 Web 和 Mac 端
- 测试 owner/manager/viewer 权限隔离及审计
- 输出真实缺口：需要拼多多授权/真实店铺在线环境才能验证的外部链路
