/* ============================================================
   OpsDeck · views-ops.js — 数据洞察 / 店铺与账号 / 告警中心
   数据源：/api/dashboard · /api/dsr · /api/reports · /api/shops
          /api/runtime · /api/accounts/* · /api/alerts
   原则：官方指标未接入时显示「待接入」，绝不伪造分数
   ============================================================ */
'use strict';

/* ================= 数据洞察 ================= */
function areaChart(data,labels,color){
  if(!data||data.length<2)return emptyHTML('样本不足');
  var W=600,H=200,pl=46,pr=14,pt=16,pb=26;
  var max=Math.max.apply(null,data),min=Math.min.apply(null,data);
  var span=(max-min)||1;max=max+span*0.14;min=Math.max(0,min-span*0.18);
  function X(i){return pl+i*(W-pl-pr)/(data.length-1);}
  function Y(v){return pt+(1-(v-min)/(max-min))*(H-pt-pb);}
  var pts=data.map(function(v,i){return X(i).toFixed(1)+','+Y(v).toFixed(1);});
  var area='M'+X(0).toFixed(1)+','+(H-pb)+' L'+pts.join(' L')+' L'+X(data.length-1).toFixed(1)+','+(H-pb)+' Z';
  var grid='',i;
  for(i=0;i<=3;i++){
    var gy=pt+i*(H-pt-pb)/3,gv=max-(max-min)*i/3;
    grid+='<line x1="'+pl+'" y1="'+gy.toFixed(1)+'" x2="'+(W-pr)+'" y2="'+gy.toFixed(1)+'" class="ch-grid"/>'+
    '<text x="'+(pl-8)+'" y="'+(gy+3).toFixed(1)+'" class="ch-lab" text-anchor="end">'+(gv>=100?Math.round(gv).toLocaleString():gv.toFixed(1))+'</text>';
  }
  var xl=labels.map(function(l,idx){return '<text x="'+X(idx).toFixed(1)+'" y="'+(H-8)+'" class="ch-lab" text-anchor="middle">'+l+'</text>';}).join('');
  var dots=data.map(function(v,idx){return '<circle cx="'+X(idx).toFixed(1)+'" cy="'+Y(v).toFixed(1)+'" r="3.2" style="fill:'+color+';stroke:var(--surface);stroke-width:1.5" class="ch-dot"/>';}).join('');
  return '<svg class="chart-svg" viewBox="0 0 '+W+' '+H+'">'+grid+
  '<path d="'+area+'" style="fill:'+color+';opacity:.10"/>'+
  '<polyline points="'+pts.join(' ')+'" class="ch-line" pathLength="1" style="stroke:'+color+'"/>'+dots+xl+'</svg>';
}
function barRow(label,val,max,display,color){
  var w=Math.max(2,Math.min(100,val/max*100));
  return '<div class="cmp-row"><span class="cmp-lab">'+label+'</span><div class="cmp-track"><i style="width:'+w.toFixed(1)+'%;background:'+color+'"></i></div><span class="cmp-val mono">'+display+'</span></div>';
}
function fmtSecs(s){if(s==null||isNaN(s))return '—';s=Math.round(s);if(s<60)return s+' 秒';var m=Math.floor(s/60);if(m<60)return m+' 分 '+pad(s%60)+' 秒';return Math.floor(m/60)+' 时 '+pad(m%60)+' 分';}
function sdKpi(label,num,unit,delta,note,warn){
  return '<div class="kpi reveal"><div class="kpi-label"><span>'+label+'</span><span class="chip chip-violet">官方</span></div>'+
  '<div class="kpi-num"'+(warn?' style="color:var(--red)"':'')+'>'+num+'<span class="kpi-unit">'+unit+'</span></div>'+
  (delta?'<span class="kpi-delta'+(delta.indexOf('-')===0?'':' good')+'">较上期 '+delta+'</span>':'')+
  (note?'<div class="kpi-note">'+note+'</div>':'')+'</div>';
}
function sdDelta(cmp,key){if(!cmp||cmp[key]==null)return '';var v=cmp[key];return (v>=0?'+':'')+v.toFixed(1)+'%';}
function anaService(){
  var sd=S.data.serviceData;
  if(!sd)return emptyHTML('加载中…');
  var snap=sd.snapshot;
  var syncBtn=can('report.generate')?'<button class="btn btn-sm" data-act="sd-sync">'+I.sync+' 立即同步官方服务数据</button>':'';
  if(!snap){
    return '<div class="panel reveal"><div style="padding:46px 20px;text-align:center">'+
    '<div style="font-size:15px;font-weight:600;margin-bottom:8px">官方服务数据尚未同步</div>'+
    '<div class="kpi-note" style="margin-bottom:16px">同步后这里展示拼多多商家后台「服务数据」官方口径：3 分钟回复率、服务体验分、数据赋能运营等</div>'+
    (syncBtn||'<span class="chip">无同步权限</span>')+'</div></div>';
  }
  var ov=snap.overview||{},ss=snap.serve_score||{},ms=snap.mall_score||{};
  var cmp=ov.compare||null;
  var thr=ov.reply_rate_3min_threshold!=null?ov.reply_rate_3min_threshold:50;
  var below=ov.manu_reply_rate_3min!=null&&ov.manu_reply_rate_3min<thr;
  var kpis='<div class="kpi-row">'+
  sdKpi('3分钟人工回复率',ov.manu_reply_rate_3min!=null?ov.manu_reply_rate_3min:'—','%',sdDelta(cmp,'manu_reply_rate_3min'),'考核线 '+thr+'%'+(below?' · <b style="color:var(--red)">未达标</b>':' · 达标'),below)+
  sdKpi('30秒人工回复率',ov.manu_reply_rate_30s!=null?ov.manu_reply_rate_30s:'—','%',sdDelta(cmp,'manu_reply_rate_30s'))+
  sdKpi('平均响应时长',ov.artificial_response_time!=null?fmtSecs(ov.artificial_response_time):'—','',sdDelta(cmp,'artificial_response_time'),'首条人工响应 · 越短越好')+
  sdKpi('咨询人数',ov.consult_user_cnt!=null?(ov.consult_user_cnt+'').toLocaleString():'—','人',sdDelta(cmp,'consult_user_cnt'),'接待 '+((ov.receive_user_cnt!=null?ov.receive_user_cnt:'—')+'').toLocaleString()+' 人')+
  sdKpi('服务负向信号',(ov.unsatisfied_serve_cnt||0)+(ov.serve_refund_cnt||0)+(ov.complain_cs_user_cnt||0),'起','','不满评价 '+ov.unsatisfied_serve_cnt+' · 服务退款 '+ov.serve_refund_cnt+' · 投诉 '+ov.complain_cs_user_cnt)+
  '</div>';
  // 服务体验分
  var dims=[['商品体验',ss.sp_lm_score],['发货体验',ss.fh_lm_score],['物流体验',ss.wl_lm_score],['基础服务',ss.jcfw_lm_score],['服务态度',ss.atti_lm_score]];
  var servePanel='<div class="panel reveal"><div class="panel-head"><h3>服务体验分</h3><span class="chip">满分 5 分</span></div><div style="padding:14px 16px">'+
  '<div style="display:flex;align-items:baseline;gap:10px;margin-bottom:12px"><span class="kpi-num mono" style="font-size:30px">'+(ss.cstmr_serv_score!=null?Number(ss.cstmr_serv_score).toFixed(2):'—')+'</span>'+
  (ss.cstmr_serv_rank!=null?'<span class="kpi-note">排名分位 '+Number(ss.cstmr_serv_rank).toFixed(1)+'%（越小越好）</span>':'')+'</div>'+
  dims.map(function(d2){var v=d2[1];return '<div class="cmp-row"><span class="cmp-lab">'+d2[0]+'</span><div class="cmp-track"><i style="width:'+((v||0)/5*100).toFixed(1)+'%;background:'+(v!=null&&v<3?'var(--red)':'#7c5ff5')+'"></i></div><span class="cmp-val mono">'+(v!=null?Number(v).toFixed(2):'—')+'</span></div>';}).join('')+
  '<div class="kpi-note" style="margin-top:10px">近 30 天平台介入率 '+(ss.pt_help_rate_1m!=null?Number(ss.pt_help_rate_1m).toFixed(2)+'%':'—')+'</div>'+
  ((ss.hot_problems||[]).length?'<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:10px">'+ss.hot_problems.map(function(p){return '<span class="chip">'+esc(p.title)+' · '+(p.order_cnt!=null?p.order_cnt+'单':(p.order_rate!=null?p.order_rate+'%':''))+'</span>';}).join('')+'</div>':'')+
  '</div></div>';
  // 数据赋能运营
  var items=ms.improvement_items||[];
  var mallPanel='<div class="panel reveal"><div class="panel-head"><h3>数据赋能运营</h3><span class="chip">店铺评分</span></div><div style="padding:14px 16px">'+
  '<div style="display:flex;align-items:baseline;gap:10px;margin-bottom:4px"><span class="kpi-num mono" style="font-size:30px">'+(ms.mall_score!=null?Number(ms.mall_score).toFixed(1):'—')+'</span>'+
  (ms.mall_level!=null?'<span class="chip chip-violet">层级 '+ms.mall_level+'</span>':'')+
  (ms.cfm_ordr_amt!=null?'<span class="kpi-note">确认收货 ¥'+Number(ms.cfm_ordr_amt).toLocaleString('zh-CN',{maximumFractionDigits:0})+'</span>':'')+'</div>'+
  [['商品质量',ms.goods_quality_pct],['营销能力',ms.promotion_capacity_pct],['服务质量',ms.service_quality_pct]].map(function(d2){var v=d2[1];return '<div class="cmp-row"><span class="cmp-lab">'+d2[0]+'</span><div class="cmp-track"><i style="width:'+(v!=null?Math.min(100,v).toFixed(1):'2')+'%;background:#22c55e"></i></div><span class="cmp-val mono">'+(v!=null?Number(v).toFixed(1)+'%':'—')+'</span></div>';}).join('')+
  (items.length?'<div style="margin-top:12px;font-size:12px;color:var(--faint);margin-bottom:6px">短板项 · 平台建议优先提升</div>'+
  items.slice(0,6).map(function(it){return '<div class="cmp-row"><span class="cmp-lab">'+esc(it.dimension)+' · '+esc(it.name)+'</span><div class="cmp-track sm"><i style="width:'+(it.score!=null?Math.min(100,it.score).toFixed(1):'2')+'%;background:'+(it.in_danger?'var(--red)':'#f59e0b')+'"></i></div><span class="cmp-val mono">'+(it.score!=null?Number(it.score).toFixed(1):'—')+(it.in_danger?' ⚠':'')+'</span></div>';}).join(''):'')+
  '</div></div>';
  // 官方趋势
  var days=(S.data.serviceTrend&&S.data.serviceTrend.days)||[];
  var labels=days.map(function(x){return String(x.stat_date).slice(5);});
  var lastPeer=days.length?days[days.length-1].avg_reply_30s_rate_total:null;
  var trendPanel='<div class="panel reveal" style="margin-top:14px"><div class="panel-head"><h3>官方服务趋势 · 近 '+days.length+' 天</h3>'+
  '<span class="chip">30秒回复率同行均值 '+(lastPeer!=null?Number(lastPeer).toFixed(1)+'%':'—')+'</span></div>'+
  (days.length>=2?'<div class="ana-grid" style="margin-top:10px">'+
  '<div><div class="kpi-note" style="margin:0 0 6px 2px">3分钟人工回复率（%）</div>'+areaChart(days.map(function(x){return x.manu_reply_rate_3min||0;}),labels,'#7c5ff5')+'</div>'+
  '<div><div class="kpi-note" style="margin:0 0 6px 2px">咨询人数</div>'+areaChart(days.map(function(x){return x.consult_user_cnt||0;}),labels,'#22c55e')+'</div>'+
  '</div>':emptyHTML('官方日序列不足 · 同步后自动生成'))+'</div>';
  return kpis+'<div class="ana-grid" style="margin-top:14px">'+servePanel+mallPanel+'</div>'+trendPanel+
  '<div class="callout reveal" style="margin-top:14px"><div class="co-t">'+I.chart+' 数据说明</div>以上全部来自拼多多商家后台官方接口，采集于 '+relTime(snap.captured_at)+'。'+syncBtn+'</div>';
}
function anaTrend(){
  var d=S.data.dash;if(!d)return emptyHTML('暂无数据');
  var t=d.trend||[],days=t.map(function(x){return String(x.date).slice(5);});
  var colors=['#7c5ff5','#22c55e','#f59e0b','#ef4444'];
  var series=[['消息量','inbound'],['已回复','replied'],['转人工','transferred'],['失败','failed']];
  return '<div class="ana-grid">'+series.map(function(s,i){
    return '<div class="panel reveal"><div class="panel-head"><h3>'+s[0]+' · 近 '+d.summary.days+' 天</h3><span class="chip" style="color:'+colors[i]+'">合计 '+t.reduce(function(a,x){return a+(x[s[1]]||0);},0).toLocaleString()+'</span></div>'+
    '<div class="chart-box">'+areaChart(t.map(function(x){return x[s[1]]||0;}),days,colors[i])+'</div></div>';
  }).join('')+'</div>'+
  '<div class="panel reveal" style="margin-top:14px"><div class="panel-head"><h3>店铺横向对比</h3><span class="chip">近 '+d.summary.days+' 天</span></div><div class="cmp-grid">'+
  (d.shops||[]).map(function(s){
    var c='#7c5ff5';
    return '<div class="cmp-block"><div class="cmp-name"><b>'+esc(s.shop_name||s.shop_id)+'</b></div>'+
    barRow('消息量',s.messages||0,Math.max.apply(null,(d.shops||[]).map(function(x){return x.messages||1;})),(s.messages||0).toLocaleString(),c)+
    barRow('回复率',s.reply_rate||0,100,s.reply_rate!=null?s.reply_rate+'%':'—',c)+
    barRow('3分钟响应',s.three_min_rate||0,100,s.three_min_rate!=null?s.three_min_rate+'%':'—',s.three_min_rate!=null&&s.three_min_rate<90?'var(--red)':c)+
    '</div>';
  }).join('')+'</div></div>';
}
function dsrCard(s){
  var pending=s.overall_star==null;
  return '<div class="dsr-card reveal"><div class="dsr-head"><b>'+esc(s.description||s.shop_id)+'</b>'+
  '<span class="chip">'+esc(s.growth_level||'—')+'</span>'+
  '<span class="dsr-star mono">'+(pending?'待接入':'★ '+s.overall_star)+'</span></div>'+
  (pending?'<div class="dsr-pending">'+I.sync+' 官方 DSR 尚未接入 — 接入后每 '+(S.data.sysStatus&&S.data.sysStatus.dsr_sync_interval_hours||4)+' 小时自动同步</div>':
  '<div class="dsr-dims">'+[['商品体验',s.goods_health_score],['服务体验',s.service_experience_score],['物流体验',s.logistics_score],['综合服务',s.service_experience_score!=null?s.service_score:null]].map(function(d2){
    var v=d2[1];
    return '<div class="dsr-dim"><span>'+d2[0]+'</span><div class="cmp-track sm"><i style="width:'+((v||0)/5*100).toFixed(1)+'%"></i></div><b class="mono">'+(v!=null?Number(v).toFixed(1):'—')+'</b></div>';
  }).join('')+'</div>')+
  '<div class="dsr-foot"><div><span>询单转化率</span><b class="mono">'+(s.inquiry_conversion_rate!=null?s.inquiry_conversion_rate+'%':'—')+'</b></div>'+
  '<div><span>官方3分钟回复率</span><b class="mono"'+(s.official_three_min_rate!=null&&s.official_three_min_rate<90?' style="color:var(--red)"':'')+'>'+(s.official_three_min_rate!=null?s.official_three_min_rate+'%':'—')+'</b></div></div>'+
  (s.official_three_min_rate!=null&&s.official_three_min_rate<90?'<div class="dsr-warn">'+I.alert+' 低于考核线 90%，建议核查排班与自动回复覆盖率</div>':'')+
  '<div class="dsr-meta mono">来源 '+esc(s.source||'—')+' · 采集 '+relTime(s.captured_at)+'</div></div>';
}
function anaDsr(){
  var d=S.data.dsr;
  if(!d)return emptyHTML('加载中…');
  return '<div class="dsr-grid">'+(d.items||[]).map(dsrCard).join('')+'</div>'+
  '<div class="callout warn reveal" style="margin-top:14px"><div class="co-t">⚠️ 考核口径说明</div>DSR 与 3 分钟回复率以拼多多商家后台官方口径为准（source='+esc(d.source||'pending')+'）；本地过程指标仅用于监控。'+
  (can('report.generate')?'<button class="btn btn-sm" style="margin-top:8px" data-act="dsr-sync">'+I.sync+' 立即同步官方指标</button>':'')+'</div>';
}
function anaReport(){
  var list=S.data.reports||[];
  return '<div class="war-grid">'+
  '<div class="panel reveal"><div class="panel-head"><h3>最新日报</h3>'+(list[0]?'<span class="chip chip-green">'+esc(list[0].report_date)+'</span>':'')+'</div>'+
  (list[0]?'<div class="report-doc"><pre>'+esc(list[0].content||'（空）')+'</pre><div class="hist-row mono" style="color:var(--faint)">'+I.file+' '+esc(list[0].output_path||'')+'</div></div>':emptyHTML('暂无日报 · 点击右侧生成'))+'</div>'+
  '<div style="display:flex;flex-direction:column;gap:14px">'+
  '<div class="panel reveal"><div class="panel-head"><h3>日报操作</h3></div><div style="padding:14px 16px;display:flex;flex-direction:column;gap:9px">'+
  (can('report.generate')?'<button class="btn btn-primary" data-act="gen-report">'+I.spark+' 生成今日日报</button>':'<span class="chip">无 report.generate 权限</span>')+
  '<div class="kpi-note">生成后写入 Obsidian 并推送飞书（若已配置）</div></div></div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>历史日报</h3><span class="chip">'+list.length+' 篇</span></div><div style="padding:6px 0">'+
  (list.slice(0,12).map(function(r){return '<div class="hist-row" data-act="report-open" data-arg="'+r.id+'">'+I.file+' '+esc(r.report_date)+' · '+esc(r.title||'')+
  '<span class="chip'+(r.delivered?' chip-green':'')+'" style="margin-left:auto">'+(r.delivered?'已推送':'未推送')+'</span></div>';}).join('')||emptyHTML('暂无'))+
  '</div></div></div></div>';
}
function vAnalytics(){
  var tabs=[['service','服务数据'],['trend','经营趋势'],['dsr','DSR 质量'],['report','日报中心']];
  return pageHead('数据洞察','拼多多官方服务数据 · 本地经营趋势 · 官方考核指标 · 日报沉淀',
  '<span class="chip chip-violet">'+I.chart+' 数据截至 '+new Date().toTimeString().slice(0,5)+'</span>')+
  '<div class="tabs">'+tabs.map(function(t){return '<span class="tab'+(S.ui.anaTab===t[0]?' active':'')+'" data-act="ana-tab" data-arg="'+t[0]+'">'+t[1]+'</span>';}).join('')+'</div>'+
  '<div id="ana-body">'+anaBodyHTML()+'</div>';
}
function anaBodyHTML(){return S.ui.anaTab==='service'?anaService():S.ui.anaTab==='trend'?anaTrend():S.ui.anaTab==='dsr'?anaDsr():anaReport();}
function anaBody(){var el=$('#ana-body');if(el)el.innerHTML=anaBodyHTML();}
function mountAnalytics(){
  if(!S.data.dash)api('/dashboard'+scopeQ('days=7')).then(function(d){S.data.dash=d;if(S.route==='analytics')anaBody();}).catch(function(){});
  api('/service-data'+scopeQ()).then(function(d){S.data.serviceData=d;if(S.route==='analytics'&&S.ui.anaTab==='service')anaBody();}).catch(function(){});
  api('/service-data/trend'+scopeQ('days=30')).then(function(d){S.data.serviceTrend=d;if(S.route==='analytics'&&S.ui.anaTab==='service')anaBody();}).catch(function(){});
  api('/dsr'+scopeQ()).then(function(d){S.data.dsr=d;if(S.route==='analytics'&&S.ui.anaTab==='dsr')anaBody();}).catch(function(){});
  api('/reports?limit=30').then(function(d){S.data.reports=d.items;if(S.route==='analytics'&&S.ui.anaTab==='report')anaBody();}).catch(function(){});
}
Acts['ana-tab']=function(el){S.ui.anaTab=el.getAttribute('data-arg');anaBody();};
Acts['sd-sync']=function(el){
  el.disabled=true;el.textContent='同步中…（约 30 秒）';
  apiPost('/service-data/sync',{shop_id:S.scope}).then(function(r){toast('官方服务数据同步完成 · 成功 '+r.ok+' / 失败 '+r.failed,'sync');
    Promise.all([api('/service-data'+scopeQ()),api('/service-data/trend'+scopeQ('days=30'))]).then(function(rs){S.data.serviceData=rs[0];S.data.serviceTrend=rs[1];anaBody();});
  }).catch(function(e){toastErr(e,'同步失败');}).finally(function(){el.disabled=false;el.innerHTML=I.sync+' 立即同步官方服务数据';});
};
Acts['dsr-sync']=function(el){
  el.disabled=true;el.textContent='同步中…';
  apiPost('/dsr/sync',{shop_id:S.scope}).then(function(r){toast('官方 DSR 同步完成 · 成功 '+r.ok+' / 失败 '+r.failed,'sync');
    api('/dsr'+scopeQ()).then(function(d){S.data.dsr=d;anaBody();});
  }).catch(function(e){toastErr(e,'同步失败');}).finally(function(){el.disabled=false;el.innerHTML=I.sync+' 立即同步官方指标';});
};
Acts['gen-report']=function(el){
  el.disabled=true;el.textContent='生成中…';
  apiPost('/reports/generate'+scopeQ(),{}).then(function(r){toast('日报已生成：'+r.title,'file');
    api('/reports?limit=30').then(function(d){S.data.reports=d.items;anaBody();});
  }).catch(function(e){toastErr(e,'生成失败');}).finally(function(){el.disabled=false;el.innerHTML=I.spark+' 生成今日日报';});
};
Acts['report-open']=function(el){
  var r=(S.data.reports||[]).filter(function(x){return String(x.id)===String(el.getAttribute('data-arg'));})[0];
  if(r)openDialog('日报 · '+r.report_date,'<pre class="report-pre">'+esc(r.content||'')+'</pre>','关闭',function(){return true;});
};
ROUTES.analytics={name:'数据洞察',perm:'dashboard.read',cls:'',render:vAnalytics,mount:mountAnalytics};

