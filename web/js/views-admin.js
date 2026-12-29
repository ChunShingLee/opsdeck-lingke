/* ============================================================
   OpsDeck · views-admin.js — 系统设置 / 团队与权限 / 操作审计
   数据源：/api/settings · /api/users · /api/audit · /api/shops
   说明：PATCH /api/settings 为扁平字段；密钥类只回显 *_configured
   ============================================================ */
'use strict';

/* ================= 系统设置 ================= */
function setRow(label,desc,ctl){
  return '<div class="set-row"><div class="set-lab"><b>'+label+'</b><span>'+desc+'</span></div><div class="set-ctl">'+ctl+'</div></div>';
}
function tIn(p,v,w,ph,mono){return '<input class="set-input'+(mono?' mono':'')+'" data-p="'+p+'" value="'+esc(v!=null?v:'')+'"'+(w?' style="width:'+w+'"':'')+' placeholder="'+esc(ph||'')+'">';}
function tTg(p,on){return '<label class="switch"><input type="checkbox" data-p="'+p+'" data-kind="tg"'+(on?' checked':'')+'><span></span></label>';}
function tSel(p,opts,v){return '<select class="set-input" data-p="'+p+'">'+opts.map(function(o){var val=Array.isArray(o)?o[0]:o,txt=Array.isArray(o)?o[1]:o;return '<option value="'+esc(val)+'"'+(String(val)===String(v)?' selected':'')+'>'+esc(txt)+'</option>';}).join('')+'</select>';}
function vSettings(){
  var c=S.data.settings;
  if(!c)return errHTML(S.data.settingsErr,'refresh-settings');
  var ll=c.llm||{},ag=c.agent||{},pr=c.prompt||{},le=c.learning||{},ob=c.obsidian||{},au=c.automation||{},rp=c.reports||{},nt=c.notifications||{},ir=c.instant_reply||{},at=c.auto_triage||{};
  return pageHead('系统设置','LLM 推理 · Agent 后端 · 自动化调度 · 通知渠道 · 知识存储 — 保存即热生效',
  '<button class="btn btn-primary btn-sm" data-act="save-settings">'+I.check+' 保存设置</button>')+
  '<div class="set-cols">'+
  '<div class="panel reveal"><div class="panel-head"><h3>LLM 推理</h3><span class="chip chip-violet">'+esc(ll.model_name||'未配置')+'</span></div>'+
  setRow('模型名称','客服对话与建议草稿所用模型',tIn('llm_model_name',ll.model_name,'200px','例如 doubao-pro-32k',true))+
  setRow('API Base','OpenAI 兼容端点地址',tIn('llm_api_base',ll.api_base,'200px','https://…',true))+
  setRow('API Key','已配置则留空保持不变',tIn('llm_api_key','','200px',ll.api_key_configured?'●●●●●● 已配置':'sk-…',true))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>Agent 后端</h3><span class="chip">'+esc(ag.backend==='hermes'?'Hermes 远端':'内置')+'</span></div>'+
  setRow('推理后端','builtin 本机规则链 / hermes 远端服务',tSel('agent_backend',[['builtin','builtin · 内置'],['hermes','hermes · 远端']],ag.backend))+
  setRow('Hermes 端点','远端推理服务地址',tIn('hermes_endpoint',ag.hermes_endpoint,'200px','http://127.0.0.1:8123/v1',true))+
  setRow('Hermes 模型','远端模型标识',tIn('hermes_model',ag.hermes_model,'160px','模型名',true))+
  setRow('Ops 增强','用运营诊断上下文增强推理',tTg('ops_enhance',ag.ops_enhance))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>提示词与人设</h3><span class="chip">全局默认</span></div>'+
  setRow('角色提示词','客服人设与职责边界','<textarea class="set-input f-ta" data-p="prompt_role_prompt" rows="3" style="width:100%">'+esc(pr.role_prompt||'')+'</textarea>')+
  setRow('语气','回复口吻',tIn('prompt_tone',pr.tone,'140px','亲切专业'))+
  setRow('回复风格','长度 / 结构偏好',tIn('prompt_response_style',pr.response_style,'140px','简洁直接'))+
  setRow('语言策略','繁简 / 方言策略',tIn('prompt_language_policy',pr.language_policy,'140px','跟随买家'))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>学习与安全</h3><span class="chip chip-green">'+I.lock+' 服务端强制</span></div>'+
  setRow('学习捕捉','人工修正自动沉淀为学习提案',tTg('learning_enabled',le.enabled))+
  setRow('仅提案模式','学习结果必须人工审核',tSel('',[['锁定开启']],0).replace('data-p=""','disabled'))+
  setRow('自动发布','auto_publish 恒为 false',tSel('',[['永久禁用']],0).replace('data-p=""','disabled'))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>自动化调度</h3><span class="chip">每日</span></div>'+
  setRow('开机自动托管','服务启动后自动拉起全部账号',tTg('auto_start_all',au.auto_start_all))+
  setRow('自动诊断','每日定时体检并生成行动项',tTg('auto_diagnosis_enabled',au.auto_diagnosis_enabled))+
  setRow('诊断时间','HH:MM 24 小时制',tIn('auto_diagnosis_time',au.auto_diagnosis_time,'92px','08:30',true))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>即时回复 · 欢迎语</h3><span class="chip '+(ir.enabled?'chip-green':'')+'">'+(ir.enabled?'已启用':'未启用')+'</span></div>'+
  setRow('启用即时回复','新会话首条消息秒回，满足平台回复时效',tTg('instant_reply_enabled',ir.enabled))+
  setRow('欢迎语','买家首条消息后立即发送的话术','<textarea class="set-input f-ta" data-p="instant_reply_message" rows="2" style="width:100%">'+esc(ir.message||'')+'</textarea>')+
  setRow('触发范围','new_session=从未对话 / every_first=超时重新开聊',tSel('instant_reply_scope',[['new_session','新买家首次咨询'],['every_first','每次超时重新开聊']],ir.scope||'new_session'))+
  setRow('会话间隔（分钟）','超过该时间未互动视为新会话（every_first 生效）',tIn('instant_reply_session_gap_minutes',ir.session_gap_minutes,'80px','60',true))+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>售后自动分诊</h3><span class="chip '+(at.enabled?'chip-green':'')+'">'+(at.enabled?'已启用':'未启用')+'</span></div>'+
  setRow('启用自动分诊','同步后自动判定哪些售后单 AI 可处理并备好话术',tTg('auto_triage_enabled',at.enabled))+
  setRow('退款阈值（元）','超过该金额的售后单需人工处理',tIn('auto_triage_refund_threshold_yuan',at.refund_threshold_yuan,'90px','50',true))+
  setRow('售后原因白名单','命中其一才算 AI 可处理，用中文逗号或换行分隔','<textarea class="set-input f-ta" data-p="auto_triage_after_sales_reasons" data-kind="list" rows="2" style="width:100%">'+esc((at.after_sales_reasons||[]).join('，'))+'</textarea>')+
  setRow('工单类型白名单','留空时工单全部需人工；填写后命中的工单才算可处理','<textarea class="set-input f-ta" data-p="auto_triage_ticket_types" data-kind="list" rows="2" style="width:100%">'+esc((at.ticket_types||[]).join('，'))+'</textarea>')+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>日报与通知</h3><span class="chip '+(nt.feishu_enabled?'chip-green':'')+'">'+(nt.feishu_enabled?'飞书已启用':'飞书未启用')+'</span></div>'+
  setRow('运营日报','每日汇总经营数据并产出日报',tTg('daily_report_enabled',rp.enabled))+
  setRow('日报时间','HH:MM 24 小时制',tIn('daily_report_time',rp.daily_time,'92px','21:00',true))+
  setRow('飞书 Webhook','告警与日报推送至值班群',tIn('feishu_webhook_url',nt.feishu_webhook_url,'','https://open.feishu.cn/…',true))+
  setRow('飞书 Secret','签名校验密钥（可选）',tIn('feishu_secret','','160px',nt.feishu_secret_configured?'●●●●●● 已配置':'留空则不签名',true))+
  setRow('告警推送','P1 以上告警实时推送',tTg('notify_alerts',nt.notify_alerts))+
  setRow('最低告警级别','低于该级别不推送',tSel('alert_min_severity',[['info','info'],['warning','warning'],['error','error'],['critical','critical']],nt.alert_min_severity||'warning'))+
  setRow('连通测试','向 Webhook 发送测试消息','<button class="btn btn-sm" data-act="feishu-test">'+I.send+' 发送测试</button>')+
  '</div>'+
  '<div class="panel reveal"><div class="panel-head"><h3>知识与存储</h3><span class="chip">Obsidian 主存</span></div>'+
  setRow('Obsidian 同步','知识库权威主存，与 SQLite 双向同步',tTg('obsidian_enabled',ob.enabled))+
  setRow('Vault 路径','Obsidian Vault 目录',tIn('obsidian_vault_path',ob.vault_path,'','~/Documents/pdd-ops-kb',true))+
  setRow('知识库根目录','Vault 内笔记根目录',tIn('obsidian_root',ob.root,'140px','pdd-ops',true))+
  '</div></div>'+
  '<div style="margin-top:16px;display:flex;gap:10px;justify-content:flex-end"><button class="btn btn-primary" data-act="save-settings">'+I.check+' 保存设置</button></div>';
}
function mountSettings(){
  api('/settings').then(function(d){S.data.settings=d;S.data.settingsErr=null;if(S.route==='settings')$('#view').innerHTML=vSettings();})
  .catch(function(e){S.data.settingsErr=e;if(S.route==='settings')$('#view').innerHTML=vSettings();});
}
Acts['refresh-settings']=function(){mountSettings();};
Acts['save-settings']=function(){
  var body={};
  document.querySelectorAll('[data-p]').forEach(function(el){
    var p=el.getAttribute('data-p');if(!p||el.disabled)return;
    if(el.getAttribute('data-kind')==='tg'){body[p]=el.checked;}
    else if(el.getAttribute('data-kind')==='list'){
      body[p]=el.value.split(/[,，\n]/).map(function(s){return s.trim();}).filter(Boolean);
    }
    else{body[p]=el.value.trim();}
  });
  apiPatch('/settings',body).then(function(d){
    S.data.settings=d;toast('设置已保存并热生效，无需重启服务','check');
    if(S.route==='settings')$('#view').innerHTML=vSettings();
  }).catch(function(e){toastErr(e,'保存失败');});
};
Acts['feishu-test']=function(el){
  el.disabled=true;el.textContent='发送中…';
  apiPost('/notifications/feishu/test',{}).then(function(r){toast(r.message||'测试消息已发送','send');})
  .catch(function(e){toastErr(e,'发送失败');}).finally(function(){el.disabled=false;el.innerHTML=I.send+' 发送测试';});
};
ROUTES.settings={name:'系统设置',perm:'settings.manage',cls:'',render:vSettings,mount:mountSettings};

