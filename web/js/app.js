/* ============================================================
   OpsDeck · app.js — 导航 / 路由 / ⌘K / 事件委托 / boot
   加载顺序：core → views-main → views-work → views-ai
             → views-ops → views-admin → 本文件（最后 boot）
   ============================================================ */
'use strict';

/* ---------- 导航定义（权限门控 + 动态角标） ---------- */
var NAVDEF=[
  {g:'指挥中心'},
  {id:'warroom',ic:'radar',label:'作战室',perm:'dashboard.read'},
  {g:'工作台'},
  {id:'chat',ic:'chat',label:'智能会话',perm:'conversation.read',badge:chatBadge},
  {id:'orders',ic:'pkg',label:'订单中心',perm:'order.read'},
  {id:'aftersale',ic:'box',label:'售后工作台',perm:'aftersales.read',badge:overdueCount},
  {g:'智能体'},
  {id:'ai',ic:'cpu',label:'技能学习中心',perm:'settings.manage',badge:propBadge,v:true},
  {id:'kb',ic:'book',label:'知识库',perm:'knowledge.read'},
  {id:'handoff',ic:'zap',label:'转人工规则',perm:'settings.manage'},
  {g:'经营管理'},
  {id:'analytics',ic:'chart',label:'数据洞察',perm:'dashboard.read'},
  {id:'stores',ic:'user',label:'店铺与账号',perm:'shop.read'},
  {g:'系统'},
  {id:'alerts',ic:'alert',label:'告警中心',perm:'alert.read',badge:openAlerts},
  {id:'settings',ic:'gear',label:'系统设置',perm:'settings.manage'},
  {id:'team',ic:'users',label:'团队与权限',perm:'user.manage'},
  {id:'audit',ic:'list',label:'操作审计',perm:'audit.read'}
];
function renderNav(){
  var html='';
  NAVDEF.forEach(function(n){
    if(n.g){html+='<div class="nav-group">'+n.g+'</div>';return;}
    if(!can(n.perm))return;
    var b=n.badge?n.badge():0;
    html+='<div class="nav-item'+(S.route===n.id?' active':'')+'" data-act="nav" data-arg="'+n.id+'">'+I[n.ic]+' '+n.label+
    (b?'<span class="nbadge'+(n.v?' v':'')+'">'+b+'</span>':'')+'</div>';
  });
  $('#nav').innerHTML=html;
}
function updateBadges(){
  if(!S.me)return;
  renderNav();
  var n=openAlerts();
  var bb=$('#bell-badge');
  bb.textContent=n;bb.hidden=!n;
}

/* ---------- 路由（骨架屏 + 权限 403 + 视图级轮询） ---------- */
var goT=null;
function go(route){
  var r=ROUTES[route];
  if(!r){
    /* 静默回落会把「按钮点了没反应」伪装成正常行为（历史上 data-arg="aftersales"
       对不上 ROUTES.aftersale，点「售后工作台」原地不动，长期无人察觉）。
       回落保留以免白屏，但必须留下痕迹。tests/test_web_api_contract.py 静态兜底。 */
    console.error('[OpsDeck] 未知路由 "'+route+'"，已回落作战室。已注册：',Object.keys(ROUTES).join(', '));
    toast('页面「'+route+'」不存在，已返回作战室','alert','err');
    route='warroom';r=ROUTES.warroom;
  }
  S.route=route;
  renderNav();
  $('#crumb-cur').textContent=r.name;
  var v=$('#view');
  v.className='view'+(r.cls?' '+r.cls:'');
  if($('#drawer-root').classList.contains('open'))closeDrawer();
  if(!can(r.perm)){
    v.innerHTML='<div class="err-panel reveal" style="margin:60px auto;max-width:480px">'+I.lock+
    '<div><b>无访问权限</b><p>当前角色（'+esc(S.me?S.me.role:'—')+'）缺少 <span class="mono">'+esc(r.perm)+'</span> 权限，请联系管理员授权。</p></div></div>';
    return;
  }
  clearViewPolls();
  v.innerHTML=skeleton();v.scrollTop=0;
  clearTimeout(goT);
  goT=setTimeout(function(){
    v.innerHTML=r.render();
    if(r.mount)r.mount();
  },300);
}
Acts.nav=function(el){go(el.getAttribute('data-arg'));};
Acts.goto=function(el){go(el.getAttribute('data-arg'));};
Acts.bell=function(){go('alerts');};
Acts.logout=function(){
  confirmDlg('退出登录','退出后需重新输入密码（7 天会话提前结束）。','退出',function(){
    return apiPost('/auth/logout',{}).catch(function(){}).then(function(){forceLogout('已安全退出');});
  });
};
Acts.theme=function(){
  S.theme=S.theme==='dark'?'light':'dark';
  document.documentElement.setAttribute('data-theme',S.theme);
  localStorage.setItem('pdd_ops_theme',S.theme);
  $('#theme-ic').innerHTML=S.theme==='dark'?I.moon:I.sun;
  toast('已切换至'+(S.theme==='dark'?'深色':'浅色')+'主题','sun');
};

