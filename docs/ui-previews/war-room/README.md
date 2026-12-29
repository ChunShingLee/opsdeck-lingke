# UI 预览 v2 · Quiet Minimal

拼多多多店 AI 客服运营平台 · 作战台视觉方案（**静态预览 only**，不接 API，不改 `web/`）。

## 设计取向（相对 v1）

| 问题 | v1 | v2 |
|------|----|----|
| 割裂 | 每页不同装饰语言 | 统一壳层 + token |
| 花哨 | 渐变 Hero、彩卡墙、紫气泡 | 灰阶为主，一点强调色 |
| 层级乱 | 边框/阴影/圆角同时抢 | 字重 / 透明度 / 间距 / 1px 线 |
| 功能 | 齐全 | **同等功能**，换表达方式 |

### 原则

1. **一层壳**：侧栏 + 顶栏 + 内容；会话/知识库用全幅 `flush`。
2. **少色**：语义色只作圆点 / 少量 chip；主按钮用反色（fg on bg）。
3. **列表优于卡片**：待办、技能、队列连续列表；店铺/看板 1px 网格。
4. **功能不砍**：状态播报、KPI、待办、店铺矩阵、三栏会话、AI 草稿、四栏售后+抽屉、Agent/Skill/Diff、知识树+Obsidian 同步全部保留。

## 打开

```bash
open docs/ui-previews/war-room/index.html
# 或
cd docs/ui-previews/war-room && python3 -m http.server 8765
```

| 文件 | 页面 | 可点 |
|------|------|------|
| `index.html` | 画廊总览 | ✓ |
| `01-war-room.html` | 作战室 | ✓ |
| `02-chat-center.html` | 会话中心（双模式） | ✓ |
| `03-aftersales-kanban.html` | 售后看板 | ✓ |
| `04-ai-hub.html` | AI 中枢 | ✓ |
| `05-knowledge.html` | 知识库 | ✓ |
| `06-reports.html` | 运营报告 | ✓ |
| `07-automation.html` | 自动化 | ✓ |
| `08-orders.html` | 订单中心 | ✓ |
| `09-accounts.html` | 店铺与账号 | ✓ |
| `10-alerts.html` | 告警中心 | ✓ |
| `11-team.html` | 团队与权限 | ✓ |
| `12-audit.html` | 操作审计 | ✓ |
| `13-settings.html` | 系统设置 | ✓ |
| `shell.js` | 全量侧栏 + 预览导航 | ✓ |
| `shared.css` | 设计系统 | — |

顶栏可切换日/夜。作战室支持 `⌘K`。

## 现网映射（将来实现时）

- `dashboard` → 作战室  
- `conversations` → 三栏会话  
- `aftersales` → 看板 + Drawer  
- `agent` + `learning` → AI 中枢 Tabs  
- `knowledge` → 左树右文档  
