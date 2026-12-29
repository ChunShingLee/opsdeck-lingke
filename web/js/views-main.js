/* ============================================================
   OpsDeck · views-main.js — 作战室 / 智能会话 / 订单中心
   数据源：/api/dashboard · /api/conversations · /api/orders
   ============================================================ */
'use strict';

/* ================= 作战室 ================= */
var SEV={critical:['P0','var(--red)'],error:['P1','var(--amber)'],warning:['P2','var(--faint)'],info:['P3','var(--faint)']};
function sevChip(sev){var s=SEV[sev]||SEV.info;return '<span class="chip" style="color:'+s[1]+';border-color:'+s[1]+'">'+s[0]+'</span>';}

function sparkSVG(vals,color){
  if(!vals||vals.length<2)return '';
  var w=74,h=26,max=Math.max.apply(null,vals),min=Math.min.apply(null,vals);
  var pts=vals.map(function(v,i){return [(i/(vals.length-1))*w, h-3-((v-min)/((max-min)||1))*(h-7)];});
  var line=pts.map(function(p){return p[0].toFixed(1)+','+p[1].toFixed(1);}).join(' ');
  return '<svg class="spark" viewBox="0 0 74 26" style="--sc:'+(color||'var(--violet)')+'"><polygon class="area" points="0,26 '+line+' 74,26"/><polyline points="'+line+'"/></svg>';
}