/* ================= 店铺与账号 ================= */
var ACCT_ST={1:['在线','chip-green'],0:['休息','chip-amber'],3:['离线','chip-red']};
function acctCard(a){
  var r=(S.data.runtime||[]).filter(function(x){return x.shop_id===a.shop_id&&x.user_id===a.user_id;})[0];
  var running=r&&r.state==='running';
  var st=ACCT_ST[a.status]||['未验证','chip'];
  var mg=can('account.manage'),rc=can('runtime.control');
  return '<div class="acct-card reveal"><div class="acct-head">'+
  '<div class="store-logo" style="--c:'+(running?'#22c55e':a.credentials_available?'#f59e0b':'#ef4444')+'">'+esc((a.shop_name||a.username||'?').slice(0,1))+'</div>'+
  '<div style="flex:1;min-width:0"><div class="store-name">'+esc(a.shop_name||a.username)+' <span class="chip '+st[1]+'">'+st[0]+'</span>'+
  '<span class="chip '+(a.credential_storage==='macos-keychain'?'chip-green':'chip-red')+'">'+I.lock+' '+(a.credential_storage==='macos-keychain'?'KeyChain 托管':'凭据缺失')+'</span></div>'+
  '<div class="store-meta mono">账号 '+esc(a.username)+' · shop_id '+esc(a.shop_id)+(r&&r.started_at?' · 托管启动 '+relTime(r.started_at):'')+'</div></div>'+
  (rc?'<label class="switch" title="AI 托管开关"><input type="checkbox" data-rt="'+esc(a.shop_id)+':'+esc(a.user_id)+'"'+(running?' checked':'')+'><span></span></label>':'')+'</div>'+
  (!a.credentials_available?'<div class="acct-expired">'+I.alert+' 凭据不可用 — 自动回复已无法工作，请重新完成可视化登录'+
  (mg?'<button class="btn btn-primary btn-sm" data-act="acct-login" data-arg="'+esc(a.username)+'" style="margin-left:auto">'+I.sync+' 可视化登录</button>':'')+'</div>':
  r&&r.state==='error'?'<div class="acct-expired">'+I.alert+' 运行时异常：'+esc(r.error||'未知')+'</div>':'')+
  '<div class="acct-grid">'+
  '<div class="acct-cell"><span>凭据存储</span><b>'+(a.credential_storage==='macos-keychain'?'macOS KeyChain · AES':'缺失')+'</b></div>'+
  '<div class="acct-cell"><span>凭据版本</span><b class="mono">v'+esc(a.credential_version!=null?a.credential_version:'—')+'</b></div>'+
  '<div class="acct-cell"><span>运行状态</span><b class="mono" style="color:'+(running?'var(--green)':r?'var(--red)':'var(--muted)')+'">'+(running?'running':r?r.state:'stopped')+'</b></div>'+
  '<div class="acct-cell"><span>渠道</span><b class="mono">'+esc(a.channel_name||'pdd')+'</b></div></div>'+
  (r&&r.runtime_blockers&&r.runtime_blockers.length?'<div class="dsr-warn" style="margin-top:12px">'+I.alert+' '+r.runtime_blockers.map(esc).join(' · ')+'</div>':'')+
  '<div class="acct-foot">'+
  (mg?'<button class="btn btn-sm" data-act="acct-verify" data-arg="'+esc(a.shop_id)+'" data-u="'+esc(a.user_id)+'">'+I.check+' 验证凭据</button>'+
  '<button class="btn btn-sm" data-act="acct-login" data-arg="'+esc(a.username)+'">'+I.sync+' 重新登录</button>'+
  '<button class="btn btn-danger-ghost btn-sm" data-act="acct-del" data-arg="'+esc(a.shop_id)+'" data-u="'+esc(a.user_id)+'" data-n="'+esc(a.shop_name||a.username)+'">移除</button>':'')+
  '<span class="mono" style="margin-left:auto;font-size:10px;color:var(--faint)">'+(running?'RUNTIME ACTIVE':'IDLE')+'</span></div></div>';
}
function vStores(){
  var accts=(S.data.shops&&S.data.shops.items)||[];
  var rt=S.data.runtime||[],run=rt.filter(function(x){return x.state==='running';}).length;
  var cred=accts.filter(function(a){return a.credentials_available;}).length;
  return pageHead('店铺与账号','凭据生命周期托管 — 登录态仅存 macOS KeyChain，可视化登录唤起 Playwright 浏览器',
  (can('account.manage')?'<button class="btn btn-primary btn-sm" data-act="acct-add">+ 接入新店铺</button>':''))+
  '<div class="list-stats">'+
  '<div class="ls-card reveal"><b>'+accts.length+'</b><span>托管账号</span></div>'+
  '<div class="ls-card g reveal"><b>'+run+'</b><span>运行中</span></div>'+
  '<div class="ls-card '+(cred<accts.length?'r':'g')+' reveal"><b>'+cred+'/'+accts.length+'</b><span>凭据可用</span></div>'+
  '<div class="ls-card v reveal"><b>'+rt.filter(function(x){return x.state==='error';}).length+'</b><span>运行异常</span></div></div>'+
  (accts.map(acctCard).join('')||emptyHTML('尚未接入店铺 · 点击右上角「接入新店铺」'));
}
function mountStores(){
  api('/shops').then(function(d){S.data.shops=d;if(S.route==='stores')$('#view').innerHTML=vStores();}).catch(function(){});
  api('/runtime').then(function(d){S.data.runtime=d.items;renderSvc();if(S.route==='stores')$('#view').innerHTML=vStores();}).catch(function(){});
}
function refreshShops(){api('/shops').then(function(d){S.data.shops=d;loadScope();if(S.route==='stores')$('#view').innerHTML=vStores();if(S.route==='warroom')mountWarroom();});}
Acts['acct-verify']=function(el){
  apiPost('/accounts/'+el.getAttribute('data-arg')+'/'+el.getAttribute('data-u')+'/verify',{}).then(function(r){
    toast('凭据验证通过 · '+esc(r.shop_name||r.username)+' 已恢复在线','check');refreshShops();
  }).catch(function(e){toastErr(e,'验证失败');});
};
Acts['acct-login']=function(el){
  var uname=el.getAttribute('data-arg');
  openDialog('可视化登录 · '+uname,
  fieldHTML('账号密码','password','type="password" required minlength="6" placeholder="用于在弹出的浏览器窗口中登录拼多多商家后台"')+
  '<div class="callout"><div class="co-t">'+I.eye+' 流程说明</div>服务端将唤起 Playwright 浏览器窗口（Mac 桌面可见），登录成功后凭据写入 macOS KeyChain，密码本身不落盘。</div>',
  '唤起登录窗口',function(form){
    return apiPost('/accounts/login',{username:uname,password:fdVal(form,'password'),headless:false}).then(function(r){
      toast('登录成功 · 凭据已写入 KeyChain','check');refreshShops();
    });
  });
};
Acts['acct-add']=function(){
  openDialog('接入新店铺',
  fieldHTML('商家后台账号','username','required minlength="3" maxlength="80"')+
  fieldHTML('账号密码','password','type="password" required minlength="6"')+
  '<div class="callout"><div class="co-t">'+I.shield+' 安全说明</div>密码仅用于本次 Playwright 可视化登录，成功后存入 macOS KeyChain，数据库不落明文。</div>',
  '唤起可视化登录',function(form){
    return apiPost('/accounts/login',{username:fdVal(form,'username'),password:fdVal(form,'password'),headless:false}).then(function(){
      toast('店铺接入成功','check');refreshShops();
    });
  });
};
Acts['acct-del']=function(el){
  confirmDlg('移除账号','将停止「'+el.getAttribute('data-n')+'」的托管运行时并删除账号记录（KeyChain 凭据一并清理）。','移除',function(){
    return apiDel('/accounts/'+el.getAttribute('data-arg')+'/'+el.getAttribute('data-u')).then(function(){
      toast('账号已移除','x');refreshShops();
    });
  },true);
};
ROUTES.stores={name:'店铺与账号',perm:'shop.read',cls:'',render:vStores,mount:mountStores};

