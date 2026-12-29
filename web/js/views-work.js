/* ============================================================
   OpsDeck · views-work.js — 售后工作台
   数据源：/api/commerce/workbench · /api/commerce/summary
   工作流：new → collecting_evidence → draft_ready → awaiting_official
          → official_submitted / closed（或 ignored）
   视图：类型 Tab（售后单 / 工单 / 申诉·复议）+ 售后子类型筛选
         + 看板 / 列表 双视图
   安全：官方写操作永不自动化 —— preview 仅产出官方后台链接（official_handoff）
   ============================================================ */
'use strict';
var WBCOLS={todo:'待处理',draft:'方案就绪',official:'待官方回执',done:'已完成'};
var WBCOLC={todo:'var(--amber)',draft:'var(--violet)',official:'var(--blue)',done:'var(--green)'};
function wbCol(st){return st==='draft_ready'?'draft':st==='awaiting_official'?'official':(st==='official_submitted'||st==='closed')?'done':'todo';}
function wbKey(it){return it.shop_id+'|'+it.resource_type+'|'+it.external_id;}
function wbPerm(it){return {after_sales:'aftersales.manage',ticket:'ticket.manage',appeal:'appeal.manage',reconsideration:'appeal.manage'}[it.resource_type]||'aftersales.manage';}
var RESTYPE={after_sales:'售后单',ticket:'工单',appeal:'申诉',reconsideration:'复议'};
var PRIOC={urgent:'chip-red',high:'chip-amber',medium:'chip-violet',normal:'chip',low:'chip'};
var PRIOL={urgent:'紧急',high:'高',medium:'中',normal:'普通',low:'低'};
var TIERC={auto:'chip-green',semi_auto:'chip-amber',human_ai:'chip-violet'};
var TIERL={auto:'自动',semi_auto:'半自动',human_ai:'人机协同'};
/* 类型 Tab：申诉与复议合并展示 */
var WBTABS=[['after_sales','售后单'],['ticket','工单'],['appeal','申诉·复议']];
/* 售后子类型配色：1=仅退款 2=退货退款 3=换货 */
function subtypeCls(it){var c=String(it.case_type);return c==='1'?'chip-amber':c==='2'?'chip-blue':c==='3'?'chip-violet':'chip';}
/* 工单业务类型：平台未返回名称时是"业务类型（代码 N）"兜底文案，回退为通用标签 */
function ticketBizLabel(it){var b=it.business_type_display||'';return (b&&b.indexOf('代码')<0)?b:'平台工单';}

/* ---------- 说人话：状态中文 + 分诊 ---------- */
var WBSL={new:'待处理',collecting_evidence:'收集举证',draft_ready:'草稿待审',awaiting_official:'待官方回执',official_submitted:'已提交官方',closed:'已完成',ignored:'已忽略'};
var WBSLC={new:'chip-amber',collecting_evidence:'chip-amber',draft_ready:'chip-violet',awaiting_official:'chip-blue',official_submitted:'chip-green',closed:'chip-green',ignored:'chip'};
function wbStatusCN(st){return WBSL[st]||st;}
function triageChip(it){
  return it.auto_eligible
    ?'<span class="chip chip-green">'+I.check+' AI可处理</span>'
    :'<span class="chip chip-amber">'+I.user+' 需人工</span>';
}
function triageBanner(it){
  var ok=!!it.auto_eligible;
  return '<div class="triage '+(ok?'t-ok':'t-warn')+'"><span class="co-t">'+
  (ok?I.check+' AI 可自动处理':I.user+' 需人工处理')+'</span><span>'+esc(it.triage_note||'')+'</span></div>';
}