function warHero(d){
  var sm=d.summary,rt=(S.data.runtime||[]),run=rt.filter(function(r){return r.state==='running';}).length;
  var shops=(S.data.shops&&S.data.shops.items)||[];
  var bad=sm.open_alerts>0, tone=bad?'var(--red)':'var(--green)';
  return '<div class="hero"><div>'+
  '<div class="hero-status" style="color:'+tone+'"><span class="pulse-dot '+(bad?'red':'green')+'"></span>'+(bad?'ATTENTION REQUIRED · 存在未处理告警':'SYSTEMS OPERATIONAL · 本地服务正常')+'</div>'+
  '<div class="hero-line">今日托管 <b>'+shops.length+'</b> 家店铺 · <b>'+run+'</b> 个账号运行中'+
  (sm.open_alerts?' · 当前有 <span class="hl-red">'+sm.open_alerts+' 条告警</span>待处理':'')+
  ((d.actions&&d.actions.length)?' · <span class="hl-amber">'+d.actions.length+' 项行动</span>待跟进':'')+'</div>'+
  '<div class="hero-actions">'+
  (can('alert.read')?'<button class="btn btn-danger-ghost btn-sm" data-act="goto" data-arg="alerts">'+I.alert+' 处理告警</button>':'')+
  (can('aftersales.read')?'<button class="btn btn-primary btn-sm" data-act="goto" data-arg="aftersale">'+I.box+' 售后工作台</button>':'')+
  '</div></div>'+
  '<div class="hero-right"><div class="hero-clock mono" id="hero-clock">'+$('#tb-clock').textContent+'</div>'+
  '<div class="hero-meta">近 '+sm.days+' 天口径 · '+relTime((d.data_sync&&d.data_sync.dsr&&d.data_sync.dsr.last_captured_at)||new Date().toISOString())+'同步 DSR<br>协同模型：自动 '+((d.collaboration_model||{}).auto||0)+' · 半自动 '+((d.collaboration_model||{}).semi_auto||0)+' · 人机 '+((d.collaboration_model||{}).human_ai||0)+'</div></div></div>';
}
function warKpis(d){
  var sm=d.summary;
  var margin=(sm.three_min_rate!=null)?(sm.three_min_rate-90):null;
  var k=function(label,num,unit,delta,good,note,tag){
    return '<div class="kpi reveal"><div class="kpi-label"><span>'+label+'</span>'+(tag?'<span class="chip chip-violet">'+tag+'</span>':'')+'</div>'+
    '<div class="kpi-num">'+num+'<span class="kpi-unit">'+unit+'</span></div>'+
    (delta?'<span class="kpi-delta '+(good?'good':'')+'">'+delta+'</span>':'')+
    (note?'<div class="kpi-note">'+note+'</div>':'')+'</div>';
  };
  var dual='<div class="kpi reveal"><div class="kpi-label"><span>回复率 · 双口径</span><span class="chip chip-violet">本地 vs 官方</span></div>'+
  '<div class="kpi-dual"><div><div class="kpi-num">'+(sm.reply_rate!=null?sm.reply_rate:'—')+'<span class="kpi-unit">%</span></div><div class="kpi-cal">本地口径</div></div>'+
  '<div class="kpi-sep"></div>'+
  '<div><div class="kpi-num">'+(sm.three_min_rate!=null?sm.three_min_rate:'—')+'<span class="kpi-unit">%</span></div><div class="kpi-cal">3分钟 · 官方</div></div></div>'+
  '<div class="kpi-note">官方考核线 90% · 安全余量 '+(margin!=null?(margin>=0?'+':'')+margin.toFixed(1)+'%':'待同步')+'</div></div>';
  return '<div class="kpi-row">'+
  k('消息量 · 近 '+sm.days+' 天',(sm.inbound||0).toLocaleString(),'条','已回 '+ (sm.replied||0).toLocaleString(),true,'回复失败 '+sm.failed+' 条 · 失败率 '+(sm.failure_rate!=null?sm.failure_rate+'%':'—'))+
  dual+
  k('平均响应',sm.avg_response_ms!=null?fmtDur(sm.avg_response_ms):'—','',null,false,'首条响应 · 本地统计','过程指标')+
  k('转人工',sm.transfer_rate!=null?sm.transfer_rate:'—','%','共 '+(sm.transferred||0)+' 次',true,'open_alerts '+sm.open_alerts+' · 行动项 '+((d.actions||[]).length),'含阻断')+
  '</div>';
}
function warQueue(d){
  var items=[];
  (d.alerts||[]).forEach(function(a){
    var s=SEV[a.severity]||SEV.info;
    items.push({sev:a.severity==='critical'?0:a.severity==='error'?1:2,html:
      '<div class="wq-item sev-'+(a.severity==='critical'?'p0':a.severity==='error'?'p1':'ai')+'" data-act="goto" data-arg="alerts"><span class="wq-rail"></span>'+
      '<span class="wq-icon">'+(I.alert)+'</span><div class="wq-body"><div class="wq-title">'+esc(a.title)+'</div>'+
      '<div class="wq-meta">'+esc(a.detail||'')+' · '+relTime(a.created_at)+'</div></div>'+sevChip(a.severity)+'</div>'});
  });
  (d.actions||[]).slice(0,5).forEach(function(a){
    items.push({sev:a.priority==='urgent'?0:a.priority==='high'?1:2,html:
      '<div class="wq-item sev-'+(a.priority==='urgent'?'p0':a.priority==='high'?'p1':'ok')+'" data-act="goto" data-arg="aftersale"><span class="wq-rail"></span>'+
      '<span class="wq-icon">'+I.zap+'</span><div class="wq-body"><div class="wq-title">'+esc(a.title)+'</div>'+
      '<div class="wq-meta">'+esc(a.collaboration_tier_label||'')+' · 优先级 '+esc(a.priority)+' · '+relTime(a.created_at)+'</div></div>'+
      '<span class="chip">'+esc(a.status==='open'?'待处理':'进行中')+'</span></div>'});
  });
  if(d.diagnosis&&d.diagnosis.summary){
    items.push({sev:3,html:'<div class="wq-item sev-ai" data-act="goto" data-arg="analytics"><span class="wq-rail"></span><span class="wq-icon">'+I.brain+'</span>'+
    '<div class="wq-body"><div class="wq-title">店铺诊断摘要</div><div class="wq-meta">'+esc(String(d.diagnosis.summary).slice(0,60))+'…</div></div><span class="chip chip-violet">AI</span></div>'});
  }
  items.sort(function(a,b){return a.sev-b.sev;});
  return '<div class="panel reveal"><div class="panel-head"><h3>注意力工作队列</h3><span class="chip'+(items.length?' chip-red':' chip-green')+'">'+(items.length?items.length+' 项需处理':'一切正常')+'</span></div>'+
  (items.length?items.map(function(x){return x.html;}).join(''):emptyHTML('当前没有需要关注的事项'))+'</div>';
}
function warStores(d){
  var accts=(S.data.shops&&S.data.shops.items)||[], rt=S.data.runtime||[];
  var byShop={}; (d.shops||[]).forEach(function(s){byShop[s.shop_id]=s;});
  function rtOf(a){for(var i=0;i<rt.length;i++){if(rt[i].shop_id===a.shop_id&&rt[i].user_id===a.user_id)return rt[i];}return null;}
  var rows=accts.map(function(a){
    var m=byShop[a.shop_id]||{},r=rtOf(a);
    var running=r&&r.state==='running';
    var dot=running?'running':(a.credentials_available?'half':'stopped');
    var stTxt=running?'运行中':r&&r.state==='error'?'运行异常':a.status===1?'在线 · 未托管':a.status===3?'离线':'未验证';
    return '<div class="store-card"><div class="store-logo" style="--c:'+(running?'#22c55e':'#f59e0b')+'">'+esc((a.shop_name||a.username||'?').slice(0,1))+'</div>'+
    '<div class="store-info"><div class="store-name">'+esc(a.shop_name||a.username)+' <span class="dot '+dot+'"></span><span style="font-size:10.5px;color:var(--muted);font-weight:600">'+stTxt+'</span></div>'+
    '<div class="store-meta">消息 <b>'+(m.messages!=null?m.messages.toLocaleString():'—')+'</b> · 回复率 <b>'+(m.reply_rate!=null?m.reply_rate+'%':'—')+'</b> · 3分钟 <b>'+(m.three_min_rate!=null?m.three_min_rate+'%':'—')+'</b>'+
    (r&&r.error?' · <b style="color:var(--red)">'+esc(String(r.error).slice(0,24))+'</b>':'')+'</div></div>'+
    sparkSVG((d.trend||[]).map(function(t){return t.inbound;}))+
    (can('runtime.control')?'<label class="switch" title="'+(running?'暂停托管':'启动托管')+'"><input type="checkbox" data-rt="'+esc(a.shop_id)+':'+esc(a.user_id)+'"'+(running?' checked':'')+'><span></span></label>':'')+
    '</div>';
  }).join('');
  return '<div class="panel reveal"><div class="panel-head"><h3>店铺矩阵</h3><span class="chip">'+accts.length+' 家</span></div>'+(rows||emptyHTML('尚未接入店铺 · 前往「店铺与账号」'))+'</div>';
}
function vWarroom(){
  var d=S.data.dash;
  if(!d)return errHTML(S.data.dashErr,'refresh-warroom');
  return warHero(d)+'<div style="margin-top:18px">'+warKpis(d)+'</div><div class="war-grid">'+warQueue(d)+warStores(d)+'</div>';
}
function mountWarroom(){
  setPoll('dash','/dashboard'+scopeQ('days=7'),30,function(d,e){
    if(d){S.data.dash=d;S.data.dashErr=null;}else S.data.dashErr=e;
    if(S.route==='warroom'){$('#view').innerHTML=vWarroom();}
  });
}
ROUTES.warroom={name:'作战室',perm:'dashboard.read',cls:'',render:vWarroom,mount:mountWarroom};
Acts['refresh-warroom']=function(){mountWarroom();};
Acts['rt-toggle']=function(el){
  var p=el.getAttribute('data-rt').split(':'),body={shop_id:p[0],user_id:p[1]};
  var start=el.checked;
  apiPost(start?'/runtime/start':'/runtime/stop',body).then(function(){
    toast((p[0]?'店铺 ':'')+(start?'托管已启动':'托管已暂停'),start?'check':'clock');
    api('/runtime').then(function(d){S.data.runtime=d.items;renderSvc();renderNav();if(S.route==='warroom')mountWarroom();if(S.route==='stores')mountStores();});
  }).catch(function(e){el.checked=!start;toastErr(e,start?'启动失败':'暂停失败');});
};