/* ================= 告警中心 ================= */
var ALTYPE={connection:'link',cookie:'lock',llm:'cpu',reply:'chat',transfer:'send',dsr:'chart',account:'user',diagnosis:'brain',system:'gear',product_sync:'pkg',obsidian:'book'};
var ALROUTE={diagnosis:'warroom',system:'warroom',dsr:'analytics',account:'stores',obsidian:'kb',product_sync:'kb'};
function alertTarget(a){return ALROUTE[a.type]||'warroom';}
function alertRow(a){
  var sev=a.severity==='critical'?['P0','var(--red)']:a.severity==='error'?['P1','var(--amber)']:a.severity==='warning'?['P2','var(--faint)']:['P3','var(--faint)'];
  var rt=alertTarget(a),rn=(ROUTES[rt]||{}).name||rt,canGo=can((ROUTES[rt]||{}).perm||'alert.read');
  return '<div class="al-item"><span class="al-rail" style="background:'+sev[1]+'"></span>'+
  '<span class="al-ic" style="color:'+sev[1]+'">'+(I[ALTYPE[a.type]]||I.alert)+'</span>'+
  '<div class="al-body"'+(canGo?' data-act="handle-alert" data-arg="'+a.id+'" title="去「'+rn+'」处理"':'')+'><div class="al-title">'+esc(a.title)+' <span class="chip" style="margin-left:5px;color:'+sev[1]+';border-color:'+sev[1]+'">'+sev[0]+'</span></div>'+
  '<div class="al-detail">'+esc(a.detail||'')+'</div>'+
  '<div class="al-meta mono">'+esc(a.shop_id||'全部店铺')+' · '+relTime(a.created_at)+' · '+esc(a.type)+' <span class="chip chip-violet" style="margin-left:4px">→ '+esc(rn)+'</span></div></div>'+
  '<div class="al-acts">'+
  (canGo?'<button class="btn btn-primary btn-sm" data-act="handle-alert" data-arg="'+a.id+'">'+I.zap+' 去处理</button>':'')+
  (can('alert.resolve')?'<button class="btn btn-ghost btn-sm" data-act="resolve-alert" data-arg="'+a.id+'">'+I.check+' 标记已处理</button>':'')+'</div></div>';
}
function alertListHTML(){
  var list=S.data.alerts||[];
  var f=S.ui.alertFilter;
  if(f!=='all')list=list.filter(function(a){return f==='p0'?a.severity==='critical':f==='p1'?a.severity==='error':a.severity==='warning'||a.severity==='info';});
  return list.map(alertRow).join('')||emptyHTML(f==='all'?'当前没有未解决告警 · 一切正常':'该级别下暂无告警');
}
function renderAlertsList(){
  var el=$('#alerts-list');if(el)el.innerHTML=alertListHTML();
  var ch=$('#alert-chips');
  var all=S.data.alerts||[];
  if(ch)ch.innerHTML=[['all','全部',all.length],['p0','P0 紧急',all.filter(function(a){return a.severity==='critical';}).length],
  ['p1','P1 重要',all.filter(function(a){return a.severity==='error';}).length],['p2','P2 提示',all.filter(function(a){return a.severity==='warning'||a.severity==='info';}).length]]
  .map(function(c){return '<span class="ftab'+(S.ui.alertFilter===c[0]?' active':'')+'" data-act="alert-filter" data-arg="'+c[0]+'">'+c[1]+'<i>'+c[2]+'</i></span>';}).join('');
  var oc=$('#alerts-open-cnt');if(oc)oc.textContent=all.length+' 条未解决';
}
function vAlerts(){
  return pageHead('告警中心','P0–P3 全渠道告警收件箱 — 点「去处理」定位到对应页面，完成后「标记已处理」归档',
  '<span class="chip chip-red" id="alerts-open-cnt"></span>')+
  '<div class="ftabs" id="alert-chips" style="padding-left:0"></div>'+
  '<div class="panel reveal"><div id="alerts-list"></div></div>'+
  '<div class="kpi-note" style="margin-top:10px">接口仅返回未解决告警（≤200 条）· 每 20 秒轮询 · 历史可在「操作审计」追溯</div>';
}
function mountAlerts(){renderAlertsList();}
Acts['alert-filter']=function(el){S.ui.alertFilter=el.getAttribute('data-arg');renderAlertsList();};
Acts['handle-alert']=function(el){
  var id=el.getAttribute('data-arg');
  var a=(S.data.alerts||[]).filter(function(x){return String(x.id)===String(id);})[0];
  if(!a){toast('告警已不在列表（可能已被处理）','alert','warn');return;}
  var rt=alertTarget(a),rn=(ROUTES[rt]||{}).name||rt;
  if(a.shop_id){
    var sel=$('#scope-sel');
    if(sel&&sel.querySelector('option[value="'+a.shop_id+'"]')){sel.value=a.shop_id;S.scope=a.shop_id;}
  }
  go(rt);
  toast('已定位到「'+rn+'」· '+a.title,'zap');
};
Acts['resolve-alert']=function(el){
  apiPost('/alerts/'+el.getAttribute('data-arg')+'/resolve',{}).then(function(){
    toast('告警已标记处理并归档','check');
    api('/alerts').then(function(d){S.data.alerts=d.items;renderAlertsList();updateBadges();});
  }).catch(function(e){toastErr(e,'操作失败');});
};
function openAlerts(){return (S.data.alerts||[]).length;}
ROUTES.alerts={name:'告警中心',perm:'alert.read',cls:'',render:vAlerts,mount:mountAlerts};