/* ================= 团队与权限 ================= */
var ROLES=[['owner','Owner · 全部权限'],['admin','Admin · 管理'],['manager','Manager · 经营'],['agent','Agent · 客服'],['viewer','Viewer · 只读']];
var ROLEC={owner:'chip-red',admin:'chip-violet',manager:'chip-amber',agent:'chip-green',viewer:'chip'};
function userRow(u){
  return '<tr><td><b style="font-weight:700">'+esc(u.display_name||u.username)+'</b><div class="row-sub mono">'+esc(u.username)+'</div></td>'+
  '<td><span class="chip '+ROLEC[u.role]+'">'+esc(u.role)+'</span></td>'+
  '<td>'+(u.active?'<span class="chip chip-green">启用</span>':'<span class="chip chip-red">停用</span>')+'</td>'+
  '<td class="mono" style="font-size:11px">'+(u.role==='owner'?'全部店铺':(u.shop_ids||[]).length+' 家店铺')+'</td>'+
  '<td class="mono" style="font-size:11px">'+fmtISO(u.created_at)+'</td>'+
  '<td style="text-align:right;white-space:nowrap">'+
  '<button class="btn btn-ghost btn-sm row-act" data-act="user-edit" data-arg="'+u.id+'">'+I.edit+' 编辑</button></td></tr>';
}
function vTeam(){
  var list=S.data.users||[];
  return pageHead('团队与权限','RBAC 五级角色 · 店铺维度授权 — 服务端逐请求强制校验，前端仅做展示门控',
  '<button class="btn btn-primary btn-sm" data-act="user-new">+ 新增成员</button>')+
  '<div class="list-stats">'+
  '<div class="ls-card reveal"><b>'+list.length+'</b><span>成员总数</span></div>'+
  '<div class="ls-card g reveal"><b>'+list.filter(function(u){return u.active;}).length+'</b><span>启用中</span></div>'+
  '<div class="ls-card v reveal"><b>'+list.filter(function(u){return u.role==='owner'||u.role==='admin';}).length+'</b><span>管理员</span></div>'+
  '<div class="ls-card a reveal"><b>'+new Set(list.flatMap?list.flatMap(function(u){return u.shop_ids||[];}):[]).size+'</b><span>已授权店铺</span></div></div>'+
  '<div class="tbl-wrap reveal"><table class="tbl"><thead><tr><th>成员</th><th>角色</th><th>状态</th><th>店铺授权</th><th>创建时间</th><th style="text-align:right"></th></tr></thead>'+
  '<tbody>'+(list.map(userRow).join('')||'<tr><td colspan="6">'+emptyHTML('暂无成员')+'</td></tr>')+'</tbody></table></div>'+
  '<div class="callout reveal" style="margin-top:14px"><div class="co-t">'+I.shield+' 角色矩阵</div>owner 拥有全部权限；admin 管理账号与设置；manager 负责经营与售后；agent 仅会话回复与工单处理；viewer 只读。所有操作留痕于「操作审计」。</div>';
}
function mountTeam(){
  api('/users?limit=100').then(function(d){S.data.users=d.items;if(S.route==='team')$('#view').innerHTML=vTeam();}).catch(function(e){S.data.usersErr=e;});
  if(!S.data.shops)loadScope();
}
function userForm(u){
  var shops=(S.data.shops&&S.data.shops.items)||[];
  return fieldHTML('显示名称','display_name','value="'+esc(u?u.display_name||u.username:'')+'" maxlength="80"')+
  (!u?fieldHTML('用户名','username','required minlength="3" maxlength="80"'):'')+
  fieldHTML('密码','password','type="password" minlength="8" maxlength="128" placeholder="'+(u?'留空则不修改':'至少 8 位')+'"')+
  selectHTML('角色','role',ROLES,u?u.role:'agent')+
  '<div class="f-field"><span>店铺授权（owner 自动全部）</span><div class="shop-picks">'+
  shops.map(function(s){var on=u&&u.role!=='owner'&&(u.shop_ids||[]).indexOf(s.shop_id)>-1;
    return '<label class="shop-pick"><input type="checkbox" name="shop_ids" value="'+esc(s.shop_id)+'"'+(on?' checked':'')+'><span>'+esc(s.shop_name||s.username)+'</span></label>';}).join('')+
  '</div></div>';
}
function userBody(form){
  var b={display_name:fdVal(form,'display_name'),role:fdVal(form,'role'),
    shop_ids:Array.prototype.slice.call(form.querySelectorAll('input[name="shop_ids"]:checked')).map(function(x){return x.value;})};
  var pw=fdVal(form,'password');if(pw)b.password=pw;
  return b;
}
Acts['user-new']=function(){
  openDialog('新增成员',userForm(null),'创建',function(form){
    var b=userBody(form);b.username=fdVal(form,'username');
    return apiPost('/users',b).then(function(){toast('成员已创建','check');mountTeam();});
  });
};
Acts['user-edit']=function(el){
  var u=(S.data.users||[]).filter(function(x){return String(x.id)===String(el.getAttribute('data-arg'));})[0];
  if(!u)return;
  openDialog('编辑成员 · '+u.username,userForm(u),'保存',function(form){
    return apiPatch('/users/'+u.id,userBody(form)).then(function(){toast('成员已更新','check');mountTeam();});
  });
};
ROUTES.team={name:'团队与权限',perm:'user.manage',cls:'',render:vTeam,mount:mountTeam};