/* ================= 智能会话 ================= */
var HANDLER={ai:['AI 自动','chip-violet'],keyword:['关键词','chip-green'],manual:['人工','chip'],fallback:['兜底','chip-amber'],system:['系统','chip']};
var CSTAT={received:['待处理','chip-amber'],processing:['处理中','chip-violet'],replied:['已回复','chip-green'],transferred:['已转人工','chip'],failed:['发送失败','chip-red'],ignored:['已忽略','chip']};
function threadKey(t){return (t.shop_id||'')+'|'+(t.buyer_uid||'');}
function activeThread(){
  var ts=S.data.convThreads||[];
  for(var i=0;i<ts.length;i++)if(threadKey(ts[i])===S.ui.activeConv)return ts[i];
  return null;
}
function chatModebar(){
  return '<div class="chat-modebar"><div class="seg">'+
  '<button class="seg-btn'+(S.ui.chatMode==='im'?' active':'')+'" data-act="chat-mode" data-arg="im">'+I.chat+' 智能会话</button>'+
  '<button class="seg-btn'+(S.ui.chatMode==='list'?' active':'')+'" data-act="chat-mode" data-arg="list">'+I.list+' 消息列表</button></div>'+
  '<span class="modebar-hint">按买家聚合历史咨询 · 每 15 秒轮询增量</span></div>';
}
function convItem(t){
  var st=CSTAT[t.last_status]||CSTAT.received;
  var h=HANDLER[t.last_handler]||HANDLER.system;
  var att=t.attention_count||0;
  return '<div class="conv'+(S.ui.activeConv===threadKey(t)?' active':'')+'" data-act="select-conv" data-arg="'+esc(threadKey(t))+'">'+
  '<div class="conv-av">'+esc(String(t.buyer||'?').slice(0,1))+'</div><div class="conv-body">'+
  '<div class="conv-top"><b>'+esc(t.buyer)+'</b><span class="conv-time">'+fmtISO(t.last_received_at)+'</span></div>'+
  '<div class="conv-last">'+esc(t.last_content||t.last_reply||'')+'</div>'+
  '<div class="conv-tags"><span class="chip '+st[1]+'">'+st[0]+'</span><span class="chip '+h[1]+'">'+h[0]+'</span>'+
  '<span class="chip">'+(t.message_count||0)+' 条往来</span></div></div>'+
  (att?'<span class="unread">'+att+'</span>':'')+'</div>';
}
function bubble(r){
  var h=HANDLER[r.handler]||HANDLER.system;
  var out='<div class="msg buyer"><div class="msg-av">'+esc((r.buyer||'?').slice(0,1))+'</div><div>'+
  '<div class="msg-meta">'+esc(r.buyer||'买家')+' · '+fmtISO(r.received_at,true)+'</div>'+
  '<div class="msg-bubble">'+esc(r.content||'')+'</div></div></div>';
  if(r.reply){
    out+='<div class="msg '+(r.handler==='manual'?'human':'ai')+' right"><div class="msg-av '+(r.handler==='manual'?'human':'ai')+'">'+(r.handler==='manual'?'人':'AI')+'</div><div>'+
    '<div class="msg-meta"><span class="chip '+h[1]+'">'+h[0]+'</span> 客服 · '+fmtISO(r.received_at,true)+(r.response_time_ms?' · 响应 '+fmtDur(r.response_time_ms):'')+'</div>'+
    '<div class="msg-bubble">'+esc(r.reply)+(r.status==='failed'?'<div style="color:var(--red);font-size:11px;margin-top:6px">⚠ 发送失败：'+esc(r.error_message||'未知原因')+'</div>':'')+'</div></div></div>';
  }
  return out;
}
function dayDivider(d){return '<div class="day-sep"><span>'+esc(d)+'</span></div>';}
function renderThread(){
  var box=$('#thread-scroll');if(!box)return;
  var t=activeThread();
  if(!t){box.innerHTML=emptyHTML('从左侧选择一个会话');return;}
  var msgs=S.data.threadMsgs;
  if(msgs===null||msgs===undefined){box.innerHTML=skeleton();}
  else if(!msgs.length){box.innerHTML=emptyHTML('该会话暂无本地消息记录');}
  else{
    var day='';
    box.innerHTML=msgs.map(function(r){
      var d=String(r.received_at||'').slice(0,10),pre='';
      if(d&&d!==day){day=d;pre=dayDivider(d);}
      return pre+bubble(r);
    }).join('');
    box.scrollTop=box.scrollHeight;
  }
  var head=$('#thread-head');
  if(head)head.innerHTML='<div><b>'+esc(t.buyer)+'</b> <span class="sub mono">'+esc(t.shop_id)+' · 账号 '+esc(t.account_username||'—')+' · '+(t.message_count||0)+' 条往来 · 自 '+fmtISO(t.first_received_at)+'</span></div>'+
  '<div style="margin-left:auto;display:flex;gap:8px">'+
  (can('conversation.reply')?'<button class="btn btn-sm" data-act="transfer-conv">'+I.send+' 转人工</button>':'')+'</div>';
}
function chatIMView(){
  var gs=S.data.convThreads||[];
  var FTABS=[['all','全部'],['received','待处理'],['replied','已回复'],['transferred','已转人工'],['failed','失败']];
  var f=S.ui.convFilter,q=S.ui.convQ.toLowerCase();
  var list=gs.filter(function(g){
    if(f!=='all'&&g.last_status!==f)return false;
    if(q&&((g.buyer+' '+(g.last_content||'')).toLowerCase().indexOf(q)<0))return false;
    return true;
  });
  return '<div class="chat-wrap"><div class="conv-list"><div class="ftabs">'+
  FTABS.map(function(t){var n=t[0]==='all'?gs.length:gs.filter(function(g){return g.last_status===t[0];}).length;
    return '<span class="ftab'+(f===t[0]?' active':'')+'" data-act="conv-filter" data-arg="'+t[0]+'">'+t[1]+'<i>'+n+'</i></span>';}).join('')+
  '</div><div class="conv-search"><input id="conv-q" placeholder="搜索买家 / 内容…" value="'+esc(S.ui.convQ)+'"></div>'+
  '<div class="convs">'+(list.map(convItem).join('')||emptyHTML('无匹配会话'))+'</div></div>'+
  '<div class="chat-main"><div class="chat-head" id="thread-head"></div>'+
  '<div class="chat-scroll" id="thread-scroll"></div>'+
  (can('conversation.reply')?'<div class="chat-input"><div class="quick-row" id="faq-quick"></div><div class="input-row"><textarea id="chat-ta" rows="1" placeholder="以客服身份回复（Enter 发送 · Ctrl+Enter 换行）…"></textarea>'+
  '<button class="send-btn" data-act="send-reply" title="发送">'+I.send+'</button></div><div class="input-hint">Enter 发送 · Ctrl+Enter 换行</div></div>':
  '<div class="chat-input" style="display:flex;justify-content:center;color:var(--faint);font-size:12px">当前账号无 conversation.reply 权限，仅可查看</div>')+
  '</div><div class="chat-ctx" id="ctx-col"></div></div>';
}
function ctxHint(msg){return '<div style="font-size:11px;color:var(--faint)">'+esc(msg)+'</div>';}
/* 1·客户信息 */
function ctxCustomer(c,t){
  if(!c||!c.buyer_uid)return '<div class="ctx-card"><div class="ctx-h">'+I.user+' 客户信息</div>'+ctxHint('暂无该买家的本地记录')+'</div>';
  return '<div class="ctx-card"><div class="ctx-h">'+I.user+' 客户信息</div>'+
  '<div class="ctx-row"><span>买家</span><b>'+esc(c.buyer||'—')+'</b></div>'+
  '<div class="ctx-row"><span>买家 UID</span><b class="mono" style="font-size:10.5px;word-break:break-all">'+esc(c.buyer_uid||'—')+'</b></div>'+
  '<div class="ctx-row"><span>店铺</span><b class="mono" style="font-size:10.5px">'+esc((t&&t.shop_id)||'—')+'</b></div>'+
  '<div class="ctx-row"><span>首次咨询</span><b class="mono">'+fmtISO(c.first_contact_at)+'</b></div>'+
  '<div class="ctx-row"><span>最近咨询</span><b class="mono">'+relTime(c.last_contact_at)+'</b></div>'+
  '<div class="ctx-row"><span>累计消息</span><b class="mono">'+(c.total_messages||0)+' 条 · 今日 '+(c.today_messages||0)+'</b></div>'+
  '<div class="ctx-row"><span>处理分布</span><b class="mono">AI '+(c.ai_replied||0)+' · 人工 '+(c.manual_replied||0)+' · 转 '+(c.transferred||0)+'</b></div>'+
  (c.pending?'<div class="ctx-row"><span>待处理</span><b class="warn">'+c.pending+' 条待人工</b></div>':'')+'</div>';
}
/* 2·最近订单 */
function ctxOrders(o){
  if(!o)return '<div class="ctx-card"><div class="ctx-h">'+I.pkg+' 最近订单</div>'+ctxHint('无权查看订单')+'</div>';
  var items=o.items||[];
  if(!items.length)return '<div class="ctx-card"><div class="ctx-h">'+I.pkg+' 最近订单</div>'+ctxHint('暂无订单数据 · 可先到订单中心同步')+'</div>';
  return '<div class="ctx-card"><div class="ctx-h">'+I.pkg+' 最近订单 <i style="font-style:normal;opacity:.7">('+items.length+')</i></div>'+
  (o.matched?'':'<div style="font-size:10.5px;color:var(--amber);margin-bottom:8px">未匹配到该买家订单，以下为店铺最近订单</div>')+
  items.map(function(x){
    return '<div style="padding:8px 0;border-bottom:1px dashed var(--border)">'+
    '<div class="ord-name"><span>'+esc(x.goods_name||'—')+'</span><b class="mono">'+fmtMoney(x.goods_amount)+'</b></div>'+
    '<div class="ord-no mono">#'+esc(x.external_id||'—')+' · '+esc(x.status_display||x.status||'')+'</div>'+
    '<div style="font-size:11px;color:var(--muted)">'+esc(x.goods_spec||'')+(x.ordered_at?' · '+fmtISO(x.ordered_at):'')+'</div></div>';
  }).join('')+'</div>';
}
/* 3·推荐回答（FAQ）— 机器人无法回复时的人工建议话术 */
function ctxFaq(f){
  if(!f)return '<div class="ctx-card"><div class="ctx-h">'+I.spark+' 推荐回答（FAQ）</div>'+ctxHint('无权查看知识库')+'</div>';
  var items=f.items||[];
  if(!items.length)return '<div class="ctx-card"><div class="ctx-h">'+I.spark+' 推荐回答（FAQ）</div>'+ctxHint('知识库暂无匹配条目 · 可到知识库补充常见问题')+'</div>';
  return '<div class="ctx-card"><div class="ctx-h">'+I.spark+' 推荐回答（FAQ）</div>'+
  items.map(function(x,i){
    return '<div class="faq-item"'+(can('conversation.reply')?' data-act="use-faq" data-arg="'+i+'"':'')+'>'+
    '<div class="faq-t">'+(i+1)+'. '+esc(x.title||'')+'</div>'+
    '<div class="faq-c">'+esc(String(x.content||'').slice(0,120))+'</div></div>';
  }).join('')+
  (can('conversation.reply')?'<div style="font-size:10.5px;color:var(--faint);margin-top:8px">点击任一条即可填入输入框</div>':'')+'</div>';
}
/* 4·会话小结 */
function ctxSummary(s){
  var text=(s&&s.text)||'';
  return '<div class="ctx-card"><div class="ctx-h">'+I.book+' 会话小结</div>'+
  (text?'<div class="sum-text">'+text.split('\n').map(function(l){return esc(l);}).join('<br>')+'</div>':ctxHint('暂无小结'))+
  '<div style="font-size:10px;color:var(--faint);margin-top:8px">规则生成 · 不依赖模型配置</div></div>';
}
/* 5·SLA 服务状态 */
function ctxSla(sla){
  var l=(sla&&sla.local)||{},o=sla&&sla.official;
  var pct=function(v){return v==null?'—':v+'%';};
  var h='<div class="ctx-card"><div class="ctx-h">'+I.clock+' SLA 服务状态</div>'+
  '<div class="sla-sub">本地（今日）</div>'+
  '<div class="ctx-row"><span>消息量</span><b class="mono">'+(l.inbound||0)+'</b></div>'+
  '<div class="ctx-row"><span>自动回复率</span><b class="mono">'+pct(l.reply_rate)+'</b></div>'+
  '<div class="ctx-row"><span>3分钟回复率</span><b class="mono">'+pct(l.three_min_rate)+'</b></div>'+
  '<div class="ctx-row"><span>平均响应</span><b class="mono">'+(l.avg_response_ms!=null?fmtDur(l.avg_response_ms):'—')+'</b></div>'+
  '<div class="ctx-row"><span>转人工 / 失败</span><b class="mono">'+(l.transferred||0)+' / '+(l.failed||0)+'</b></div>';
  if(o){
    var r3=o.manu_reply_rate_3min,thr=o.reply_rate_3min_threshold;
    var below=(r3!=null&&thr!=null&&r3<thr);
    h+='<div class="sla-sub" style="margin-top:10px">官方口径</div>'+
    '<div class="ctx-row"><span>3分钟人工回复率</span><b class="mono" style="color:'+(below?'var(--red)':'var(--green)')+'">'+pct(r3)+(thr!=null?' / 线 '+thr+'%':'')+'</b></div>'+
    '<div class="ctx-row"><span>30秒回复率</span><b class="mono">'+pct(o.manu_reply_rate_30s)+'</b></div>'+
    '<div class="ctx-row"><span>平均人工响应</span><b class="mono">'+(o.artificial_response_time!=null?fmtDur(o.artificial_response_time*1000):'—')+'</b></div>'+
    (o.cstmr_serv_score!=null?'<div class="ctx-row"><span>服务体验分</span><b class="mono">'+Math.round(o.cstmr_serv_score*100)/100+'</b></div>':'')+
    (below?'<div style="font-size:10.5px;color:var(--red);margin-top:6px">⚠ 低于平台考核线，影响店铺权重</div>':'')+
    '<div style="font-size:10px;color:var(--faint);margin-top:6px">快照 '+fmtISO(o.captured_at)+'</div>';
  }else{
    h+='<div class="sla-sub" style="margin-top:10px">官方口径</div>'+ctxHint('待接入 · 到「服务数据」同步后展示');
  }
  return h+'</div>';
}
function renderFaqQuick(){
  var box=$('#faq-quick');if(!box)return;
  var items=((S.data.convCtx||{}).faq||{}).items||[];
  box.innerHTML=items.slice(0,3).map(function(x,i){
    return '<button class="quick-chip" data-act="use-faq" data-arg="'+i+'" title="'+esc(String(x.content||'').slice(0,200))+'">'+esc(String(x.title||'推荐').slice(0,16))+'</button>';
  }).join('');
}
function renderCtx(){
  var col=$('#ctx-col');if(!col)return;
  var t=activeThread();
  if(!t){col.innerHTML='';return;}
  var c=S.data.convCtx;
  if(c===null||c===undefined){col.innerHTML='<div class="ctx-card">'+ctxHint('加载中…')+'</div>';return;}
  if(c.__err){col.innerHTML='<div class="ctx-card">'+ctxHint('上下文加载失败：'+c.__err)+'</div>';return;}
  col.innerHTML=ctxCustomer(c.customer,t)+ctxOrders(c.recent_orders)+ctxFaq(c.faq)+ctxSummary(c.summary)+ctxSla(c.sla);
  renderFaqQuick();
}
/* 选中会话后按需拉取完整历史与右栏上下文 */
function loadConvDetail(){
  var t=activeThread();
  if(!t){S.data.threadMsgs=[];S.data.convCtx=null;renderThread();renderCtx();return;}
  var key=S.ui.activeConv;
  var qs='?shop_id='+encodeURIComponent(t.shop_id)+'&buyer_uid='+encodeURIComponent(t.buyer_uid);
  S.data.threadMsgs=null;S.data.convCtx=null;
  renderThread();renderCtx();
  api('/conversations/thread'+qs+'&limit=500').then(function(d){
    if(S.ui.activeConv!==key)return;
    S.data.threadMsgs=d.items||[];renderThread();
  }).catch(function(){if(S.ui.activeConv===key){S.data.threadMsgs=[];renderThread();}});
  api('/conversations/context'+qs).then(function(d){
    if(S.ui.activeConv!==key)return;
    S.data.convCtx=d;renderCtx();
  }).catch(function(e){if(S.ui.activeConv===key){S.data.convCtx={__err:(e&&e.detail)||'未知错误'};renderCtx();}});
}
function convRow(r){
  var st=CSTAT[r.status]||CSTAT.received,h=HANDLER[r.handler]||HANDLER.system;
  return '<tr data-act="open-rec" data-arg="'+esc((r.shop_id||'')+'|'+(r.buyer||r.buyer_uid||''))+'">'+
  '<td class="mono" style="font-size:11px">'+fmtISO(r.received_at,true)+'</td>'+
  '<td><div class="cell-buyer"><div class="conv-av" style="width:28px;height:28px;font-size:11px">'+esc((r.buyer||'?').slice(0,1))+'</div>'+
  '<div><div class="row-name">'+esc(r.buyer||r.buyer_uid||'—')+'</div><div class="row-sub mono">'+esc(r.shop_id||'')+'</div></div></div></td>'+
  '<td class="cell-last"><span style="font-weight:600">'+esc(r.content||'—')+'</span>'+(r.reply?'<p>↳ '+esc(r.reply)+'</p>':'')+'</td>'+
  '<td><span class="chip '+st[1]+'">'+st[0]+'</span></td>'+
  '<td><span class="chip '+h[1]+'">'+h[0]+'</span></td>'+
  '<td class="mono" style="font-size:11px">'+(r.response_time_ms?fmtDur(r.response_time_ms):'—')+'</td>'+
  '<td style="text-align:right"><span class="chip row-act">打开</span></td></tr>';
}
function chatListView(){
  var items=S.data.convs||[];
  var f=S.ui.convFilter,q=S.ui.convQ.toLowerCase();
  var list=items.filter(function(r){
    if(f!=='all'&&r.status!==f)return false;
    if(q&&(((r.buyer||'')+' '+(r.content||'')+' '+(r.reply||'')).toLowerCase().indexOf(q)<0))return false;
    return true;
  });
  var FTABS=[['all','全部'],['received','待处理'],['replied','已回复'],['transferred','已转人工'],['failed','失败'],['ignored','已忽略']];
  var cnt=function(s){return s==='all'?items.length:items.filter(function(r){return r.status===s;}).length;};
  var pend=cnt('received'),fail=cnt('failed'),repl=cnt('replied');
  return '<div class="chat-listview"><div class="list-stats">'+
  '<div class="ls-card reveal"><b>'+items.length+'</b><span>消息记录 · 上限 200</span></div>'+
  '<div class="ls-card a reveal"><b>'+pend+'</b><span>待处理</span></div>'+
  '<div class="ls-card g reveal"><b>'+repl+'</b><span>已回复</span></div>'+
  '<div class="ls-card r reveal"><b>'+fail+'</b><span>发送失败</span></div></div>'+
  '<div class="tbl-wrap reveal"><div style="display:flex;align-items:center;gap:8px;padding:12px 16px;border-bottom:1px solid var(--border);flex-wrap:wrap">'+
  '<div class="ftabs" style="padding:0">'+FTABS.map(function(t){return '<span class="ftab'+(S.ui.convFilter===t[0]?' active':'')+'" data-act="conv-filter" data-arg="'+t[0]+'">'+t[1]+'<i>'+cnt(t[0])+'</i></span>';}).join('')+'</div>'+
  '<input id="conv-q" class="f-input" style="margin-left:auto;max-width:220px;padding:6px 11px" placeholder="搜索买家 / 内容…" value="'+esc(S.ui.convQ)+'"></div>'+
  '<table class="tbl"><thead><tr><th>时间</th><th>买家 / 店铺</th><th>内容 · 回复</th><th>状态</th><th>处理方式</th><th>响应</th><th style="text-align:right"></th></tr></thead>'+
  '<tbody>'+(list.map(convRow).join('')||'<tr><td colspan="7">'+emptyHTML('该筛选下暂无记录')+'</td></tr>')+'</tbody></table></div></div>';
}
function vChat(){
  if(S.data.convsErr&&!S.data.convThreads)return errHTML(S.data.convsErr,'refresh-chat');
  return chatModebar()+(S.ui.chatMode==='list'?chatListView():chatIMView());
}
/* 列表模式才需要平铺消息；IM 模式只用聚合线程，避免多余请求 */
function ensureFlatConvs(){
  if(S.data.convs)return;
  api('/conversations'+scopeQ('limit=200')).then(function(d){
    S.data.convs=d.items||[];
    if(S.route==='chat'&&S.ui.chatMode==='list'){$('#view').innerHTML=vChat();}
  }).catch(function(){});
}
function mountChat(){
  setPoll('convs','/conversations/threads'+scopeQ('limit=200'),15,function(d,e){
    if(d){
      S.data.convThreads=d.items||[];S.data.convsErr=null;
      var first=S.data.convThreads[0];
      var known=S.data.convThreads.some(function(t){return threadKey(t)===S.ui.activeConv;});
      if((!S.ui.activeConv||!known)&&first){S.ui.activeConv=threadKey(first);S.data.threadMsgs=null;S.data.convCtx=null;}
    }
    else S.data.convsErr=e;
    if(S.route==='chat'){
      $('#view').innerHTML=vChat();
      if(S.ui.chatMode==='list')ensureFlatConvs();
      // 已选中会话的历史在轮询中静默刷新，避免打断正在输入的回复
      if(S.data.threadMsgs===null&&S.ui.activeConv)loadConvDetail();
      else{renderThread();renderCtx();refreshThreadMsgs();}
    }
    updateBadges();
  });
  if(S.ui.chatMode==='list')ensureFlatConvs();
  if(S.ui.activeConv)loadConvDetail();else{renderThread();renderCtx();}
}
/* 轮询时只更新气泡，不重建右栏（右栏含 FAQ，重建会打断点选） */
function refreshThreadMsgs(){
  var t=activeThread();if(!t)return;
  var key=S.ui.activeConv;
  api('/conversations/thread?shop_id='+encodeURIComponent(t.shop_id)+'&buyer_uid='+encodeURIComponent(t.buyer_uid)+'&limit=500').then(function(d){
    if(S.ui.activeConv!==key)return;
    var next=d.items||[];
    if((S.data.threadMsgs||[]).length!==next.length){S.data.threadMsgs=next;renderThread();}
  }).catch(function(){});
}
function chatBadge(){
  var th=S.data.convThreads;
  if(th)return th.reduce(function(n,t){return n+(t.attention_count||0);},0);
  return (S.data.convs||[]).filter(function(r){return r.status==='received'||r.status==='failed';}).length;
}
Acts['chat-mode']=function(el){
  S.ui.chatMode=el.getAttribute('data-arg');
  if(S.ui.chatMode==='list')ensureFlatConvs();
  $('#view').innerHTML=vChat();renderThread();renderCtx();
};
Acts['select-conv']=function(el){
  var k=el.getAttribute('data-arg');
  if(k===S.ui.activeConv)return;
  S.ui.activeConv=k;
  $('#view').innerHTML=vChat();loadConvDetail();
};
Acts['open-rec']=function(el){
  S.ui.activeConv=el.getAttribute('data-arg');S.ui.chatMode='im';
  $('#view').innerHTML=vChat();loadConvDetail();
};
Acts['conv-filter']=function(el){S.ui.convFilter=el.getAttribute('data-arg');$('#view').innerHTML=vChat();renderThread();renderCtx();};
Acts['open-conv']=function(el){S.ui.activeConv=el.getAttribute('data-arg');S.ui.chatMode='im';go('chat');};
Acts['use-faq']=function(el){
  var i=parseInt(el.getAttribute('data-arg'),10);
  var items=((S.data.convCtx||{}).faq||{}).items||[];
  var x=items[i];if(!x)return;
  var ta=$('#chat-ta');if(!ta){toast('当前没有回复输入框','alert');return;}
  ta.value=String(x.content||'');grow(ta);ta.focus();
};
function renderConvs(){
  var box=document.querySelector('.convs');if(!box)return;
  $('#view').innerHTML=vChat();renderThread();renderCtx();
}
/* 取该会话最新一条消息 id：回复/转人工都挂在它上面 */
function activeLastMsgId(){
  var msgs=S.data.threadMsgs||[];
  for(var i=msgs.length-1;i>=0;i--)if(msgs[i].id!=null)return msgs[i].id;
  var t=activeThread();
  return t?t.last_message_id:null;
}
Acts['send-reply']=function(){
  var ta=$('#chat-ta');if(!ta)return;
  var text=ta.value.trim();if(!text)return;
  var id=activeLastMsgId();
  if(id==null){toast('请先选择会话','alert');return;}
  var btn=document.querySelector('[data-act="send-reply"]');btn.disabled=true;
  apiPost('/conversations/reply',{message_id:id,content:text}).then(function(r){
    toast('已以客服身份发送'+(r.learning&&r.learning.proposal_id?' · 已触发学习捕捉':''),'send');
    ta.value='';grow(ta);
    loadConvDetail();
    api('/conversations/threads'+scopeQ('limit=200')).then(function(d){
      S.data.convThreads=d.items||[];
      if(S.route==='chat'){$('#view').innerHTML=vChat();renderThread();renderCtx();}
      updateBadges();
    }).catch(function(){});
  }).catch(function(e){toastErr(e,'发送失败');}).finally(function(){btn.disabled=false;});
};
Acts['transfer-conv']=function(){
  var t=activeThread();if(!t)return;
  var id=activeLastMsgId();
  if(id==null){toast('该会话暂无可转接的消息','alert');return;}
  confirmDlg('转人工','将买家「'+t.buyer+'」的最新消息转接给其他在线客服（平台自动分配）。','确认转接',function(){
    return apiPost('/conversations/transfer',{message_id:id}).then(function(r){
      toast('已转接至 '+r.target_cs_uid,'send');
      loadConvDetail();
    });
  });
};
ROUTES.chat={name:'智能会话',perm:'conversation.read',cls:'view--flush',render:vChat,mount:mountChat};

