/* ============================================================
   OpsDeck · views-handoff.js — 转人工规则（硬规则关键词 + AI 判断规则）
   加载顺序：core → … → 本文件 → app.js
   后端：/api/handoff/keywords（全局硬规则，与桌面端共用 keywords 表）
         /api/settings PATCH prompt_handoff_rules（AI 判断规则，热生效）
   ============================================================ */
'use strict';

/* ---------- 视图状态 ---------- */
S.ui.handoffTab = 'kw';
S.ui.handoffQ = '';

function handoffRerender(){ if(S.route==='handoff') $('#view').innerHTML = vHandoff(); }

/* ================= A. 硬规则 · 关键词 ================= */

function hoStats(d){
  if(!d) return '';
  var hits = d.recent_hits==null ? '暂无统计' : d.recent_hits;
  return '<div class="kpi-row" style="grid-template-columns:repeat(3,1fr)">'+
    '<div class="kpi"><div class="kpi-label">总规则数</div><div class="kpi-num">'+d.total+'</div><div class="kpi-note">全局生效 · 不区分店铺</div></div>'+
    '<div class="kpi"><div class="kpi-label">当前启用</div><div class="kpi-num">'+d.enabled+'</div><div class="kpi-note">无停用开关 · 全部生效</div></div>'+
    '<div class="kpi"><div class="kpi-label">近 7 天命中转人工</div><div class="kpi-num">'+hits+'</div><div class="kpi-note">消息先于 AI 处理直接转人工</div></div>'+
  '</div>';
}

function hoKwPanel(d){
  var items = (d && d.items) || [];
  var q = S.ui.handoffQ.toLowerCase();
  var shown = q ? items.filter(function(it){ return it.keyword.toLowerCase().indexOf(q)>-1; }) : items;
  var canW = can('settings.manage');
  var rows = shown.map(function(it){
    return '<tr><td class="row-name">'+esc(it.keyword)+'</td>'+
      '<td><span class="chip chip-green">'+I.check+' 生效中</span></td>'+
      '<td class="mono" style="color:var(--faint);font-size:11px">#'+it.id+'</td>'+
      '<td style="text-align:right;white-space:nowrap">'+
        (canW ? '<button class="btn btn-sm btn-ghost" data-act="ho-kw-edit" data-arg="'+it.id+'">'+I.edit+' 编辑</button> '+
                '<button class="btn btn-sm btn-danger-ghost" data-act="ho-kw-del" data-arg="'+it.id+'">'+I.x+' 删除</button>'
              : '<span class="chip">只读</span>')+
      '</td></tr>';
  }).join('');
  var body = !d ? skeleton()
    : d.err ? errHTML(d.err, 'ho-refresh')
    : !shown.length ? '<tr><td colspan="4">'+(q ? '没有匹配「'+esc(S.ui.handoffQ)+'」的关键词' : emptyHTML('暂无关键词，点击"新增关键词"添加'))+'</td></tr>'
    : rows;
  return '<div class="panel reveal"><div class="panel-head"><h3>'+I.zap+' 关键词自动转人工 <span class="chip chip-amber">全局硬规则</span></h3>'+
    '<div style="display:flex;gap:8px;align-items:center">'+
      '<input class="f-input" id="ho-kw-q" placeholder="筛选关键词…" value="'+esc(S.ui.handoffQ)+'" style="width:150px;padding:6px 10px;font-size:12px">'+
      (canW ? '<button class="btn btn-sm" data-act="ho-kw-import">'+I.list+' 批量导入</button> '+
              '<button class="btn btn-sm btn-primary" data-act="ho-kw-add">'+I.send+' 新增关键词</button>' : '')+
    '</div></div>'+
    '<div class="callout warn" style="margin:14px 16px 0"><div class="co-t">'+I.alert+' 硬规则优先于 AI</div>'+
    '买家消息命中任一关键词时，<b>不经过 AI 判断</b>，直接转接人工客服。请避免添加过于宽泛的词（如"的"、"好"），以免误转。</div>'+
    '<div class="tbl-wrap" style="border:none;border-radius:0"><table class="tbl"><thead><tr><th>关键词</th><th>状态</th><th>ID</th><th style="text-align:right">操作</th></tr></thead>'+
    '<tbody>'+body+'</tbody></table></div></div>';
}