/* ---------- 数据辅助 ---------- */
function wbAll(){return S.data.workbench||[];}
function isAppeal(it){return it.resource_type==='appeal'||it.resource_type==='reconsideration';}
function tabItems(tab){
  return wbAll().filter(function(it){return tab==='appeal'?isAppeal(it):it.resource_type===tab;});
}
function wbFiltered(){
  var tab=S.ui.wbTab||'after_sales';
  var items=tabItems(tab);
  var showIg=S.ui.showIgnored;
  items=items.filter(function(it){return showIg?true:it.workflow_status!=='ignored';});
  if(tab==='after_sales'&&S.ui.wbSubtype){
    items=items.filter(function(it){return (it.type_name||'未分类')===S.ui.wbSubtype;});
  }
  if(S.ui.wbTriage==='auto')items=items.filter(function(it){return it.auto_eligible;});
  else if(S.ui.wbTriage==='human')items=items.filter(function(it){return !it.auto_eligible;});
  return items;
}
function wbDone(it){return it.workflow_status==='closed'||it.workflow_status==='official_submitted';}
function wbOverdue(it){return it.deadline_at&&!wbDone(it)&&it.workflow_status!=='ignored'&&new Date(it.deadline_at).getTime()<Date.now();}
function wbSyncTime(){
  var mx=0;
  wbAll().forEach(function(it){var t=it.synced_at?new Date(it.synced_at).getTime():0;if(t>mx)mx=t;});
  return mx?fmtISO(new Date(mx).toISOString(),true):'—';
}

/* ---------- 卡片 ---------- */
function wbTopChips(it){
  var h=triageChip(it);
  if(it.resource_type==='after_sales'){
    h+='<span class="chip '+subtypeCls(it)+'">'+esc(it.type_name||'未分类')+'</span>';
  }else if(it.resource_type==='ticket'){
    h+='<span class="chip chip-blue">'+esc(ticketBizLabel(it))+'</span>';
  }else{
    h+='<span class="chip chip-violet">'+esc(RESTYPE[it.resource_type]||it.resource_type)+'</span>';
  }
  var p=it.priority||'normal';
  if(p!=='normal'&&p!=='low')h+='<span class="chip '+PRIOC[p]+'">'+PRIOL[p]+'</span>';
  if(it.punished)h+='<span class="chip chip-red">已处罚</span>';
  return h;
}
function wbStatusLine(it){
  if(it.resource_type==='ticket'){
    var ts=it.display_status||it.source_title;
    return ts?'<div class="wb-status wb-act">'+esc(ts)+'</div>':'';
  }
  if(it.resource_type==='after_sales'){
    return it.source_title?'<div class="wb-status">'+esc(it.source_title)+'</div>':'';
  }
  return it.source_status?'<div class="wb-status">'+esc(it.source_status)+'</div>':'';
}
function wbCard(it){
  var amt=(it.resource_type==='after_sales'&&it.refund_amount!=null)?'<b class="wb-amt mono">'+fmtMoney(it.refund_amount)+'</b>':'';
  return '<div class="kb-card'+(wbOverdue(it)?' overdue':'')+'" draggable="'+can(wbPerm(it))+'" data-id="'+esc(wbKey(it))+'" data-act="open-ticket" data-arg="'+esc(wbKey(it))+'">'+
  '<div class="kb-top">'+wbTopChips(it)+'</div>'+
  '<div class="kb-title">'+esc(it.title||('('+it.external_id+')'))+'</div>'+
  wbStatusLine(it)+
  (it.reason?'<div class="kb-reason">'+esc(it.reason)+'</div>':'')+
  '<div class="kb-meta">'+
  (wbDone(it)?'<span class="chip chip-green">'+(it.workflow_status==='closed'?'已关闭':'官方已受理')+'</span>':deadlineHTML(it.deadline_at))+
  amt+'</div>'+
  '<div class="kb-foot">'+
  (it.assignee?'<span class="chip">'+I.user+' '+esc(it.assignee)+'</span>':'')+
  (it.ai_suggestion?'<span class="chip chip-violet">'+I.spark+' AI</span>':'')+'</div></div>';
}

