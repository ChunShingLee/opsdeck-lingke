#!/usr/bin/env python3
"""
macOS / headless-friendly CLI for multi-shop auto-reply.

Examples:
  python mac_cli.py list
  python mac_cli.py start-all
  python mac_cli.py start --shop-id 123456
  python mac_cli.py stop-all
  python mac_cli.py status
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
import time
from typing import Any, Dict, List, Optional

from config import config as _app_config
from core.di_container import configure_standard_services
from database import db_manager
from utils.logger_loguru import get_logger
from utils.playwright_env import resolve_playwright_browsers_path
from utils.path_utils import get_app_dir

configure_standard_services(_app_config)
logger = get_logger("MacCLI")


def _accounts() -> List[Dict[str, Any]]:
    """Load all accounts with shop fields flattened for AutoReply/PDDChannel."""
    try:
        rows = db_manager.get_all_accounts_with_details()  # type: ignore[attr-defined]
        return list(rows or [])
    except Exception as e:
        logger.error(f"读取账号失败: {e}")
        return []


def cmd_list(_: argparse.Namespace) -> int:
    accounts = _accounts()
    if not accounts:
        print("暂无账号。请先用 GUI 添加并登录：python app.py")
        return 0
    print(f"{'店铺ID':<16} {'店铺名':<20} {'用户名':<20} {'状态'}")
    print("-" * 72)
    for a in accounts:
        print(
            f"{str(a.get('shop_id','')):<16} "
            f"{str(a.get('shop_name',''))[:18]:<20} "
            f"{str(a.get('username',''))[:18]:<20} "
            f"{a.get('status')}"
        )
    print(f"\n共 {len(accounts)} 个账号")
    return 0


async def _run_account(account: Dict[str, Any], stop_event: asyncio.Event) -> None:
    from Channel.pinduoduo.pdd_channel import PDDChannel

    channel = PDDChannel()
    shop_id = str(account.get("shop_id") or "")
    user_id = str(account.get("user_id") or "")
    name = account.get("username") or user_id
    logger.info(f"启动自动回复: {name} / shop={shop_id}")

    done = asyncio.Event()

    def on_success():
        logger.info(f"连接成功: {name}")

    def on_failure(err: str):
        logger.error(f"连接失败: {name} → {err}")
        done.set()

    task = asyncio.create_task(
        channel.start_account(
            shop_id=shop_id,
            user_id=user_id,
            on_success=on_success,
            on_failure=on_failure,
        )
    )

    # Wait until stop requested or channel task ends
    stop_waiter = asyncio.create_task(stop_event.wait())
    done_waiter = asyncio.create_task(done.wait())
    finished, pending = await asyncio.wait(
        {task, stop_waiter, done_waiter},
        return_when=asyncio.FIRST_COMPLETED,
    )
    for p in pending:
        p.cancel()

    try:
        channel.request_stop()
    except Exception:
        pass
    if not task.done():
        task.cancel()
        try:
            await task
        except Exception:
            pass
    logger.info(f"已停止: {name}")


async def _start_accounts(selected: List[Dict[str, Any]]) -> int:
    if not selected:
        print("没有可启动的账号")
        return 1

    resolve_playwright_browsers_path(get_app_dir())
    stop_event = asyncio.Event()

    def _handle_sig(*_args):
        logger.info("收到退出信号，正在停止…")
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_sig)
        except NotImplementedError:
            signal.signal(sig, lambda *_: _handle_sig())

    print(f"启动 {len(selected)} 个账号自动回复（Ctrl+C 停止）…")
    tasks = [asyncio.create_task(_run_account(a, stop_event)) for a in selected]
    await asyncio.gather(*tasks, return_exceptions=True)
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    accounts = _accounts()
    if args.shop_id:
        accounts = [a for a in accounts if str(a.get("shop_id")) == str(args.shop_id)]
    if args.username:
        accounts = [a for a in accounts if str(a.get("username")) == str(args.username)]
    return asyncio.run(_start_accounts(accounts))


def cmd_start_all(_: argparse.Namespace) -> int:
    return asyncio.run(_start_accounts(_accounts()))


def cmd_status(_: argparse.Namespace) -> int:
    try:
        from Channel.pinduoduo.core.pdd_utils import (
            get_pdd_connection_summary,
            get_pdd_connected_count,
        )

        print(f"已连接数: {get_pdd_connected_count()}")
        print(get_pdd_connection_summary())
    except Exception as e:
        print(f"状态查询不可用（可能尚未启动连接）: {e}")
        print("提示：CLI 启动中的连接状态在当前进程内有效。")
    return 0


def _obsidian_bridge(vault_override: Optional[str] = None):
    from utils.obsidian_bridge import ObsidianBridge, load_obsidian_config

    cfg = load_obsidian_config(_app_config)
    vault = vault_override or cfg["vault_path"]
    return ObsidianBridge(
        vault_path=vault,
        db_manager=db_manager,
        root=cfg["root"],
    ), cfg


def cmd_obsidian_init(args: argparse.Namespace) -> int:
    bridge, cfg = _obsidian_bridge(args.vault)
    path = bridge.setup()
    # 首次使用默认路径时，写回配置，后续所有客户端复用同一个 Vault。
    if not _app_config.get("obsidian.vault_path") and not args.vault:
        try:
            _app_config.set("obsidian.vault_path", str(bridge.vault_path), save=True)
        except Exception:
            import json
            from pathlib import Path

            p = Path("config.json")
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data.setdefault("obsidian", {})
            data["obsidian"]["vault_path"] = str(bridge.vault_path)
            data["obsidian"].setdefault("root", cfg["root"])
            data["obsidian"].setdefault("enabled", True)
            p.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    print(f"Obsidian 目录已就绪: {path}")
    print(f"仓库路径: {bridge.vault_path}")
    print("Obsidian Markdown 是运行时唯一知识源；SQLite 仅可通过显式迁移命令读取。")
    return 0


def cmd_obsidian_scan(args: argparse.Namespace) -> int:
    bridge, _cfg = _obsidian_bridge(args.vault)
    root = bridge.setup()
    notes = bridge.list_notes()
    if args.shop_id:
        notes = [note for note in notes if str(note.shop_id or "") == str(args.shop_id)]
    if args.note_type:
        notes = [note for note in notes if note.note_type == args.note_type]
    customer_service = sum(note.note_type == "cs" for note in notes)
    products = sum(note.note_type == "product" for note in notes)
    disabled = sum(not note.enabled for note in notes)
    print(f"Vault 根目录: {root}")
    print(
        f"扫描结果: 共 {len(notes)} 篇，客服知识 {customer_service} 篇，"
        f"商品知识 {products} 篇，停用 {disabled} 篇"
    )
    if args.verbose:
        for note in notes:
            state = "启用" if note.enabled else "停用"
            print(
                f"- [{note.note_type}] {note.title}  shop={note.shop_id or '-'}  "
                f"{state}  id={note.note_id}  {note.path}"
            )
    return 0


def cmd_obsidian_search(args: argparse.Namespace) -> int:
    bridge, _cfg = _obsidian_bridge(args.vault)
    bridge.setup()
    hits = bridge.search_notes(args.query, shop_id=args.shop_id, limit=args.limit)
    if not hits:
        print("无匹配笔记")
        return 0
    for i, hit in enumerate(hits, 1):
        print(f"[{i}] {hit['title']}  shop={hit.get('shop_id')}  {hit.get('path')}")
        preview = (hit.get("content") or "").replace("\n", " ")[:120]
        print(f"    {preview}")
    return 0


def cmd_migrate_sqlite_to_obsidian(args: argparse.Namespace) -> int:
    """显式执行历史 SQLite → Obsidian 单向迁移。"""
    from database.legacy_knowledge_service import LegacySQLiteKnowledgeReader

    shops = list(db_manager.get_shops_by_channel("pinduoduo") or [])
    if args.shop_id:
        shops = [shop for shop in shops if str(shop.get("shop_id")) == str(args.shop_id)]
        if not shops:
            print(f"未找到店铺: {args.shop_id}")
            return 2
    if not shops:
        print("没有可迁移的拼多多店铺")
        return 0

    bridge, _cfg = _obsidian_bridge(args.vault)
    bridge.setup()
    reader = LegacySQLiteKnowledgeReader(db_manager)
    totals = {
        "exported": 0,
        "customer_service": 0,
        "products": 0,
        "skipped": 0,
        "errors": 0,
        "shops": 0,
    }
    for shop in shops:
        result = bridge.migrate_legacy_sqlite_shop(
            legacy_reader=reader,
            shop_raw_id=str(shop["shop_id"]),
            shop_name=str(shop.get("shop_name") or ""),
        )
        totals["shops"] += 1
        for key in ("exported", "customer_service", "products", "skipped", "errors"):
            totals[key] += int(result.get(key, 0))
        print(
            f"店铺 {shop['shop_id']}: 导出 {result.get('exported', 0)}，"
            f"客服 {result.get('customer_service', 0)}，商品 {result.get('products', 0)}，"
            f"跳过 {result.get('skipped', 0)}，错误 {result.get('errors', 0)}"
        )
    print("迁移汇总:", totals)
    print("迁移只读取历史 SQLite；不会覆盖已有 Markdown，也不会把 Vault 写回 SQLite。")
    return 1 if totals["errors"] else 0

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="拼多多 Mac 客服 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="列出已保存账号").set_defaults(func=cmd_list)

    s = sub.add_parser("start", help="启动指定店铺/账号自动回复")
    s.add_argument("--shop-id", help="店铺 ID")
    s.add_argument("--username", help="登录用户名")
    s.set_defaults(func=cmd_start)

    sub.add_parser("start-all", help="启动全部账号自动回复").set_defaults(func=cmd_start_all)
    sub.add_parser("status", help="查看连接状态（同进程）").set_defaults(func=cmd_status)

    gui = sub.add_parser("gui", help="启动图形界面")
    gui.set_defaults(func=lambda _a: __import__("app").main() or 0)

    # ---- Obsidian ----
    oi = sub.add_parser("obsidian-init", help="初始化 Obsidian 仓库目录结构")
    oi.add_argument("--vault", help="Vault 路径，默认读 config/环境变量")
    oi.set_defaults(func=cmd_obsidian_init)

    osc = sub.add_parser("obsidian-scan", help="扫描并校验 Obsidian 知识库")
    osc.add_argument("--vault", help="Vault 路径")
    osc.add_argument("--shop-id", help="限定店铺")
    osc.add_argument("--type", dest="note_type", choices=("cs", "product"), help="限定知识类型")
    osc.add_argument("--verbose", action="store_true", help="列出每篇笔记")
    osc.set_defaults(func=cmd_obsidian_scan)

    osr = sub.add_parser("obsidian-search", help="在 Obsidian 笔记里搜索")
    osr.add_argument("query", help="关键词")
    osr.add_argument("--vault", help="Vault 路径")
    osr.add_argument("--shop-id", help="限定店铺")
    osr.add_argument("--limit", type=int, default=10)
    osr.set_defaults(func=cmd_obsidian_search)

    mig = sub.add_parser(
        "migrate-sqlite-to-obsidian",
        help="一次性把历史 SQLite 客服/商品知识迁移到 Obsidian",
    )
    mig.add_argument("--vault", help="Vault 路径")
    mig.add_argument("--shop-id", help="只迁移指定店铺，默认迁移全部已知店铺")
    mig.set_defaults(func=cmd_migrate_sqlite_to_obsidian)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    resolve_playwright_browsers_path(get_app_dir())
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