/* ================= 操作审计 ================= */
function vAudit(){
  if(S.data.auditErr&&!S.data.audit)return errHTML(S.data.auditErr,'refresh-audit');
  var list=S.data.audit||[];
  var q=S.ui.auditQ.toLowerCase();
  var rows=list.filter(function(a){return !q||((a.username+' '+a.action+' '+a.resource_type+' '+(a.detail||'')).toLowerCase().indexOf(q)>-1);});
  return pageHead('操作审计','全量操作留痕 — 登录 / 回复 / 审批 / 设置变更 / 凭据操作',
  '<input class="f-input" style="max-width:240px;padding:7px 12px" id="audit-q" placeholder="搜索用户名 / 动作 / 详情…" value="'+esc(S.ui.auditQ)+'">')+
  '<div class="tbl-wrap reveal"><table class="tbl"><thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>资源</th><th>店铺</th><th>详情</th></tr></thead><tbody>'+
  (rows.map(function(a){
    return '<tr style="cursor:default"><td class="mono" style="font-size:11px">'+fmtISO(a.created_at,true)+'</td>'+
    '<td><b style="font-weight:700">'+esc(a.username||'—')+'</b></td>'+
    '<td><span class="chip chip-violet">'+esc(a.action)+'</span></td>'+
    '<td class="mono" style="font-size:11px">'+esc(a.resource_type||'—')+(a.resource_id?' #'+esc(String(a.resource_id).slice(0,10)):'')+'</td>'+
    '<td class="mono" style="font-size:11px">'+esc(a.shop_id||'—')+'</td>'+
    '<td class="cell-last"><p style="margin:0">'+esc(String(a.detail||'').slice(0,80))+'</p></td></tr>';
  }).join('')||'<tr><td colspan="6">'+emptyHTML('无匹配记录')+'</td></tr>')+'</tbody></table></div>';
}
function mountAudit(){
  setPoll('audit','/audit?limit=200',60,function(d,e){
    if(d){S.data.audit=d.items;S.data.auditErr=null;}else S.data.auditErr=e;
    if(S.route==='audit')$('#view').innerHTML=vAudit();
  });
}
Acts['refresh-audit']=function(){mountAudit();};
ROUTES.audit={name:'操作审计',perm:'audit.read',cls:'',render:vAudit,mount:mountAudit};