/* ---------- 看板视图 ---------- */
function wbBoardHTML(){
  return '<div class="kb-board">'+Object.keys(WBCOLS).map(function(c){
    return '<div class="kb-col" data-col="'+c+'"><div class="kb-col-head"><span class="kb-dot" style="background:'+WBCOLC[c]+'"></span>'+WBCOLS[c]+' <b class="mono" id="wbn-'+c+'">0</b></div><div class="kb-cards" id="wbc-'+c+'"></div></div>';
  }).join('')+'</div>';
}
function renderBoard(list){
  Object.keys(WBCOLS).forEach(function(c){
    var box=$('#wbc-'+c);if(!box)return;
    var arr=list.filter(function(it){return wbCol(it.workflow_status)===c;})
      .sort(function(a,b){return (b.priority_score||0)-(a.priority_score||0);});
    box.innerHTML=arr.map(wbCard).join('')||'<div class="kb-empty">空</div>';
    var n=$('#wbn-'+c);if(n)n.textContent=arr.length;
  });
}

/* ---------- 列表视图 ---------- */
function wbListHTML(list){
  if(!list.length)return '<div class="kb-empty" style="padding:40px">当前筛选下暂无工作项</div>';
  var rows=list.slice().sort(function(a,b){return (b.priority_score||0)-(a.priority_score||0);}).map(function(it){
    var typeCell=it.resource_type==='after_sales'
      ?'<span class="chip '+subtypeCls(it)+'">'+esc(it.type_name||'未分类')+'</span>'
      :it.resource_type==='ticket'
      ?'<span class="chip chip-blue">'+esc(ticketBizLabel(it))+'</span>'
      :'<span class="chip chip-violet">'+esc(RESTYPE[it.resource_type])+'</span>';
    var status=it.resource_type==='ticket'?(it.display_status||it.source_title||'—'):(it.source_title||it.source_status||'—');
    var p=it.priority||'normal';
    return '<tr data-act="open-ticket" data-arg="'+esc(wbKey(it))+'" class="'+(wbOverdue(it)?'row-abnormal':'')+'">'+
    '<td>'+typeCell+(it.punished?' <span class="chip chip-red">罚</span>':'')+'</td>'+
    '<td><div class="row-name" style="font-weight:700">'+esc(it.title||it.external_id)+'</div>'+
    (it.reason?'<div style="font-size:11px;color:var(--muted);margin-top:2px">'+esc(it.reason)+'</div>':'')+'</td>'+
    '<td style="max-width:220px"><span style="font-size:12px">'+esc(status)+'</span></td>'+
    '<td>'+(it.refund_amount!=null?'<b class="mono">'+fmtMoney(it.refund_amount)+'</b>':'—')+'</td>'+
    '<td>'+(wbDone(it)?'<span class="chip chip-green">'+(it.workflow_status==='closed'?'已关闭':'已提交官方')+'</span>':deadlineHTML(it.deadline_at))+'</td>'+
    '<td>'+triageChip(it)+'</td>'+
    '<td><span class="chip '+PRIOC[p]+'">'+PRIOL[p]+'</span></td></tr>';
  }).join('');
  return '<div class="tbl-wrap"><table class="tbl"><thead><tr>'+
  '<th>类型</th><th>商品 / 标题</th><th>状态 / 诉求</th><th>金额</th><th>截止</th><th>分诊</th><th>优先级</th>'+
  '</tr></thead><tbody>'+rows+'</tbody></table></div>';
}