/* ================= B. AI 判断规则 ================= */

var HO_SUGGEST = [
  '客户明确要求人工/主管/投诉/曝光/举报 → 立即转人工',
  '退款、退货、仅退款、换货、补偿、价保等拉锯且凭证不清 → 转人工',
  '过敏、受伤、异物、尖锐破损等安全问题 → 先安抚并转人工',
  '平台介入、纠纷单、诉讼、监管、媒体 → 转人工',
  '开票、改地址、大额赔偿 → 转人工',
  '客户反复要求精确承诺（如确切到货时间）且无法确认 → 转人工',
  '异常订单、超时未发货、物流长时间无更新 → 转人工'
];

function hoRuleCard(rule, idx, canW){
  return '<div class="panel reveal" style="padding:13px 16px;display:flex;gap:12px;align-items:flex-start">'+
    '<span class="mono" style="color:var(--faint);font-size:11px;padding-top:2px;flex:none">'+pad(idx+1)+'</span>'+
    '<div style="flex:1;font-size:13px;line-height:1.7">'+esc(rule)+'</div>'+
    (canW ? '<div style="display:flex;gap:5px;flex:none">'+
      '<button class="icon-btn" title="上移" data-act="ho-rule-up" data-arg="'+idx+'"'+(idx===0?' disabled':'')+'><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" style="width:14px;height:14px"><path d="M18 15l-6-6-6 6"/></svg></button>'+
      '<button class="icon-btn" title="下移" data-act="ho-rule-down" data-arg="'+idx+'"'+(idx===hoRules().length-1?' disabled':'')+'><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" style="width:14px;height:14px"><path d="M6 9l6 6 6-6"/></svg></button>'+
      '<button class="icon-btn" title="编辑" data-act="ho-rule-edit" data-arg="'+idx+'">'+I.edit+'</button>'+
      '<button class="icon-btn" title="删除" data-act="ho-rule-del" data-arg="'+idx+'" style="color:var(--red)">'+I.x+'</button>'+
    '</div>' : '')+
  '</div>';
}

function hoRules(){
  var s = S.data.settings;
  return (s && s.prompt && s.prompt.handoff_rules) || [];
}

function hoAiPanel(){
  var s = S.data.settings;
  if(!s) return skeleton();
  if(S.data.settingsErr) return errHTML(S.data.settingsErr, 'ho-refresh');
  var rules = hoRules();
  var canW = can('settings.manage');
  var cards = rules.length
    ? rules.map(function(r,i){ return hoRuleCard(r,i,canW); }).join('<div style="height:8px"></div>')
    : emptyHTML('暂无 AI 判断规则，AI 将仅凭通用能力决定是否转人工');
  var missing = HO_SUGGEST.filter(function(sg){
    return !rules.some(function(r){ return r.indexOf(sg.slice(0,6))>-1; });
  });
  return '<div class="panel reveal"><div class="panel-head"><h3>'+I.brain+' AI 判断规则 <span class="chip chip-violet">保存后热生效</span></h3>'+
    (canW ? '<button class="btn btn-sm btn-primary" data-act="ho-rule-add">'+I.send+' 新增规则</button>' : '')+'</div>'+
    '<div class="callout" style="margin:14px 16px 0"><div class="co-t">'+I.spark+' 业务口径</div>'+
    '普通售前问题（如问发货时间）不要轻易转人工：先查商品知识和商品后台详情，查不到具体时效时按订单页预计发货时间做稳妥回复。<b>只有</b>客户反复要求精确承诺、异常订单/超时/纠纷等必要时才转人工。"未查到"不等于"必须转人工"。</div>'+
    '<div style="padding:14px 16px;display:flex;flex-direction:column">'+cards+'</div>'+
    (canW && missing.length ? '<div style="padding:0 16px 16px"><div style="font-size:11px;font-weight:700;color:var(--muted);margin-bottom:8px">建议补充的规则（点击添加）：</div>'+
      '<div style="display:flex;flex-wrap:wrap;gap:6px">'+missing.map(function(sg){
        return '<button class="btn btn-sm btn-ghost" data-act="ho-rule-suggest" data-arg="'+esc(sg)+'" style="font-size:11px;max-width:340px;overflow:hidden;text-overflow:ellipsis">'+esc(sg.length>28?sg.slice(0,28)+'…':sg)+'</button>';
      }).join('')+'</div></div>' : '')+
  '</div>';
}

