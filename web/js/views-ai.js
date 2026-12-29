/* ============================================================
   OpsDeck · views-ai.js — 技能学习中心 + 知识库
   数据源：/api/agent/* · /api/knowledge*
   安全：proposal_only=true · auto_publish 恒为 false（服务端强制）
   ============================================================ */
'use strict';

/* ================= 技能学习中心 ================= */
var RISKC={low:'chip-green',medium:'chip-amber',high:'chip-red'};
var PTYP={prompt:'提示词',skill:'技能',knowledge:'知识',platform_rule:'平台规则'};
var PSTAT={pending_review:['待审核','chip-amber'],approved:['已批准','chip-violet'],published:['已发布','chip-green'],rejected:['已打回','chip-red']};

function skillCard(sk){
  return '<div class="skill reveal'+(sk.enabled?'':' off')+'"><div class="skill-head"><b>'+esc(sk.name)+'</b>'+
  '<span class="chip '+RISKC[sk.risk_level||'low']+'">风险 '+(sk.risk_level||'low')+'</span>'+
  '<label class="switch" style="margin-left:auto"><input type="checkbox" data-skill="'+sk.id+'"'+(sk.enabled?' checked':'')+'><span></span></label></div>'+
  '<p class="skill-desc">'+esc(sk.description||'（无描述）')+'</p>'+
  (sk.trigger_phrases&&sk.trigger_phrases.length?'<div class="skill-trig">'+sk.trigger_phrases.slice(0,4).map(function(t){return '<span class="chip">'+esc(t)+'</span>';}).join('')+'</div>':'')+
  '<div class="skill-foot mono">命中 '+sk.hit_count+' 次'+(sk.last_hit_at?' · 最近 '+relTime(sk.last_hit_at):'')+' · v'+esc(sk.version||'1')+
  '<button class="btn btn-ghost btn-sm" style="margin-left:auto" data-act="skill-edit" data-arg="'+sk.id+'">'+I.edit+' 编辑</button></div></div>';
}
function aiSkills(){
  var list=S.data.skills||[];
  return '<div class="skill-grid">'+(list.map(skillCard).join('')||emptyHTML('暂无技能 · 学习提案发布后自动入库'))+'</div>';
}
function diffPanes(cur,prop){
  var a=String(cur||'（空）').split('\n'),b=String(prop||'（空）').split('\n'),n=Math.max(a.length,b.length),rows='';
  for(var i=0;i<n;i++){
    var same=a[i]===b[i];
    rows+='<div class="diff-row'+(same?'':' chg')+'"><span class="diff-l mono">'+(i+1)+'</span><span class="diff-a'+(same?'':' del')+'">'+esc(a[i]!=null?a[i]:'')+'</span><span class="diff-b'+(same?'':' add')+'">'+esc(b[i]!=null?b[i]:'')+'</span></div>';
  }
  return '<div class="diff-pane">'+rows+'</div>';
}
function propCard(p){
  var st=PSTAT[p.status]||PSTAT.pending_review,open=S.ui.openProp===p.id;
  return '<div class="prop reveal"><div class="prop-head" data-act="toggle-prop" data-arg="'+p.id+'">'+
  '<span class="chip chip-violet">'+esc(PTYP[p.proposal_type]||p.proposal_type)+'</span><b>'+esc(p.title)+'</b>'+
  '<span class="chip '+st[1]+'" style="margin-left:auto">'+st[0]+'</span><span class="chev'+(open?' open':'')+'">'+I.chev+'</span></div>'+
  (open?'<div class="prop-body"><p class="prop-why"><b>依据：</b>'+esc(p.rationale||'—')+'</p>'+
  (p.evidence&&p.evidence.length?'<div class="prop-ev">'+p.evidence.slice(0,3).map(function(e){return '<span class="chip">'+esc(typeof e==='string'?e:JSON.stringify(e)).slice(0,40)+'</span>';}).join('')+'</div>':'')+
  diffPanes(p.current_content,p.proposed_content)+
  '<div class="prop-acts">'+
  (p.status==='pending_review'?
   '<button class="btn btn-primary btn-sm" data-act="prop-approve" data-arg="'+p.id+'">'+I.check+' 批准</button>'+
   '<button class="btn btn-danger-ghost btn-sm" data-act="prop-reject" data-arg="'+p.id+'">'+I.x+' 打回</button>':'')+
  (p.status==='approved'?'<button class="btn btn-primary btn-sm" data-act="prop-publish" data-arg="'+p.id+'">'+I.zap+' 发布生效</button>':'')+
  (p.status==='published'?'<span class="chip chip-green">'+I.check+' 已发布'+(p.published_at?' · '+fmtISO(p.published_at):'')+'</span>':'')+
  (p.review_note?'<span class="chip">审核备注：'+esc(p.review_note)+'</span>':'')+
  '</div></div>':'')+'</div>';
}
function aiProps(){
  var f=S.ui.propFilter,list=(S.data.props||[]);
  var chips=[['pending_review','待审核'],['approved','已批准'],['published','已发布'],['rejected','已打回']];
  return '<div class="ftabs" style="padding-left:0">'+chips.map(function(c){
    var n=list.filter(function(p){return p.status===c[0];}).length;
    return '<span class="ftab'+(f===c[0]?' active':'')+'" data-act="prop-filter" data-arg="'+c[0]+'">'+c[1]+'<i>'+n+'</i></span>';}).join('')+'</div>'+
  '<div class="prop-list">'+(list.filter(function(p){return p.status===f;}).map(propCard).join('')||emptyHTML('该状态下暂无提案'))+'</div>'+
  '<div class="callout"><div class="co-t">'+I.shield+' 发布安全</div>学习提案仅产出建议（proposal_only），批准 ≠ 生效；发布需二次确认，auto_publish 被服务端永久禁用，任何提案都可回滚。</div>';
}
var MEMT={shop_sop:'店铺 SOP',buyer_profile:'买家画像',env_fact:'环境事实'};
function aiMems(){
  var f=S.ui.memType,list=(S.data.mems||[]).filter(function(m){return f==='all'||m.memory_type===f;});
  var chips=[['all','全部'],['shop_sop','店铺 SOP'],['buyer_profile','买家画像'],['env_fact','环境事实']];
  return '<div class="ftabs" style="padding-left:0">'+chips.map(function(c){
    var n=c[0]==='all'?S.data.mems.length:(S.data.mems||[]).filter(function(m){return m.memory_type===c[0];}).length;
    return '<span class="ftab'+(f===c[0]?' active':'')+'" data-act="mem-filter" data-arg="'+c[0]+'">'+c[1]+'<i>'+n+'</i></span>';}).join('')+'</div>'+
  '<div class="panel reveal"><div>'+(list.map(function(m){
    return '<div class="mem-row"><div class="mem-body"><div class="mem-title">'+esc(m.title||'（无标题）')+' <span class="chip chip-violet">'+esc(MEMT[m.memory_type]||m.memory_type)+'</span>'+
    (!m.enabled?'<span class="chip">已停用</span>':'')+'</div><p>'+esc(String(m.content||'').slice(0,120))+(String(m.content||'').length>120?'…':'')+'</p>'+
    '<div class="mem-meta mono">命中 '+m.hit_count+' 次 · 来源 '+esc(m.source||'—')+' · '+relTime(m.updated_at||m.created_at)+'</div></div>'+
    '<label class="switch"><input type="checkbox" data-mem="'+m.id+'"'+(m.enabled?' checked':'')+'><span></span></label></div>';
  }).join('')||emptyHTML('暂无记忆'))+'</div></div>';
}
function aiConfig(){
  var c=S.data.agentCfg;
  if(!c)return emptyHTML('加载配置中…');
  var h=c.hermes||{};
  return '<div class="set-cols">'+
  '<div class="panel reveal"><div class="panel-head"><h3>推理后端</h3><span class="chip chip-violet">'+esc(c.backend==='hermes'?'Hermes 远端':'内置规则 + LLM')+'</span></div>'+
  '<div class="set-row"><div class="set-lab"><b>Agent 后端</b><span>builtin 使用本机规则链；hermes 走远端推理服务</span></div>'+
  '<div class="set-ctl"><span class="chip">'+esc(c.backend||'builtin')+'</span><button class="btn btn-sm" data-act="goto" data-arg="settings">前往设置</button></div></div>'+
  '<div class="set-row"><div class="set-lab"><b>Hermes 端点</b><span>远端推理服务地址与模型</span></div>'+
  '<div class="set-ctl mono" style="font-size:11px">'+esc(h.endpoint||'未配置')+'</div></div>'+
  '<div class="set-row"><div class="set-lab"><b>连通性</b><span>调用 /api/agent/hermes/health 探测</span></div>'+
  '<div class="set-ctl"><button class="btn btn-sm" data-act="hermes-health">'+I.link+' 健康检查</button><span id="hermes-st"></span></div></div></div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>学习与安全锁</h3><span class="chip">服务端强制</span></div>'+
  '<div class="set-row"><div class="set-lab"><b>学习捕捉</b><span>人工修正 → 反馈 → 学习提案</span></div>'+
  '<div class="set-ctl"><label class="switch"><input type="checkbox" data-learn="1"'+((c.learning||{}).enabled?' checked':'')+'><span></span></label></div></div>'+
  '<div class="set-row"><div class="set-lab"><b>仅提案模式</b><span>学习结果永远先进提案，人工审核后才可发布</span></div>'+
  '<div class="set-ctl"><span class="chip chip-green">'+I.lock+' 锁定开启</span></div></div>'+
  '<div class="set-row"><div class="set-lab"><b>自动发布</b><span>auto_publish 恒为 false，不可开启</span></div>'+
  '<div class="set-ctl"><span class="chip chip-green">'+I.lock+' 永久禁用</span></div></div>'+
  '<div class="set-row"><div class="set-lab"><b>生产写操作</b><span>平台官方提交需人工二次确认</span></div>'+
  '<div class="set-ctl"><span class="chip chip-green">'+I.shield+' 需审核</span></div></div></div></div>';
}
function vAI(){
  var tabs=[['skills','技能库'],['props','学习提案'],['mems','记忆'],['config','运行配置']];
  var nP=(S.data.props||[]).filter(function(p){return p.status==='pending_review';}).length;
  return pageHead('技能学习中心','技能热更新 · 学习提案 PR-Diff 审核 · 记忆沉淀 — 发布链路全程人工把关',
  '<span class="chip chip-violet">'+I.brain+' proposal_only 模式</span>')+
  '<div class="tabs">'+tabs.map(function(t){return '<span class="tab'+(S.ui.aiTab===t[0]?' active':'')+'" data-act="ai-tab" data-arg="'+t[0]+'">'+t[1]+(t[0]==='props'&&nP?'<span class="tbadge">'+nP+'</span>':'')+'</span>';}).join('')+'</div>'+
  '<div id="ai-body">'+(S.ui.aiTab==='skills'?aiSkills():S.ui.aiTab==='props'?aiProps():S.ui.aiTab==='mems'?aiMems():aiConfig())+'</div>';
}
function rerenderAI(){if(S.route==='ai'){$('#view').innerHTML=vAI();}}
function mountAI(){
  setPoll('skills','/agent/skills',60,function(d){if(d){S.data.skills=d.items;rerenderAI();}});
  setPoll('props','/agent/learning/proposals',30,function(d){if(d){S.data.props=d.items;rerenderAI();updateBadges();}});
  api('/agent/memories?limit=100').then(function(d){S.data.mems=d.items;rerenderAI();}).catch(function(){});
  api('/agent/config').then(function(d){S.data.agentCfg=d;rerenderAI();}).catch(function(){});
}
Acts['ai-tab']=function(el){S.ui.aiTab=el.getAttribute('data-arg');rerenderAI();};
Acts['toggle-prop']=function(el){var id=el.getAttribute('data-arg');S.ui.openProp=S.ui.openProp===id?null:id;rerenderAI();};
Acts['prop-filter']=function(el){S.ui.propFilter=el.getAttribute('data-arg');rerenderAI();};
Acts['mem-filter']=function(el){S.ui.memType=el.getAttribute('data-arg');rerenderAI();};
function propById(id){return (S.data.props||[]).filter(function(p){return String(p.id)===String(id);})[0];}
Acts['prop-approve']=function(el){
  var p=propById(el.getAttribute('data-arg'));if(!p)return;
  openDialog('批准提案 · '+p.title,fieldHTML('审核备注（可选）','note','maxlength="200"'),'批准',function(form){
    return apiPost('/agent/learning/proposals/'+p.id+'/approve',{note:fdVal(form,'note')}).then(function(){
      toast('已批准 · 仍需手动发布生效','check');
      api('/agent/learning/proposals').then(function(d){S.data.props=d.items;rerenderAI();updateBadges();});
    });
  });
};
Acts['prop-reject']=function(el){
  var p=propById(el.getAttribute('data-arg'));if(!p)return;
  openDialog('打回提案 · '+p.title,fieldHTML('打回原因','note','maxlength="200" placeholder="AI 将在后续会话继续观察该类问题"'),'打回',function(form){
    return apiPost('/agent/learning/proposals/'+p.id+'/reject',{note:fdVal(form,'note')}).then(function(){
      toast('已打回 '+p.id,'x');
      api('/agent/learning/proposals').then(function(d){S.data.props=d.items;rerenderAI();updateBadges();});
    });
  });
};
Acts['prop-publish']=function(el){
  var p=propById(el.getAttribute('data-arg'));if(!p)return;
  confirmDlg('发布提案 · '+p.title,'发布后立即对线上回复生效（'+(PTYP[p.proposal_type]||p.proposal_type)+'），可随时回滚。确认发布？','发布生效',function(){
    return apiPost('/agent/learning/proposals/'+p.id+'/publish',{}).then(function(){
      toast('已发布并热更新，技能库 / 提示词已生效','zap');
      api('/agent/learning/proposals').then(function(d){S.data.props=d.items;rerenderAI();updateBadges();});
    });
  });
};
Acts['skill-edit']=function(el){
  var sk=(S.data.skills||[]).filter(function(x){return String(x.id)===String(el.getAttribute('data-arg'));})[0];
  if(!sk)return;
  openDialog('编辑技能 · '+sk.name,
  fieldHTML('名称','name','value="'+esc(sk.name)+'" required maxlength="80"')+
  '<label class="f-field"><span>技能内容（知识 / 话术 / 规则）</span><textarea class="f-input f-ta" name="content" rows="8" required>'+esc(sk.content||'')+'</textarea></label>'+
  selectHTML('风险等级','risk',[['low','low · 可直接采用'],['medium','medium · 需人工确认'],['high','high · 强制审核']],sk.risk_level||'low'),
  '保存',function(form){
    return apiPatch('/agent/skills/'+sk.id,{name:fdVal(form,'name'),content:form.elements.content.value,risk_level:fdVal(form,'risk')}).then(function(){
      toast('技能已更新并热生效','check');
      api('/agent/skills').then(function(d){S.data.skills=d.items;rerenderAI();});
    });
  });
};
Acts['hermes-health']=function(){
  var st=$('#hermes-st');st.innerHTML='<span class="chip">检测中…</span>';
  apiPost('/agent/hermes/health',{}).then(function(r){
    st.innerHTML=r.ok?'<span class="chip chip-green">正常 · '+esc(r.model||'')+'</span>':'<span class="chip chip-red">异常 · '+esc(r.error||'')+'</span>';
  }).catch(function(e){st.innerHTML='<span class="chip chip-red">'+esc(e.detail||'失败')+'</span>';});
};
function propBadge(){return (S.data.props||[]).filter(function(p){return p.status==='pending_review';}).length;}
ROUTES.ai={name:'技能学习中心',perm:'settings.manage',cls:'',render:vAI,mount:mountAI};