/* ---------- 页面骨架 ---------- */
function wbTabsHTML(){
  var cur=S.ui.wbTab||'after_sales';
  return '<div class="tabs" id="wb-tabs">'+WBTABS.map(function(t){
    var n=tabItems(t[0]).length;
    return '<span class="tab'+(cur===t[0]?' active':'')+'" data-act="wb-tab" data-arg="'+t[0]+'">'+t[1]+(n?'<span class="tbadge">'+n+'</span>':'')+'</span>';
  }).join('')+'</div>';
}
function wbSubtypesHTML(){
  if((S.ui.wbTab||'after_sales')!=='after_sales')return '';
  var m={},total=0;
  wbAll().forEach(function(it){if(it.resource_type==='after_sales'){total++;var k=it.type_name||'未分类';m[k]=(m[k]||0)+1;}});
  var keys=Object.keys(m).sort(function(a,b){return m[b]-m[a];});
  var cur=S.ui.wbSubtype;
  return '<div class="subchips">'+
  '<span class="subchip'+(!cur?' active':'')+'" data-act="wb-subtype" data-arg="">全部 <b>'+total+'</b></span>'+
  keys.map(function(k){return '<span class="subchip'+(cur===k?' active':'')+'" data-act="wb-subtype" data-arg="'+esc(k)+'">'+esc(k)+' <b>'+m[k]+'</b></span>';}).join('')+
  '</div>';
}
function wbTriageHTML(){
  var items=tabItems(S.ui.wbTab||'after_sales').filter(function(it){return S.ui.showIgnored?true:it.workflow_status!=='ignored';});
  var auto=items.filter(function(it){return it.auto_eligible;}).length;
  var human=items.length-auto;
  var cur=S.ui.wbTriage;
  return '<div class="subchips">'+
  '<span class="subchip'+(!cur?' active':'')+'" data-act="wb-triage" data-arg="">全部 <b>'+items.length+'</b></span>'+
  '<span class="subchip'+(cur==='auto'?' active':'')+'" data-act="wb-triage" data-arg="auto">AI可处理 <b>'+auto+'</b></span>'+
  '<span class="subchip'+(cur==='human'?' active':'')+'" data-act="wb-triage" data-arg="human">需人工 <b>'+human+'</b></span>'+
  '</div>';
}
function wbViewToggleHTML(){
  var v=S.ui.wbView||'board';
  return '<div class="vtoggle">'+
  '<span class="vt'+(v==='board'?' active':'')+'" data-act="wb-view" data-arg="board">'+I.box+' 看板</span>'+
  '<span class="vt'+(v==='list'?' active':'')+'" data-act="wb-view" data-arg="list">'+I.list+' 列表</span></div>';
}
function vAftersale(){
  if(S.data.wbErr&&!S.data.workbench)return errHTML(S.data.wbErr,'refresh-wb');
  var sm=S.data.commSummary||{};
  return pageHead('售后工作台','售后单 / 工单 / 申诉统一工作流 — 类型分 Tab · 子类型筛选 · 拖拽流转 · AI 方案 · 官方提交永远由人完成',
  '<div style="display:flex;gap:8px;align-items:center">'+
  '<span class="sync-time mono" id="wb-sync-time"></span>'+
  (can('aftersales.manage')||can('ticket.manage')?'<button class="btn btn-primary btn-sm" data-act="wb-sync-all">'+I.sync+' 同步全部</button>':'')+
  (can('aftersales.manage')?'<button class="btn btn-sm" data-act="wb-sync" data-arg="aftersales">售后</button>':'')+
  (can('ticket.manage')?'<button class="btn btn-sm" data-act="wb-sync" data-arg="work-orders">工单</button>':'')+
  '<button class="btn btn-ghost btn-sm" id="wb-ig-btn" data-act="wb-toggle-ignored"></button></div>')+
  '<div class="list-stats">'+
  '<div class="ls-card a reveal"><b>'+(sm.after_sales_due!=null?sm.after_sales_due:'—')+'</b><span>售后临期</span></div>'+
  '<div class="ls-card reveal"><b>'+(sm.work_items_open!=null?sm.work_items_open:'—')+'</b><span>待办工作项</span></div>'+
  '<div class="ls-card v reveal"><b>'+(sm.workbench_ai_suggested!=null?sm.workbench_ai_suggested:'—')+'</b><span>AI 已建议</span></div>'+
  '<div class="ls-card g reveal"><b>'+(sm.workbench_awaiting_official!=null?sm.workbench_awaiting_official:'—')+'</b><span>待官方回执</span></div></div>'+
  wbTabsHTML()+
  '<div class="wb-toolbar"><div style="display:flex;flex-direction:column;gap:6px">'+wbSubtypesHTML()+wbTriageHTML()+'</div><div style="margin-left:auto">'+wbViewToggleHTML()+'</div></div>'+
  '<div id="wb-body"></div>';
}