/* ================= 主视图 ================= */

function vHandoff(){
  var tab = S.ui.handoffTab;
  return pageHead('转人工规则','硬规则关键词（先于 AI）+ AI 判断规则（prompt 注入）',
    '<button class="btn btn-sm" data-act="ho-refresh">'+I.sync+' 刷新</button>')+
    '<div style="display:flex;gap:8px;margin-bottom:16px">'+
      '<button class="btn btn-sm '+(tab==='kw'?'btn-primary':'btn-ghost')+'" data-act="ho-tab" data-arg="kw">'+I.zap+' 硬规则 · 关键词</button>'+
      '<button class="btn btn-sm '+(tab==='ai'?'btn-primary':'btn-ghost')+'" data-act="ho-tab" data-arg="ai">'+I.brain+' AI 判断规则</button>'+
    '</div>'+
    (tab==='kw' ? hoStats(S.data.handoffKw)+hoKwPanel(S.data.handoffKw) : hoAiPanel());
}

function mountHandoff(){
  api('/handoff/keywords').then(function(d){ S.data.handoffKw=d; S.data.handoffKwErr=null; handoffRerender(); })
    .catch(function(e){ S.data.handoffKw={err:e}; handoffRerender(); });
  api('/settings').then(function(d){ S.data.settings=d; S.data.settingsErr=null; handoffRerender(); })
    .catch(function(e){ S.data.settingsErr=e; handoffRerender(); });
}

/* ================= 动作 ================= */

Acts['ho-tab']=function(el){ S.ui.handoffTab=el.getAttribute('data-arg'); handoffRerender(); var q=$('#ho-kw-q'); if(q)q.focus(); };
Acts['ho-refresh']=function(){ mountHandoff(); };

/* --- 关键词 CRUD --- */
function hoKwById(id){
  var items=(S.data.handoffKw&&S.data.handoffKw.items)||[];
  for(var i=0;i<items.length;i++){ if(String(items[i].id)===String(id))return items[i]; }
  return null;
}

Acts['ho-kw-add']=function(){
  openDialog('新增关键词',
    fieldHTML('关键词','kw','required maxlength="100" placeholder="例如：过敏、投诉12315"','命中后消息不经过 AI，直接转人工。支持子串匹配，请避免过于宽泛的词。'),
    '添加', function(form){
      var kw=fdVal(form,'kw');
      return apiPost('/handoff/keywords',{keyword:kw}).then(function(){
        toast('已添加关键词「'+kw+'」，即时生效','check');
        mountHandoff();
      });
    });
};

Acts['ho-kw-edit']=function(el){
  var it=hoKwById(el.getAttribute('data-arg'));
  if(!it)return;
  openDialog('编辑关键词',
    fieldHTML('关键词','kw','required maxlength="100" value="'+esc(it.keyword)+'"','修改后即时生效，请确认不会影响正常接待。'),
    '保存', function(form){
      var kw=fdVal(form,'kw');
      return apiPatch('/handoff/keywords/'+it.id,{keyword:kw}).then(function(){
        toast('关键词已更新为「'+kw+'」','check');
        mountHandoff();
      });
    });
};

Acts['ho-kw-del']=function(el){
  var it=hoKwById(el.getAttribute('data-arg'));
  if(!it)return;
  confirmDlg('删除关键词','删除「'+it.keyword+'」后，买家消息包含该词将不再自动转人工。确定删除？','删除',function(){
    return apiDel('/handoff/keywords/'+it.id).then(function(){
      toast('已删除关键词「'+it.keyword+'」','check');
      mountHandoff();
    });
  },true);
};