/* ---------- ⌘K 命令面板 ---------- */
var cmdItems=[],cmdSel=0;
function cmdIndex(){
  var items=[];
  NAVDEF.forEach(function(n){
    if(n.g||!can(n.perm))return;
    var hint={warroom:'今日全局状态播报',chat:(chatBadge?chatBadge():0)+' 条待处理',orders:'平台订单投影',aftersale:(overdueCount?overdueCount():0)+' 单已超时',
      ai:(propBadge?propBadge():0)+' 条提案待审',kb:'Obsidian 双向同步',handoff:'硬规则关键词 + AI 判断规则',analytics:'DSR · 趋势 · 日报',stores:'凭据生命周期',
      alerts:(openAlerts?openAlerts():0)+' 条未解决',settings:'LLM · 通知 · 自动化',team:'RBAC 五级角色',audit:'全量操作留痕'}[n.id]||'';
    items.push({g:'页面',ic:n.ic,label:n.label,hint:hint,run:function(){go(n.id);}});
  });
  items.push({g:'快捷操作',ic:'sun',label:'切换深色 / 浅色主题',hint:'全局 CSS 变量',run:function(){Acts.theme();}});
  items.push({g:'快捷操作',ic:'sync',label:'刷新当前页面数据',hint:'立即轮询一次',run:function(){go(S.route);}});
  items.push({g:'快捷操作',ic:'out',label:'退出登录',hint:'结束本机会话',run:function(){Acts.logout();}});
  (S.data.convThreads||[]).slice(0,6).forEach(function(t){
    items.push({g:'会话',ic:'chat',label:t.buyer,hint:esc((t.last_content||'').slice(0,18)),run:function(){S.ui.activeConv=threadKey(t);S.ui.chatMode='im';go('chat');}});
  });
  return items;
}
function renderCmd(q){
  q=(q||'').toLowerCase();
  cmdItems=cmdIndex().filter(function(c){return !q||((c.label+' '+(c.hint||'')).toLowerCase().indexOf(q)>-1);});
  cmdSel=0;
  var html='',lastG='';
  cmdItems.forEach(function(c,i){
    if(c.g!==lastG){html+='<div class="cmdk-group">'+c.g+'</div>';lastG=c.g;}
    html+='<div class="cmdk-item'+(i===0?' sel':'')+'" data-ci="'+i+'">'+(I[c.ic]||I.zap)+' '+esc(c.label)+'<span class="ch">'+esc(c.hint||'')+'</span></div>';
  });
  $('#cmdk-list').innerHTML=html||'<div class="cmdk-empty">没有匹配的命令 —— 试试「售后」「提案」「主题」</div>';
}
function moveSel(d){
  if(!cmdItems.length)return;
  cmdSel=(cmdSel+d+cmdItems.length)%cmdItems.length;
  document.querySelectorAll('.cmdk-item').forEach(function(el){el.classList.toggle('sel',+el.getAttribute('data-ci')===cmdSel);});
  var cur=document.querySelector('.cmdk-item.sel');
  if(cur)cur.scrollIntoView({block:'nearest'});
}
function openCmdk(pre){
  $('#cmdk').classList.add('open');
  var inp=$('#cmdk-input');inp.value=pre||'';renderCmd(pre||'');
  setTimeout(function(){inp.focus();},30);
}
function closeCmdk(){$('#cmdk').classList.remove('open');}
Acts.cmdk=function(){openCmdk('');};
Acts['cmdk-close']=function(){closeCmdk();};