/* ---------- 渲染 ---------- */
function renderWB(){
  if(S.route!=='aftersale')return;
  var tabs=$('#wb-tabs');if(tabs)tabs.outerHTML=wbTabsHTML();
  var tb=$('.wb-toolbar');if(tb)tb.innerHTML='<div style="display:flex;flex-direction:column;gap:6px">'+wbSubtypesHTML()+wbTriageHTML()+'</div><div style="margin-left:auto">'+wbViewToggleHTML()+'</div>';
  var st=$('#wb-sync-time');if(st)st.textContent='数据截至 '+wbSyncTime();
  var list=wbFiltered();
  var body=$('#wb-body');
  if(body)body.innerHTML=(S.ui.wbView==='list')?wbListHTML(list):wbBoardHTML();
  if((S.ui.wbView||'board')==='board')renderBoard(list);
  var ig=wbAll().filter(function(it){return it.workflow_status==='ignored';}).length;
  var igBtn=$('#wb-ig-btn');if(igBtn)igBtn.innerHTML=(S.ui.showIgnored?'隐藏已忽略':'显示已忽略 '+ig);
}
function mountAftersale(){
  setPoll('wb','/commerce/workbench'+scopeQ('limit=300'),20,function(d,e){
    if(d){S.data.workbench=d.items;S.data.wbErr=null;}else S.data.wbErr=e;
    renderWB();
  });
  api('/commerce/summary'+scopeQ()).then(function(d){S.data.commSummary=d;
    if(S.route==='aftersale'){$('#view').innerHTML=vAftersale();renderWB();}
  }).catch(function(){});
  renderWB();
}
function overdueCount(){
  return wbAll().filter(wbOverdue).length;
}
Acts['refresh-wb']=function(){mountAftersale();};
Acts['wb-tab']=function(el){S.ui.wbTab=el.getAttribute('data-arg');S.ui.wbSubtype=null;renderWB();};
Acts['wb-subtype']=function(el){S.ui.wbSubtype=el.getAttribute('data-arg')||null;renderWB();};
Acts['wb-triage']=function(el){S.ui.wbTriage=el.getAttribute('data-arg')||null;renderWB();};
Acts['wb-view']=function(el){S.ui.wbView=el.getAttribute('data-arg');renderWB();};
Acts['wb-toggle-ignored']=function(){S.ui.showIgnored=!S.ui.showIgnored;renderWB();};
Acts['wb-sync']=function(el){
  var map={aftersales:'/aftersales/sync','work-orders':'/work-orders/sync'};
  el.disabled=true;var old=el.textContent;el.textContent='…';
  apiPost(map[el.getAttribute('data-arg')]||'/aftersales/sync',{shop_id:S.scope}).then(function(r){
    toast('同步完成 · 抓取 '+r.fetched+' 条，入库 '+r.stored+' 条','sync');mountAftersale();
  }).catch(function(e){toastErr(e,'同步失败');}).finally(function(){el.disabled=false;el.textContent=old;});
};
Acts['wb-sync-all']=function(el){
  el.disabled=true;var old=el.innerHTML;el.innerHTML='同步中…';
  apiPost('/aftersales/sync',{shop_id:S.scope}).then(function(r1){
    return apiPost('/work-orders/sync',{shop_id:S.scope}).then(function(r2){
      toast('同步完成 · 售后 '+r1.fetched+' 条 / 工单 '+r2.fetched+' 条','sync');mountAftersale();
    });
  }).catch(function(e){toastErr(e,'同步失败');}).finally(function(){el.disabled=false;el.innerHTML=old;});
};

