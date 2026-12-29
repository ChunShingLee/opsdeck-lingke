/**
 * Shared chrome for War Room static previews.
 * - Full nav (every item is a real page)
 * - Theme persistence across page switches (localStorage)
 */
(function () {
  var THEME_KEY = 'pdd_preview_theme';

  /* ── Theme ── */
  function getTheme() {
    try {
      var t = localStorage.getItem(THEME_KEY);
      return t === 'light' ? 'light' : 'dark';
    } catch (e) {
      return 'dark';
    }
  }

  function applyTheme(theme) {
    var light = theme === 'light';
    document.documentElement.classList.toggle('light', light);
    document.documentElement.classList.toggle('dark', !light);
    try {
      localStorage.setItem(THEME_KEY, light ? 'light' : 'dark');
    } catch (e) {}
    document.querySelectorAll('.theme-toggle, .preview-bar .tgl').forEach(function (btn) {
      btn.setAttribute('aria-pressed', light ? 'true' : 'false');
      btn.textContent = light ? '夜间' : '日间';
      btn.title = light ? '切换到夜间模式' : '切换到日间模式';
    });
  }

  function toggleTheme() {
    applyTheme(getTheme() === 'light' ? 'dark' : 'light');
  }

  // Re-apply on shell load (in case head boot missing)
  applyTheme(getTheme());

  const NAV = [
    { section: '工作台' },
    { id: 'dashboard', href: '01-war-room.html', icon: '◈', label: '作战室' },
    { id: 'reports', href: '06-reports.html', icon: '▤', label: '运营报告' },
    { section: '客服与自动化' },
    { id: 'conversations', href: '02-chat-center.html', icon: '◇', label: '会话中心', count: 7, hot: true },
    { id: 'automation', href: '07-automation.html', icon: '⚡', label: '自动化' },
    { section: '交易与售后' },
    { id: 'orders', href: '08-orders.html', icon: '▣', label: '订单中心' },
    { id: 'aftersales', href: '03-aftersales-kanban.html', icon: '↩', label: '售后工作台', count: 5, hot: true },
    { section: '知识与 Agent' },
    { id: 'knowledge', href: '05-knowledge.html', icon: '☰', label: '知识库' },
    { id: 'ai-hub', href: '04-ai-hub.html', icon: '✦', label: 'AI 中枢', count: 3 },
    { section: '管理' },
    { id: 'accounts', href: '09-accounts.html', icon: '◎', label: '店铺与账号' },
    { id: 'alerts', href: '10-alerts.html', icon: '○', label: '告警中心', count: 2, hot: true },
    { id: 'team', href: '11-team.html', icon: '♟', label: '团队与权限' },
    { id: 'audit', href: '12-audit.html', icon: '≡', label: '操作审计' },
    { id: 'settings', href: '13-settings.html', icon: '⚙', label: '系统设置' },
  ];

  const PREVIEW_LINKS = [
    { href: 'index.html', label: '画廊' },
    { href: '01-war-room.html', label: '作战室', id: 'dashboard' },
    { href: '02-chat-center.html', label: '会话', id: 'conversations' },
    { href: '03-aftersales-kanban.html', label: '售后', id: 'aftersales' },
    { href: '04-ai-hub.html', label: 'AI', id: 'ai-hub' },
    { href: '05-knowledge.html', label: '知识库', id: 'knowledge' },
    { href: '06-reports.html', label: '报告', id: 'reports' },
    { href: '07-automation.html', label: '自动化', id: 'automation' },
    { href: '08-orders.html', label: '订单', id: 'orders' },
    { href: '09-accounts.html', label: '店铺', id: 'accounts' },
    { href: '10-alerts.html', label: '告警', id: 'alerts' },
    { href: '11-team.html', label: '团队', id: 'team' },
    { href: '12-audit.html', label: '审计', id: 'audit' },
    { href: '13-settings.html', label: '设置', id: 'settings' },
  ];

  function renderSidebar(activeId) {
    const parts = ['<div class="side-brand"><span class="mark">P</span> Operations</div>'];
    for (const item of NAV) {
      if (item.section) {
        parts.push(`<div class="side-section">${item.section}</div>`);
        continue;
      }
      const on = item.id === activeId ? ' on' : '';
      const count = item.count != null
        ? `<span class="n-count${item.hot ? ' hot' : ''}">${item.count}</span>`
        : '';
      parts.push(
        `<a class="nav${on}" href="${item.href}" data-nav="${item.id}">` +
        `<span class="n-ico">${item.icon}</span>${item.label}${count}</a>`
      );
    }
    parts.push(
      '<div class="side-foot">' +
      '<div class="side-status"><span class="live"></span>本机服务 · 正常</div>' +
      '<a class="nav side-exit" href="index.html"><span class="n-ico">←</span>预览画廊</a>' +
      '</div>'
    );
    return parts.join('');
  }

  function wirePreviewBar(activeId) {
    const bar = document.querySelector('.preview-bar nav');
    if (!bar) return;
    bar.innerHTML = PREVIEW_LINKS.map(function (l) {
      const on = l.id === activeId || (activeId === 'gallery' && l.href === 'index.html') ? ' on' : '';
      return `<a class="${on.trim()}" href="${l.href}">${l.label}</a>`;
    }).join('');
  }

  function wireThemeToggles() {
    document.querySelectorAll('.theme-toggle, .preview-bar .tgl').forEach(function (btn) {
      // Remove inline handlers that don't persist
      btn.removeAttribute('onclick');
      btn.classList.add('theme-toggle');
      btn.type = 'button';
      btn.onclick = function (e) {
        e.preventDefault();
        toggleTheme();
      };
    });
    applyTheme(getTheme());
  }

  function wireDataHrefs() {
    document.querySelectorAll('[data-href]').forEach(function (el) {
      el.addEventListener('click', function (e) {
        e.preventDefault();
        var href = el.getAttribute('data-href');
        if (href) location.href = href;
      });
    });
  }

  function mount() {
    var side = document.querySelector('aside.side[data-nav-active]');
    var active = side
      ? (side.getAttribute('data-nav-active') || 'dashboard')
      : (document.body.dataset.navActive || 'gallery');
    if (side) side.innerHTML = renderSidebar(active);
    wirePreviewBar(active);
    wireThemeToggles();
    wireDataHrefs();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount);
  } else {
    mount();
  }

  window.WarRoomShell = {
    NAV: NAV,
    getTheme: getTheme,
    applyTheme: applyTheme,
    toggleTheme: toggleTheme,
  };
})();