Acts['ho-kw-import']=function(){
  openDialog('批量导入关键词',
    '<label class="f-field"><span>粘贴关键词文本</span>'+
    '<textarea class="f-input" name="txt" rows="7" required placeholder="支持换行、英文逗号、中文逗号分隔，例如：&#10;假货&#10;破损,漏发，少件&#10;虚假宣传"></textarea>'+
    '<small>自动去空格、去重；单次最多 200 个，单个不超过 100 字符。</small></label>',
    '导入', function(form){
      var txt=fdVal(form,'txt');
      return apiPost('/handoff/keywords/import',{text:txt}).then(function(r){
        toast('导入完成：新增 '+r.added+' 个，跳过重复 '+r.skipped_duplicate+' 个','check');
        mountHandoff();
      });
    });
};

/* --- AI 规则编辑（本地草稿 → 一次性 PATCH 保存） --- */
function hoSaveRules(rules){
  return apiPatch('/settings',{prompt_handoff_rules:rules}).then(function(d){
    S.data.settings=d;
    toast('AI 判断规则已保存并热生效','check');
    handoffRerender();
  });
}

Acts['ho-rule-add']=function(){
  openDialog('新增 AI 判断规则',
    '<label class="f-field"><span>规则描述</span>'+
    '<textarea class="f-input" name="rule" rows="3" required maxlength="500" placeholder="例如：客户要求精确承诺到货时间且反复追问 → 转人工"></textarea>'+
    '<small>写清楚触发条件和动作，AI 会按此判断是否转人工。</small></label>',
    '添加', function(form){
      var rule=fdVal(form,'rule');
      var rules=hoRules().concat([rule]);
      return hoSaveRules(rules);
    });
};

Acts['ho-rule-edit']=function(el){
  var idx=+el.getAttribute('data-arg');
  var rules=hoRules();
  var old=rules[idx];
  if(old==null)return;
  openDialog('编辑 AI 判断规则',
    '<label class="f-field"><span>规则描述</span>'+
    '<textarea class="f-input" name="rule" rows="3" required maxlength="500">'+esc(old)+'</textarea></label>',
    '保存', function(form){
      var rule=fdVal(form,'rule');
      var next=rules.slice();
      next[idx]=rule;
      return hoSaveRules(next);
    });
};

Acts['ho-rule-del']=function(el){
  var idx=+el.getAttribute('data-arg');
  var rules=hoRules();
  var old=rules[idx];
  if(old==null)return;
  confirmDlg('删除规则','删除后 AI 将不再按此规则判断转人工：\n「'+old+'」','删除',function(){
    var next=rules.filter(function(_,i){return i!==idx;});
    return hoSaveRules(next);
  },true);
};

Acts['ho-rule-up']=function(el){
  var idx=+el.getAttribute('data-arg');
  var rules=hoRules();
  if(idx<=0)return;
  var next=rules.slice();
  var t=next[idx-1]; next[idx-1]=next[idx]; next[idx]=t;
  hoSaveRules(next);
};

Acts['ho-rule-down']=function(el){
  var idx=+el.getAttribute('data-arg');
  var rules=hoRules();
  if(idx>=rules.length-1)return;
  var next=rules.slice();
  var t=next[idx+1]; next[idx+1]=next[idx]; next[idx]=t;
  hoSaveRules(next);
};

Acts['ho-rule-suggest']=function(el){
  var sg=el.getAttribute('data-arg');
  var rules=hoRules();
  if(rules.indexOf(sg)>-1){ toast('该规则已存在','alert'); return; }
  hoSaveRules(rules.concat([sg]));
};

/* 筛选输入（事件委托在 app.js 的 input 监听里按 id 分发） */
function hoKwFilter(el){
  S.ui.handoffQ=el.value;
  var panel=$('.view .panel');
  /* 轻量重绘列表区，避免输入框失焦 */
  var d=S.data.handoffKw;
  if(!d||d.err)return;
  var wrap=$('#view');
  if(wrap) wrap.innerHTML=vHandoff();
  var q=$('#ho-kw-q');
  if(q){ q.focus(); q.setSelectionRange(q.value.length,q.value.length); }
}

/* ================= 路由注册 ================= */
ROUTES.handoff={name:'转人工规则',perm:'settings.manage',cls:'',render:vHandoff,mount:mountHandoff};