/* ---------- 工单抽屉 ---------- */
function findWb(key){return (S.data.workbench||[]).filter(function(it){return wbKey(it)===key;})[0];}
function wbDrawerActions(it,key,perm,pk){
  if(!perm)return '<p class="dr-hint">当前账号无该资源的管理权限（'+esc(wbPerm(it))+'），仅可查看</p>';
  var st=it.workflow_status,done=wbDone(it);
  var h='';
  /* 主按钮 = 当前状态的下一步（一条线走完，不给多余按钮） */
  if(done){
    h+='<button class="btn btn-primary btn-sm" data-act="wb-result" data-arg="'+esc(key)+'" data-rs="closed">'+I.check+' 归档关闭</button>';
  }else if(st==='awaiting_official'){
    h+='<button class="btn btn-primary btn-sm" data-act="wb-result" data-arg="'+esc(key)+'" data-rs="official_submitted">'+I.check+' 官方已受理</button>';
  }else if(pk&&st==='draft_ready'){
    h+='<button class="btn btn-primary btn-sm" data-act="wb-confirm" data-arg="'+esc(key)+'">'+I.check+' 我已在后台提交</button>';
  }else if(st==='draft_ready'){
    h+='<button class="btn btn-primary btn-sm" data-act="wb-preview" data-arg="'+esc(key)+'">'+I.eye+' 打开后台入口</button>';
  }else{
    h+='<button class="btn btn-primary btn-sm" data-act="wb-suggest" data-arg="'+esc(key)+'">'+I.spark+' AI 生成话术</button>';
  }
  if(!done&&st!=='ignored')h+='<button class="btn btn-danger-ghost btn-sm" data-act="wb-result" data-arg="'+esc(key)+'" data-rs="ignored">忽略</button>';
  return h;
}
function drawerHTML(it){
  var key=wbKey(it),perm=can(wbPerm(it));
  var pk=(S.data.previewKeys||{})[key];
  var st=it.workflow_status;
  var typeChip=it.resource_type==='after_sales'
    ?'<span class="chip '+subtypeCls(it)+'">'+esc(it.type_name||'未分类')+'</span>'
    :it.resource_type==='ticket'
    ?'<span class="chip chip-blue">'+esc(ticketBizLabel(it))+'</span>'
    :'<span class="chip chip-violet">'+esc(RESTYPE[it.resource_type])+'</span>';
  var hasDraft=!!(it.draft_text||'').trim();
  return '<div class="drawer-mask" data-act="close-drawer"></div><aside class="drawer reveal">'+
  '<div class="dr-head"><div><div class="dr-title">'+esc(it.title||it.external_id)+'</div>'+
  '<div class="dr-sub mono">'+typeChip+' <span style="margin-left:6px">'+esc(it.external_id)+'</span></div></div>'+
  '<button class="icon-btn" data-act="close-drawer">'+I.x+'</button></div>'+
  '<div class="dr-body">'+

  /* 分诊结论：一眼看懂这单 AI 能不能处理 */
  triageBanner(it)+

  /* 概览 */
  '<div class="dr-sec"><h4>概览</h4>'+
  '<div class="dr-row"><span>处理状态</span><span class="chip '+(WBSLC[st]||'chip')+'">'+wbStatusCN(st)+'</span></div>'+
  (it.refund_amount!=null?'<div class="dr-row"><span>退款金额</span><b class="mono">'+fmtMoney(it.refund_amount)+'</b></div>':'')+
  '<div class="dr-row"><span>截止时间</span>'+deadlineHTML(it.deadline_at)+'</div>'+
  (it.reason?'<div class="dr-row"><span>买家诉求</span><b>'+esc(it.reason)+'</b></div>':'')+
  (it.source_title&&it.source_title!==it.title?'<div class="dr-row"><span>平台状态</span><b>'+esc(it.source_title)+'</b></div>':'')+
  (it.display_status?'<div class="dr-row"><span>工单要求</span><b>'+esc(it.display_status)+'</b></div>':'')+
  (it.order_id?'<div class="dr-row"><span>关联订单</span><b class="mono" style="font-size:11px">'+esc(it.order_id)+'</b></div>':'')+
  (it.next_action?'<div class="dr-row"><span>下一步</span><b>'+esc(it.next_action)+'</b></div>':'')+'</div>'+

  /* AI 备好的话术（可直接复制发给买家） */
  '<div class="dr-sec"><h4>'+I.chat+' 给买家的话术</h4>'+
  (hasDraft
    ?'<div class="reply-box"><button class="reply-copy" data-act="wb-copy" data-arg="'+esc(key)+'">'+I.copy+' 复制</button>'+
     '<div class="draft-box" id="dr-draft">'+esc(it.draft_text)+'</div></div>'
    :'<p class="dr-hint">还没有话术。点下方「AI 生成话术」，AI 会写好给买家的回复，你复制粘贴即可。</p>')+'</div>'+

  '<div class="dr-sec" id="dr-preview"></div>'+

  '<div class="dr-actions">'+wbDrawerActions(it,key,perm,pk)+'</div>'+

  '<p class="dr-hint">'+I.shield+' 安全边界：AI 只备话术和内部流程，涉及钱的平台操作（同意退款 / 官方提交）永远由你在拼多多后台完成。</p>'+
  '</div></aside>';
}
function openTicket(key){
  var it=findWb(key);if(!it)return;
  S.ui.openTicket=key;
  $('#drawer-root').innerHTML=drawerHTML(it);
  $('#drawer-root').classList.add('open');
}
function closeDrawer(){S.ui.openTicket=null;$('#drawer-root').classList.remove('open');setTimeout(function(){$('#drawer-root').innerHTML='';},200);}
Acts['open-ticket']=function(el){openTicket(el.getAttribute('data-arg'));};
Acts['close-drawer']=function(){closeDrawer();};
function wbBody(it,extra){var b={shop_id:it.shop_id,resource_type:it.resource_type,external_id:it.external_id};return Object.assign(b,extra||{});}
function wbRefresh(key){
  api('/commerce/workbench'+scopeQ('limit=300')).then(function(d){
    S.data.workbench=d.items;renderWB();
    if(key&&S.ui.openTicket===key){var it=findWb(key);if(it)$('#drawer-root').innerHTML=drawerHTML(it);}
  });
}
Acts['wb-suggest']=function(el){
  var it=findWb(el.getAttribute('data-arg'));if(!it)return;
  toast('AI 正在生成话术…','spark');
  apiPost('/commerce/workbench/suggest',wbBody(it,{accept_draft:true})).then(function(){toast('话术已备好','spark');wbRefresh(wbKey(it));})
  .catch(function(e){toastErr(e,'生成失败');});
};
Acts['wb-copy']=function(el){
  var it=findWb(el.getAttribute('data-arg'));if(!it||!it.draft_text)return;
  var done=function(){toast('话术已复制，可直接粘贴给买家','copy');};
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(it.draft_text).then(done,function(){fallbackCopy(it.draft_text);done();});}
  else{fallbackCopy(it.draft_text);done();}
};
function fallbackCopy(text){
  var ta=document.createElement('textarea');ta.value=text;ta.style.position='fixed';ta.style.opacity='0';
  document.body.appendChild(ta);ta.select();try{document.execCommand('copy');}catch(e){}document.body.removeChild(ta);
}
Acts['wb-preview']=function(el){
  var it=findWb(el.getAttribute('data-arg'));if(!it)return;
  apiPost('/commerce/workbench/preview',wbBody(it,{action_type:'official_review'})).then(function(r){
    S.data.previewKeys=S.data.previewKeys||{};S.data.previewKeys[wbKey(it)]=r.preview_key;
    var box=$('#dr-preview');
    if(box)box.innerHTML='<h4>官方入口预览</h4>'+
    '<div class="callout"><div class="co-t">'+I.link+' 官方后台链接</div><a href="'+esc(r.official_url)+'" target="_blank" rel="noopener" style="color:var(--violet-hi);word-break:break-all">'+esc(r.official_url)+'</a>'+
    (r.blocking_reasons&&r.blocking_reasons.length?'<div style="margin-top:8px;color:var(--amber)">'+r.blocking_reasons.map(esc).join('<br>')+'</div>':'')+'</div>';
    $('#drawer-root').innerHTML=drawerHTML(it);
    toast('后台入口已备好，处理完点「我已在后台提交」','eye');
  }).catch(function(e){toastErr(e,'预览失败');});
};
Acts['wb-confirm']=function(el){
  var it=findWb(el.getAttribute('data-arg'));if(!it)return;
  var pk=(S.data.previewKeys||{})[wbKey(it)];
  confirmDlg('确认已在后台提交','你已经在拼多多官方后台把这单提交处理了？确认后进入「等官方回执」。','确认',function(){
    return apiPost('/commerce/workbench/confirm',wbBody(it,{preview_key:pk,mark_action_done:true})).then(function(){
      toast('已标记：等官方回执','check');wbRefresh(wbKey(it));
    });
  });
};
Acts['wb-result']=function(el){
  var it=findWb(el.getAttribute('data-arg'));if(!it)return;
  var rs=el.getAttribute('data-rs');
  var label={official_submitted:'官方已受理',closed:'归档关闭',ignored:'忽略'}[rs]||rs;
  confirmDlg('确认操作','把工作项「'+(it.title||it.external_id)+'」标记为：'+label+'。','确认',function(){
    return apiPost('/commerce/workbench/result',wbBody(it,{workflow_status:rs})).then(function(){
      toast('已处理：'+label,'check');closeDrawer();wbRefresh(null);
    });
  },rs==='ignored');
};
/* 拖拽流转（仅看板视图） */
var dragId=null;
document.addEventListener('dragstart',function(e){
  var c=e.target.closest?e.target.closest('.kb-card'):null;
  if(!c||c.getAttribute('draggable')!=='true')return;
  dragId=c.getAttribute('data-id');c.classList.add('dragging');
  try{e.dataTransfer.setData('text/plain',dragId);}catch(_){}
});
document.addEventListener('dragend',function(e){
  var c=e.target.closest?e.target.closest('.kb-card'):null;
  if(c)c.classList.remove('dragging');dragId=null;
  document.querySelectorAll('.kb-col.over').forEach(function(x){x.classList.remove('over');});
});
document.addEventListener('dragover',function(e){
  if(!dragId)return;
  var cards=e.target.closest?e.target.closest('.kb-cards'):null;if(!cards)return;
  e.preventDefault();
  document.querySelectorAll('.kb-col.over').forEach(function(x){x.classList.remove('over');});
  cards.closest('.kb-col').classList.add('over');
});
document.addEventListener('drop',function(e){
  if(!dragId)return;
  var cards=e.target.closest?e.target.closest('.kb-cards'):null;if(!cards)return;
  e.preventDefault();
  var toCol=cards.closest('.kb-col').getAttribute('data-col');
  var it=findWb(dragId);
  var toSt={todo:'new',draft:'draft_ready',official:'awaiting_official',done:'closed'}[toCol];
  if(it&&wbCol(it.workflow_status)!==toCol){
    apiPut('/commerce/workbench',wbBody(it,{workflow_status:toSt})).then(function(){
      toast(it.external_id+' 已流转至「'+WBCOLS[toCol]+'」','box');wbRefresh(null);
    }).catch(function(e2){toastErr(e2,'流转失败');});
  }
  document.querySelectorAll('.kb-col.over').forEach(function(x){x.classList.remove('over');});
  dragId=null;
});
ROUTES.aftersale={name:'售后工作台',perm:'aftersales.read',cls:'view--kanban',render:vAftersale,mount:mountAftersale};