/* ---------- 全局事件委托 ---------- */
document.addEventListener('click',function(e){
  var ci=e.target.closest('.cmdk-item');
  if(ci&&$('#cmdk').classList.contains('open')){
    var item=cmdItems[+ci.getAttribute('data-ci')];
    if(item){closeCmdk();item.run();}
    return;
  }
  var el=e.target.closest('[data-act]');
  if(!el)return;
  var act=el.getAttribute('data-act');
  if(Acts[act])Acts[act](el,e);
});
/* 开关类：托管（data-rt 在 views-main）/ 技能 / 记忆 */
document.addEventListener('change',function(e){
  var t=e.target;
  if(t.matches&&t.matches('.switch input[data-rt]')&&Acts['rt-toggle']){Acts['rt-toggle'](t);return;}
  if(t.matches&&t.matches('.switch input[data-skill]')){
    var id=t.getAttribute('data-ssk')||t.getAttribute('data-skill');
    apiPost('/agent/skills/'+id+'/'+(t.checked?'enable':'disable'),{}).then(function(){
      toast('技能已'+(t.checked?'启用':'停用'),'zap');
      api('/agent/skills').then(function(d){S.data.skills=d.items;if(S.route==='ai'){$('#view').innerHTML=vAI();}});
    }).catch(function(e2){toastErr(e2);t.checked=!t.checked;});
    return;
  }
  if(t.matches&&t.matches('.switch input[data-mem]')){
    var mid=t.getAttribute('data-mem');
    apiPost('/agent/memories/'+mid+'/'+(t.checked?'enable':'disable'),{}).then(function(){
      toast('记忆已'+(t.checked?'启用':'停用'),'brain');
      api('/agent/memories?limit=100').then(function(d){S.data.mems=d.items;if(S.route==='ai'){$('#view').innerHTML=vAI();}});
    }).catch(function(e2){toastErr(e2);t.checked=!t.checked;});
    return;
  }
  if(t.matches&&t.matches('.switch input[data-learn]')){
    apiPatch('/agent/config',{learning_enabled:t.checked}).then(function(){toast('学习捕捉已'+(t.checked?'开启':'关闭'),'brain');})
    .catch(function(e2){toastErr(e2);t.checked=!t.checked;});
  }
});
/* 输入类委托 */
var auditQT=null;
document.addEventListener('input',function(e){
  var t=e.target;if(!t.id)return;
  if(t.id==='conv-q'){S.ui.convQ=t.value;
    var v=$('#view');if(v){var pos=t.selectionStart;$('#view').innerHTML=vChat();renderThread();renderCtx();
      var nt=$('#conv-q');if(nt){nt.focus();try{nt.setSelectionRange(pos,pos);}catch(_){}}}
  }
  if(t.id==='cmdk-input')renderCmd(t.value);
  if(t.id==='chat-ta')grow(t);
  if(t.id==='kb-q'){S.ui.kbQ=t.value;var pos=t.selectionStart;$('#view').innerHTML=vKB();
    var nq=$('#kb-q');if(nq){nq.focus();try{nq.setSelectionRange(pos,pos);}catch(_){}}}
  if(t.id==='audit-q'){clearTimeout(auditQT);auditQT=setTimeout(function(){S.ui.auditQ=t.value;$('#view').innerHTML=vAudit();},220);}
  if(t.id==='ho-kw-q'&&typeof hoKwFilter==='function')hoKwFilter(t);
});
/* 全局键盘 */
document.addEventListener('keydown',function(e){
  var cmdOpen=$('#cmdk').classList.contains('open');
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();
    if(!S.me)return;
    if(cmdOpen)closeCmdk();else openCmdk('');
    return;
  }
  if(e.key==='Escape'){
    if(cmdOpen){closeCmdk();return;}
    if($('#drawer-root').classList.contains('open')){closeDrawer();return;}
    if($('#dialog-root').innerHTML){closeDialog();return;}
  }
  if(cmdOpen&&e.target&&e.target.id==='cmdk-input'){
    if(e.key==='ArrowDown'){e.preventDefault();moveSel(1);}
    else if(e.key==='ArrowUp'){e.preventDefault();moveSel(-1);}
    else if(e.key==='Enter'){e.preventDefault();var c=cmdItems[cmdSel];if(c){closeCmdk();c.run();}}
    return;
  }
  if(e.target&&e.target.id==='chat-ta'&&e.key==='Enter'){
    if(e.ctrlKey||e.metaKey){
      e.preventDefault();
      var ta=e.target,pos=ta.selectionStart||ta.value.length;
      ta.value=ta.value.slice(0,pos)+'\n'+ta.value.slice(pos);
      ta.selectionStart=ta.selectionEnd=pos+1;grow(ta);
    }else{
      e.preventDefault();
      if(Acts['send-reply'])Acts['send-reply']();
    }
  }
});
/* 店铺范围切换 → 重载当前视图 */
document.addEventListener('change',function(e){
  if(e.target&&e.target.id==='scope-sel'){
    S.scope=e.target.value;
    toast('数据范围：'+(S.scope==='all'?'全部店铺':e.target.options[e.target.selectedIndex].text),'pkg');
    if(S.me)go(S.route);
  }
});

/* ---------- boot ---------- */
(async function(){
  if(S.token){
    try{await enterApp();return;}catch(e){/* 令牌失效，走登录流程 */}
  }
  bootAuth();
})();
