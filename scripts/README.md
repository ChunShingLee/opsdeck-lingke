# 瓴客 OpsDeck · 脚本与打包工具说明

`scripts/` 目录包含本机 macOS 初始化、常驻服务运维以及可选桌面端打包脚本。

## 目录结构

```text
scripts/
├── setup_mac.sh                    # macOS 一键环境初始化（uv / Python 3.11 / Playwright Chromium）
├── install_operations_service.sh   # 安装并启动用户级 LaunchAgent（com.pdd.operations.server）
├── operations.sh                   # 常驻服务运维入口（status / start / stop / restart / open-web）
├── install_playwright.py           # Playwright 浏览器驱动安装脚本
├── update_customer_voice_prompt.py # 客服语气与回复风格 Prompt 更新工具
├── build_exe.py                    # 可选桌面端打包脚本（PyInstaller + NSIS）
├── build_win_exe.py                # 可选桌面端快速构建脚本
├── agent_customer.spec             # PyInstaller 打包配置
├── version_info.txt                # Windows 可执行文件版本元数据
└── README.md                       # 本说明文档
```

## 常用本机运维（macOS 推荐）

```bash
# 1. 一键初始化 Python 虚拟环境、依赖与 Playwright Chromium
bash scripts/setup_mac.sh

# 2. 注册并启动本机 FastAPI 常驻服务（默认 http://127.0.0.1:18765）
bash scripts/install_operations_service.sh

# 3. 运维控制与打开 Web 作战台
bash scripts/operations.sh status
bash scripts/operations.sh restart
bash scripts/operations.sh open-web
```

## 可选桌面打包脚本

如需打包可选的 PyQt 应急桌面端：

```bash
# 仅检查打包前置依赖
python scripts/build_exe.py --check-only

# 标准发布构建
python scripts/build_exe.py --clean
```