/* ================= 知识库 =================
   三类知识：cs 客服知识 / platform 平台规则 / product 商品知识
   - product：按店铺从拼多多商品库同步（POST /knowledge/products/sync），运行时按 goods_id 命中
   - cs / platform：Obsidian 双向同步的 Markdown 文档，可在线编辑
   交互：左侧列表（可搜索）→ 右侧详情；点击整行即可打开（整视图重渲染，避免局部刷新丢状态）
   ============================================= */
var KBT={cs:'客服知识',platform:'平台规则',product:'商品知识'};
var KBSYNC={synced:['已同步','chip-green'],sqlite_cache_pending:['待写入 Vault','chip-amber'],legacy_unmigrated:['待迁移','chip-amber']};
function kbShop(){
  var items=((S.data.shops||{}).items)||[];
  if(S.scope!=='all'){
    return items.filter(function(a){return String(a.shop_id)===String(S.scope);})[0]||{shop_id:S.scope};
  }
  return items[0]||null;
}
function kbQuery(extra){
  var sh=kbShop(); if(!sh)return null;
  return '?shop_id='+encodeURIComponent(sh.shop_id)+(extra?'&'+extra:'');
}
function ensureShops(fn){
  if(S.data.shops){fn();return;}
  api('/shops').then(function(d){S.data.shops=d;fn();})
  .catch(function(e){S.data.kbErr=e;if(S.route==='kb'){$('#view').innerHTML=vKB();}});
}
function kbBanner(d){
  var ss=d.storage_status||{};
  if(d.source==='obsidian')return '<div class="kb-syncbar ok">'+I.sync+' Obsidian 权威主存 · 运行时可用'+(ss.obsidian_available?'':'（Vault 暂不可达，使用 SQLite 运行时副本）')+'</div>';
  return '<div class="kb-syncbar pending">'+I.alert+' 管理模式（降级）· '+(ss.fallback_reason||'Obsidian 未配置')+' — 可在系统设置中开启 Vault 同步</div>';
}
function kbPrice(it){
  if(it.price)return String(it.price);
  if(it.price_min!=null||it.price_max!=null){
    var a=it.price_min!=null?(it.price_min/100):null,b=it.price_max!=null?(it.price_max/100):null;
    if(a!=null&&b!=null&&a!==b)return '¥'+a+' ~ ¥'+b;
    if(a!=null)return '¥'+a;
    if(b!=null)return '¥'+b;
  }
  return '';
}
function kbItems(d){
  var items=(d&&d.items)||[],q=(S.ui.kbQ||'').trim().toLowerCase();
  if(!q)return items;
  return items.filter(function(it){
    return ((it.title||it.goods_name||'')+' '+((it.tags&&it.tags.join)?it.tags.join(' '):(it.tags||''))+' '+(it.goods_id||'')).toLowerCase().indexOf(q)>-1;
  });
}
function kbList(d){
  var items=kbItems(d);
  if(!items.length)return emptyHTML(S.ui.kbQ?'没有匹配「'+S.ui.kbQ+'」的条目':('该分类下暂无'+KBT[S.ui.kbType]));
  if(S.ui.kbType==='product'){
    return '<div class="kb-list">'+items.map(function(it){
      var pr=kbPrice(it),sc=KBSYNC[it.sync_status]||['',''];
      return '<div class="kb-item kb-item-p'+(S.ui.kbSel===String(it.id)?' active':'')+'" data-act="kb-doc" data-arg="'+esc(it.id)+'">'+
      (it.thumb_url?'<img class="kb-thumb" src="'+esc(it.thumb_url)+'" alt="" loading="lazy" onerror="this.style.visibility=\'hidden\'">':'<div class="kb-thumb kb-thumb-ph">'+I.pkg+'</div>')+
      '<div class="kb-item-b"><div class="kb-item-t">'+esc(it.title||it.goods_name||'（未命名商品）')+'</div>'+
      '<div class="kb-item-m mono">'+(pr?'<b class="kb-price">'+esc(pr)+'</b> · ':'')+(it.sold_quantity!=null?'已售 '+it.sold_quantity+' · ':'')+'#'+esc(it.goods_id||'—')+'</div>'+
      (sc[0]?'<div style="margin-top:5px"><span class="chip '+sc[1]+'">'+sc[0]+'</span></div>':'')+'</div></div>';
    }).join('')+'</div>';
  }
  return '<div class="kb-list">'+items.map(function(it){
    return '<div class="kb-item'+(S.ui.kbSel===String(it.id)?' active':'')+'" data-act="kb-doc" data-arg="'+esc(it.id)+'">'+I.file+
    '<div class="kb-item-b"><div class="kb-item-t">'+esc(it.title||'（无标题）')+'</div>'+
    '<div class="kb-item-m mono">'+(it.enabled?'':'已停用 · ')+(it.scope==='global'?'全局 · ':'')+relTime(it.updated_at||it.created_at)+'</div></div></div>';
  }).join('')+'</div>';
}
function kbProductDetail(it){
  var w=can('knowledge.write'),pr=kbPrice(it),sc=KBSYNC[it.sync_status]||['',''];
  var stats=[['价格',pr||'—'],['已售',it.sold_quantity!=null?String(it.sold_quantity):'—'],['商品 ID',it.goods_id||'—']];
  return '<div class="kb-detail reveal">'+
  '<div class="kb-pd-top">'+
  (it.thumb_url?'<img class="kb-pd-img" src="'+esc(it.thumb_url)+'" alt="" onerror="this.style.visibility=\'hidden\'">':'<div class="kb-pd-img kb-pd-img-ph">'+I.pkg+'</div>')+
  '<div class="kb-pd-id"><h3>'+esc(it.title||it.goods_name||'（未命名商品）')+'</h3>'+
  '<div class="kb-pd-chips">'+(sc[0]?'<span class="chip '+sc[1]+'">'+sc[0]+'</span>':'')+
  '<span class="chip '+(it.runtime_usable?'chip-green':'')+'">'+(it.runtime_usable?'运行时可用':'仅管理可见')+'</span>'+
  '<span class="chip mono">goods #'+esc(it.goods_id||'—')+'</span></div></div>'+
  (w?'<button class="btn btn-primary btn-sm" style="margin-left:auto" data-act="kb-save" data-arg="'+esc(it.id)+'">'+I.check+' 保存知识</button>':'')+'</div>'+
  '<div class="kb-pd-stats">'+stats.map(function(s){return '<div class="kb-stat"><span>'+s[0]+'</span><b>'+esc(s[1])+'</b></div>';}).join('')+'</div>'+
  (it.specifications?'<div class="kb-sec"><div class="kb-sec-t">规格参数</div><pre class="kb-spec">'+esc(it.specifications)+'</pre></div>':'')+
  '<div class="kb-sec"><div class="kb-sec-t">商品知识正文 <span class="mono">（AI 自动回复引用 · 可编辑）</span></div>'+
  '<textarea class="kb-ed-body" id="kb-content" style="min-height:280px"'+(w?'':' readonly')+'>'+esc(it.content||it.extracted_content||'')+'</textarea></div>'+
  '<div class="kb-ed-foot"><span class="mono">tags：'+esc((it.tags&&it.tags.join)?it.tags.join(', '):(it.tags||'—'))+'</span>'+
  '<span class="mono" style="margin-left:auto">更新 '+relTime(it.updated_at||it.created_at)+(it.obsidian_id?' · obsidian:'+String(it.obsidian_id).slice(0,8):'')+'</span>'+
  (w?'<button class="btn btn-primary btn-sm" style="margin-left:12px" data-act="kb-save" data-arg="'+esc(it.id)+'">'+I.check+' 保存知识</button>':'')+'</div></div>';
}
function kbDocDetail(it){
  var w=can('knowledge.write');
  return '<div class="kb-detail kb-editor reveal">'+
  '<div class="kb-ed-head"><input class="kb-ed-title" id="kb-title" value="'+esc(it.title||'')+'"'+(w?'':' readonly')+'>'+
  '<div style="display:flex;gap:8px;align-items:center">'+
  '<span class="chip '+(it.enabled?'chip-green':'')+'">'+(it.enabled?'已启用':'已停用')+'</span>'+
  (it.scope==='global'?'<span class="chip chip-violet">全局共享</span>':'')+
  (w?'<label class="switch" title="启用 / 停用"><input type="checkbox" id="kb-enabled"'+(it.enabled?' checked':'')+'><span></span></label>'+
  '<button class="btn btn-danger-ghost btn-sm" data-act="kb-del" data-arg="'+esc(it.id)+'">删除</button>'+
  '<button class="btn btn-primary btn-sm" data-act="kb-save" data-arg="'+esc(it.id)+'">'+I.check+' 保存</button>':'')+'</div></div>'+
  '<textarea class="kb-ed-body" id="kb-content"'+(w?'':' readonly')+'>'+esc(it.content||'')+'</textarea>'+
  '<div class="kb-ed-foot"><span class="mono">tags：'+esc((it.tags&&it.tags.join)?it.tags.join(', '):(it.tags||'—'))+'</span>'+
  '<span class="mono" style="margin-left:auto">更新 '+relTime(it.updated_at||it.created_at)+(it.obsidian_id?' · obsidian:'+String(it.obsidian_id).slice(0,8):'')+'</span>'+
  (w?'<button class="btn btn-primary btn-sm" style="margin-left:12px" data-act="kb-save" data-arg="'+esc(it.id)+'">'+I.check+' 保存</button>':'')+'</div></div>';
}
function kbMain(d){
  var it=((d&&d.items)||[]).filter(function(x){return String(x.id)===String(S.ui.kbSel);})[0];
  if(!it)return '<div class="kb-empty-main">'+emptyHTML('从左侧选择一篇文档')+'</div>';
  return S.ui.kbType==='product'?kbProductDetail(it):kbDocDetail(it);
}
function kbActions(){
  var w=can('knowledge.write');if(!w)return '';
  if(S.ui.kbType==='product')return '<button class="btn btn-primary btn-sm" data-act="kb-sync-pdd">'+I.sync+' 同步拼多多商品</button>';
  return '<div style="display:flex;gap:8px">'+
  '<button class="btn btn-sm" data-act="kb-scan">'+I.sync+' 扫描 Obsidian</button>'+
  '<button class="btn btn-primary btn-sm" data-act="kb-new">+ 新建文档</button></div>';
}
function vKB(){
  var sh=kbShop();
  if(!sh)return pageHead('知识库','Obsidian 为权威主存 · SQLite 运行时副本 — 双向同步，降级可用','')+
  emptyHTML('知识库按店铺维度管理 — 请先在「店铺与账号」接入店铺');
  var d=S.data.kb;
  var note=(S.scope==='all'&&d)?'<div class="kpi-note" style="margin:-2px 0 10px">知识库按店铺维度管理 · 当前显示：<b>'+esc(sh.shop_name||sh.shop_id)+'</b> — 如需管理其他店铺，请在顶部店铺选择器中切换</div>':'';
  var head=pageHead('知识库','Obsidian 为权威主存 · SQLite 运行时副本 — 双向同步，降级可用',kbActions())+
  '<div class="tabs">'+Object.keys(KBT).map(function(t){
    return '<span class="tab'+(S.ui.kbType===t?' active':'')+'" data-act="kb-type" data-arg="'+t+'">'+KBT[t]+'</span>';}).join('')+'</div>';
  if(!d)return head+errHTML(S.data.kbErr,'kb-reload');
  return head+kbBanner(d)+note+
  '<div class="kb-wrap"><div class="kb-tree">'+
  '<div class="kb-search"><input id="kb-q" placeholder="搜索'+KBT[S.ui.kbType]+'…" value="'+esc(S.ui.kbQ||'')+'"></div>'+
  '<div class="kb-list-scroll">'+kbList(d)+'</div></div>'+
  '<div class="kb-main">'+kbMain(d)+'</div></div>';
}
function kbLoad(){
  ensureShops(function(){
    var q=kbQuery('knowledge_type='+S.ui.kbType+'&include_disabled=true');
    if(!q){S.data.kb=null;S.data.kbErr=null;if(S.route==='kb'){$('#view').innerHTML=vKB();}return;}
    api('/knowledge'+q).then(function(d){
      S.data.kb=d;S.data.kbErr=null;
      if(S.data.kb&&!(d.items||[]).some(function(x){return String(x.id)===String(S.ui.kbSel);}))S.ui.kbSel=(d.items[0]||{}).id||null;
      if(S.route==='kb'){$('#view').innerHTML=vKB();}
    }).catch(function(e){S.data.kbErr=e;if(S.route==='kb')$('#view').innerHTML=vKB();});
  });
}
function mountKB(){
  ensureShops(function(){
    var q=kbQuery('knowledge_type='+S.ui.kbType+'&include_disabled=true');
    if(!q){clearPoll('kb');S.data.kb=null;S.data.kbErr=null;if(S.route==='kb'){$('#view').innerHTML=vKB();}return;}
    setPoll('kb','/knowledge'+q,45,function(d){if(d){S.data.kb=d;S.data.kbErr=null;if(S.route==='kb'){$('#view').innerHTML=vKB();}}});
  });
}
Acts['kb-type']=function(el){S.ui.kbType=el.getAttribute('data-arg');S.ui.kbSel=null;S.ui.kbQ='';mountKB();};
Acts['kb-doc']=function(el){S.ui.kbSel=el.getAttribute('data-arg');if(S.route==='kb'){$('#view').innerHTML=vKB();}};
Acts['kb-reload']=function(){mountKB();};
Acts['kb-save']=function(el){
  var id=el.getAttribute('data-arg');
  var q=kbQuery('knowledge_type='+S.ui.kbType);
  if(!q){toast('请先接入店铺','alert','warn');return;}
  var body={content:$('#kb-content')?$('#kb-content').value:''};
  if(S.ui.kbType!=='product'){
    body.title=$('#kb-title')?$('#kb-title').value:'';
    body.enabled=$('#kb-enabled')?$('#kb-enabled').checked:true;
  }
  apiPatch('/knowledge/'+encodeURIComponent(id)+q,body).then(function(){
    toast('已保存 · 增量同步至 Obsidian Vault','sync');kbLoad();
  }).catch(function(e){toastErr(e,'保存失败');});
};
Acts['kb-del']=function(el){
  var id=el.getAttribute('data-arg');
  var q=kbQuery('knowledge_type='+S.ui.kbType);
  if(!q){toast('请先接入店铺','alert','warn');return;}
  confirmDlg('删除文档','删除后不可恢复（Obsidian 端文件保留，仅解除绑定）。确认删除？','删除',function(){
    return apiDel('/knowledge/'+encodeURIComponent(id)+q).then(function(){
      toast('文档已删除','x');S.ui.kbSel=null;kbLoad();
    });
  },true);
};
Acts['kb-new']=function(){
  var sh=kbShop();
  if(!sh){toast('请先接入店铺','alert','warn');return;}
  openDialog('新建'+KBT[S.ui.kbType],
  fieldHTML('标题','title','required maxlength="120" placeholder="例如：餐椅承重与安装 FAQ"')+
  '<label class="f-field"><span>内容</span><textarea class="f-input f-ta" name="content" rows="8" required placeholder="支持 Markdown"></textarea></label>'+
  fieldHTML('标签（逗号分隔）','tags','placeholder="售后, 物流"'),
  '创建',function(form){
    return apiPost('/knowledge',{shop_id:String(sh.shop_id),knowledge_type:S.ui.kbType,title:fdVal(form,'title'),
    content:form.elements.content.value,tags:fdVal(form,'tags')?fdVal(form,'tags').split(/[,，]/).map(function(t){return t.trim();}):[],enabled:true,scope:S.scope==='all'?'global':'shop'}).then(function(){
      toast('文档已创建并写入 Vault','check');kbLoad();
    });
  });
};
Acts['kb-scan']=function(el){
  el.disabled=true;el.textContent='扫描中…';
  apiPost('/knowledge/scan',{}).then(function(r){
    toast('Obsidian 扫描完成 · 同步 '+(r.notes!=null?r.notes:'若干')+' 篇笔记','sync');kbLoad();
  }).catch(function(e){toastErr(e,'扫描失败');}).finally(function(){el.disabled=false;el.innerHTML=I.sync+' 扫描 Obsidian';});
};
Acts['kb-sync-pdd']=function(el){
  var sh=kbShop();
  if(!sh){toast('请先接入店铺','alert','warn');return;}
  el.disabled=true;var old=el.innerHTML;el.innerHTML=I.sync+' 同步中…（首次约 1-2 分钟）';
  apiPost('/knowledge/products/sync',{shop_id:String(sh.shop_id),full_sync:false}).then(function(r){
    toast('商品同步完成 · 成功 '+(r.success!=null?r.success:(r.fetched||0))+' 件，失败 '+(r.failed||0)+' 件','check');
    kbLoad();
  }).catch(function(e){toastErr(e,'商品同步失败');})
  .finally(function(){el.disabled=false;el.innerHTML=old;});
};
ROUTES.kb={name:'知识库',perm:'knowledge.read',cls:'view--flush',render:vKB,mount:mountKB};