/* ================= 订单中心 ================= */
function orderChips(items){
  var uniq={},risk=0;
  items.forEach(function(o){uniq[o.status_name||o.status_display||o.status]=(uniq[o.status_name||o.status_display||o.status]||0)+1;if(o.risk_status)risk++;});
  var chips=[['all','全部',items.length]];
  Object.keys(uniq).slice(0,5).forEach(function(k){chips.push(['st:'+k,k,uniq[k]]);});
  if(risk)chips.push(['risk','风险单',risk]);
  return chips.map(function(c){return '<span class="ftab'+(S.ui.orderFilter===c[0]?' active':'')+'" data-act="order-filter" data-arg="'+esc(c[0])+'">'+esc(c[1])+'<i>'+c[2]+'</i></span>';}).join('');
}
function orderRow(o){
  var risk=!!o.risk_status;
  return '<tr'+(risk?' class="row-abnormal"':'')+'>'+
  '<td class="mono" style="font-size:11px">'+esc(o.external_id||o.id)+'</td>'+
  '<td><b style="font-weight:700">'+esc(o.buyer_alias||'—')+'</b><div class="row-sub">'+esc(o.province||'')+'</div></td>'+
  '<td class="cell-last"><span style="font-weight:600">'+esc(o.goods_name||'—')+'</span>'+(o.goods_spec?'<p>'+esc(o.goods_spec)+'</p>':'')+'</td>'+
  '<td class="mono">'+(o.goods_quantity||1)+' × '+fmtMoney(o.goods_amount)+'</td>'+
  '<td><span class="chip">'+esc(o.status_display||o.status_name||o.status)+'</span></td>'+
  '<td><span class="chip '+(risk?'chip-red':'')+'">'+esc(risk?('风险 · '+o.risk_status_display||o.risk_status):(o.shipping_status_display||o.shipping_status_name||'—'))+'</span>'+
  (o.tracking_number?'<div class="row-sub mono">'+esc(o.tracking_number)+'</div>':'')+'</td>'+
  '<td class="mono" style="font-size:11px">'+fmtISO(o.ordered_at)+'</td></tr>';
}
function renderOrders(){
  var items=S.data.orders||[];
  var f=S.ui.orderFilter;
  var list=items.filter(function(o){
    if(f==='all')return true;
    if(f==='risk')return !!o.risk_status;
    if(f.indexOf('st:')===0)return (o.status_name||o.status_display||o.status)===f.slice(3);
    return true;
  });
  var tb=$('#orders-tbody');if(tb)tb.innerHTML=list.map(orderRow).join('')||'<tr><td colspan="7">'+emptyHTML('该筛选下暂无订单 · 可先点击「同步订单」')+'</td></tr>';
  var oc=$('#order-chips');if(oc)oc.innerHTML=orderChips(items);
  var cnt=$('#orders-cnt');if(cnt)cnt.textContent='共 '+list.length+' 条';
}
function vOrders(){
  if(S.data.ordersErr&&!S.data.orders)return errHTML(S.data.ordersErr,'refresh-orders');
  var items=S.data.orders||[];
  var risk=items.filter(function(o){return o.risk_status;}).length;
  var gmv=items.reduce(function(s,o){return s+(o.goods_amount||0);},0);
  return pageHead('订单中心','平台订单投影 · 只读同步 — 金额单位分，由 /api/orders/sync 拉取',
  (can('order.sync')?'<button class="btn btn-sm" data-act="orders-sync">'+I.sync+' 同步订单</button>':''))+
  '<div class="list-stats">'+
  '<div class="ls-card reveal"><b>'+items.length+'</b><span>已同步订单</span></div>'+
  '<div class="ls-card r reveal"><b>'+risk+'</b><span>风险订单</span></div>'+
  '<div class="ls-card g reveal"><b>'+fmtMoney(gmv)+'</b><span>商品总额</span></div>'+
  '<div class="ls-card v reveal"><b>'+new Set(items.map(function(o){return o.shop_id;})).size+'</b><span>涉及店铺</span></div></div>'+
  '<div class="panel reveal"><div class="panel-head" style="flex-wrap:wrap;gap:8px"><div class="ftabs" id="order-chips" style="padding:0"></div><span class="chip" id="orders-cnt" style="margin-left:auto"></span></div>'+
  '<table class="tbl"><thead><tr><th>订单号</th><th>买家</th><th>商品</th><th>数量 × 金额</th><th>状态</th><th>物流 · 风险</th><th>下单时间</th></tr></thead><tbody id="orders-tbody"></tbody></table></div>';
}
function mountOrders(){
  setPoll('orders','/orders'+scopeQ('limit=200'),60,function(d,e){
    if(d){S.data.orders=d.items;S.data.ordersErr=null;}else S.data.ordersErr=e;
    if(S.route==='orders'){$('#view').innerHTML=vOrders();renderOrders();}
  });
  renderOrders();
}
Acts['order-filter']=function(el){S.ui.orderFilter=el.getAttribute('data-arg');renderOrders();};
Acts['orders-sync']=function(el){
  el.disabled=true;el.textContent='同步中…';
  apiPost('/orders/sync',{shop_id:S.scope}).then(function(r){
    toast('订单同步完成 · 抓取 '+r.fetched+' 条，入库 '+r.stored+' 条','sync');
    mountOrders();
  }).catch(function(e){toastErr(e,'同步失败');}).finally(function(){el.disabled=false;el.innerHTML=I.sync+' 同步订单';});
};
Acts['refresh-orders']=function(){mountOrders();};
ROUTES.orders={name:'订单中心',perm:'order.read',cls:'',render:vOrders,mount:mountOrders};
