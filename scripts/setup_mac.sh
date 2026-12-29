#!/usr/bin/env bash
# macOS one-shot setup for 瓴客 OpsDeck (opsdeck-lingke)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> 项目目录: $ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "未找到 uv，正在安装…"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "==> 创建 Python 3.11 虚拟环境并安装依赖"
if [ ! -d .venv ]; then
  uv venv --python 3.11
else
  echo "已存在 .venv，跳过创建"
fi
# shellcheck disable=SC1091
source .venv/bin/activate
uv sync

echo "==> 安装 Playwright Chromium"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/Library/Caches/ms-playwright}"
python -m playwright install chromium

echo "==> 冒烟检查"
python - <<'PY'
from utils.playwright_env import resolve_playwright_browsers_path, default_playwright_cache_dir
from utils.path_utils import get_app_dir
p = resolve_playwright_browsers_path(get_app_dir())
print("OK platform paths")
print("  app_dir =", get_app_dir())
print("  playwright =", p)
print("  default cache =", default_playwright_cache_dir())
import config  # noqa: F401
print("OK config import")
PY

cat <<EOF

依赖安装完成。

下一步安装本机 FastAPI 服务:
  bash "$ROOT/scripts/install_operations_service.sh"

打开 Web 管理后台:
  bash "$ROOT/scripts/operations.sh" open-web

构建并安装 SwiftUI Mac 客户端:
  bash "$ROOT/scripts/build_native_mac.sh"
  bash "$ROOT/scripts/operations.sh" open-mac

兼容 PyQt / CLI 仍可使用:
  source "$ROOT/.venv/bin/activate"
  python "$ROOT/app.py"
  python "$ROOT/mac_cli.py" list

注意:
  1. 拼多多登录遇到验证码、滑块或短信验证时必须由用户在可见浏览器中完成
  2. 拼多多密码与 Cookie 只存当前 macOS 用户的登录 Keychain
  3. Obsidian Markdown 是唯一运行时知识源
  4. 添加账号不会自动启动 Runtime，需在管理端明确点击启动
EOF
