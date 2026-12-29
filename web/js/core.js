/* ============================================================
   OpsDeck · core.js — API 封装 / 鉴权 / 权限 / 轮询 / 基础 UI
   后端：FastAPI 本机服务 :18765（同源，Bearer Token，RBAC）
   注意：后端无浏览器 WebSocket，实时性由 Poller 轮询提供
   ============================================================ */
'use strict';
function $(s){return document.querySelector(s);}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function pad(n){return String(n).padStart(2,'0');}

/* ---------- 全局状态 ---------- */
var S={
  token:localStorage.getItem('pdd_ops_token')||'',
  me:null, perms:[], scope:'all',
  route:'warroom', theme:localStorage.getItem('pdd_ops_theme')||'dark',
  data:{}, ui:{chatMode:'im', activeConv:null, convFilter:'all', convQ:'', orderFilter:'all', orderQ:'',
       alertFilter:'all', aiTab:'skills', propFilter:'pending_review', memType:'all', kbType:'cs', kbSel:null,
       anaTab:'service', auditQ:'', teamBusy:false, openTicket:null, openProp:null, kbQ:''}
};
document.documentElement.setAttribute('data-theme',S.theme);

/* ---------- 跨脚本扩展点：路由表 / 事件处理器（各 views 脚本追加） ---------- */
var ROUTES={}, Acts={};
function grow(ta){ta.style.height='auto';ta.style.height=Math.min(140,ta.scrollHeight)+'px';}

/* ---------- API 封装（Bearer + 401 自动登出 + detail 归一化） ---------- */
function errDetail(d){
  if(!d)return '请求失败';
  if(typeof d==='string')return d;
  if(Array.isArray(d))return d.map(function(x){return (x.loc?x.loc.slice(1).join('.')+' ':'' )+(x.msg||'');}).join('；');
  if(d.detail)return errDetail(d.detail);
  return JSON.stringify(d);
}
async function api(path,opts){
  opts=opts||{};
  var headers=opts.headers||{};
  if(!(opts.body instanceof FormData))headers['Content-Type']='application/json';
  if(S.token)headers['Authorization']='Bearer '+S.token;
  var res;
  try{res=await fetch('/api'+path,{method:opts.method||'GET',headers:headers,body:opts.body});}
  catch(e){throw {status:0,detail:'无法连接本机服务（FastAPI :18765 未运行？）'};}
  if(res.status===401){
    var body401=null; try{body401=await res.json();}catch(_){}
    // 后端用 401 同时表示「运营台会话失效」和「业务失败」（如拼多多登录/验证失败）。
    // 用 /api/me 复核会话：确实失效才自动登出，否则只抛业务错误，避免误踢用户。
    var sessDead=true;
    if(S.token){
      try{var probe=await fetch('/api/me',{headers:{'Authorization':'Bearer '+S.token}});sessDead=(probe.status===401);}catch(_){}
      if(sessDead)forceLogout('登录状态已失效，请重新登录');
    }
    throw {status:401,detail:sessDead?'未授权':errDetail(body401)};
  }
  var data=null; try{data=await res.json();}catch(_){}
  if(!res.ok)throw {status:res.status,detail:errDetail(data)};
  return data;
}
function apiPost(path,body){return api(path,{method:'POST',body:JSON.stringify(body||{})});}
function apiPatch(path,body){return api(path,{method:'PATCH',body:JSON.stringify(body||{})});}
function apiPut(path,body){return api(path,{method:'PUT',body:JSON.stringify(body||{})});}
function apiDel(path){return api(path,{method:'DELETE'});}

/* ---------- 权限 ---------- */
function can(p){return S.perms.indexOf('*')>-1||S.perms.indexOf(p)>-1;}

/* ---------- 轮询总线（后端无浏览器 WS，视图级轮询 + 全局告警轮询） ---------- */
var POLLS={};
function setPoll(key,path,sec,fn){
  clearPoll(key);
  var busy=false;
  var run=function(){ if(busy)return; busy=true;
    api(path).then(function(d){fn(d,null);}).catch(function(e){if(e.status!==401)fn(null,e);})
    .finally(function(){busy=false;}); };
  run();
  POLLS[key]=setInterval(run,sec*1000);
}
function clearPoll(key){if(POLLS[key]){clearInterval(POLLS[key]);delete POLLS[key];}}
function clearViewPolls(){Object.keys(POLLS).forEach(function(k){if(k.indexOf('g:')!==0)clearPoll(k);});}
function scopeQ(extra){var q=(extra||'');if(S.scope!=='all')q+=(q?'&':'')+'shop_id='+encodeURIComponent(S.scope);return q?'?'+q:'?';}

/* ---------- 格式化 ---------- */
function fmtMoney(cents){if(cents==null||isNaN(cents))return '—';return '¥'+(cents/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});}
function fmtISO(iso,withSec){
  if(!iso)return '—';
  var d=new Date(iso); if(isNaN(d))return iso;
  var s=pad(d.getMonth()+1)+'-'+pad(d.getDate())+' '+pad(d.getHours())+':'+pad(d.getMinutes());
  return withSec?s+':'+pad(d.getSeconds()):s;
}
function fmtDur(ms){var s=Math.round(ms/1000);if(s<60)return s+'s';var m=Math.floor(s/60);if(m<60)return m+'m'+pad(s%60)+'s';return Math.floor(m/60)+'h'+pad(m%60)+'m';}
function relTime(iso){
  if(!iso)return '—';
  var diff=Date.now()-new Date(iso).getTime();
  if(diff<60000)return '刚刚'; if(diff<3600000)return Math.floor(diff/60000)+' 分钟前';
  if(diff<86400000)return Math.floor(diff/3600000)+' 小时前'; return Math.floor(diff/86400000)+' 天前';
}
function deadlineHTML(deadlineAt){
  if(!deadlineAt)return '<span class="chip">无时限</span>';
  var diff=new Date(deadlineAt).getTime()-Date.now();
  var cls=diff<=0?'dl-over':diff<3600000?'dl-soon':'dl-ok';
  return '<span class="dl mono '+cls+'" data-deadline="'+new Date(deadlineAt).getTime()+'">'+I.clock+' '+(diff<=0?'超时 '+fmtDur(-diff):fmtDur(diff))+'</span>';
}

/* ---------- 图标（内联 SVG，无外部依赖） ---------- */
var I={
radar:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/><path d="M12 12l5.5-5.5"/></svg>',
chat:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8 8 0 0 1-8 8H4l2.4-2.9A8 8 0 1 1 21 12z"/></svg>',
box:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M21 8l-9-5-9 5v8l9 5 9-5V8z"/><path d="M3 8l9 5 9-5M12 13v8"/></svg>',
cpu:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="6" y="6" width="12" height="12" rx="2"/><rect x="10" y="10" width="4" height="4"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/></svg>',
book:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V5a2 2 0 0 1 2-2h14v16H6a2 2 0 0 0-2 2z"/><path d="M4 19a2 2 0 0 0 2 2h14"/></svg>',
alert:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>',
zap:'<svg viewBox="0 0 24 24" fill="currentColor"><path d="M13 2L4.5 13.5H11L9.5 22 19 9.5h-6.5L13 2z"/></svg>',
spark:'<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2l2.1 6.1L20 10l-5.9 1.9L12 18l-2.1-6.1L4 10l5.9-1.9L12 2zM19 14l1.2 3.3L23.5 18.5l-3.3 1.2L19 23l-1.2-3.3-3.3-1.2 3.3-1.2L19 14z"/></svg>',
send:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"/></svg>',
check:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>',
x:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6L6 18M6 6l12 12"/></svg>',
clock:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/></svg>',
user:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5"/></svg>',
users:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-5.5 6.5-5.5s6.5 1.9 6.5 5.5"/><circle cx="17.5" cy="9" r="2.6"/><path d="M17 14.6c2.8.3 4.5 2 4.5 4.9"/></svg>',
pkg:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><rect x="3" y="8" width="18" height="13" rx="2"/><path d="M3 12h18M12 8v13"/></svg>',
git:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><circle cx="18" cy="9" r="2.5"/><path d="M6 8.5v7M8.3 7.2c3.8 1.2 7.2-.7 7.2-.7"/></svg>',
link:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1.5 1.5"/><path d="M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1.5-1.5"/></svg>',
moon:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z"/></svg>',
sun:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
sync:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.6-6.4M21 3v6h-6"/></svg>',
edit:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>',
file:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z"/><path d="M14 2v6h6"/></svg>',
chart:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M3 21h18M7 17V9M12 17V5M17 17v-6"/></svg>',
gear:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3.2"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>',
shield:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 3.5v5.2c0 5-3.4 9.4-8 11.3-4.6-1.9-8-6.3-8-11.3V5.5L12 2z"/><path d="M9 12l2.2 2.2L15.5 9.7"/></svg>',
list:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/></svg>',
eye:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12z"/><circle cx="12" cy="12" r="2.8"/></svg>',
lock:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4.5" y="10.5" width="15" height="10" rx="2"/><path d="M8 10.5V7.8a4 4 0 0 1 8 0v2.7"/></svg>',
out:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>',
brain:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9.5 3.5A3 3 0 0 0 6 6.5c-1.8.4-3 2-3 3.9 0 1.3.6 2.4 1.5 3.2-.9.8-1.5 1.9-1.5 3.2A3.2 3.2 0 0 0 6.2 20c.5 1.2 1.7 2 3.1 2 1.9 0 3.2-1.3 3.2-3.2V6.3a3 3 0 0 0-3-2.8z"/><path d="M14.5 3.5A3 3 0 0 1 18 6.5c1.8.4 3 2 3 3.9 0 1.3-.6 2.4-1.5 3.2.9.8 1.5 1.9 1.5 3.2a3.2 3.2 0 0 1-3.2 3.2c-.5 1.2-1.7 2-3.1 2-1.9 0-3.2-1.3-3.2-3.2V6.3a3 3 0 0 1 3-2.8z"/></svg>',
chev:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>',
copy:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
};

/* ---------- Toast ---------- */
function toast(msg,icon,type){
  var box=$('#toasts'),el=document.createElement('div');
  el.className='toast'+(type?' '+type:'');
  el.innerHTML=(I[icon||'check']||I.check)+'<span>'+esc(msg)+'</span>';
  box.appendChild(el);
  setTimeout(function(){el.classList.add('out');setTimeout(function(){el.remove();},320);},4200);
}
function toastErr(e,prefix){toast((prefix?prefix+'：':'')+((e&&e.detail)||'未知错误'),'alert','err');}

/* ---------- 对话框（表单 / 确认） ---------- */
function closeDialog(){$('#dialog-root').innerHTML='';}
function openDialog(title,bodyHTML,submitLabel,onSubmit,opts){
  opts=opts||{};
  $('#dialog-root').innerHTML=
  '<div class="dlg-mask" data-dlg-close></div><div class="dlg reveal">'+
  '<div class="dlg-head"><h3>'+esc(title)+'</h3><button class="icon-btn" data-dlg-close>'+I.x+'</button></div>'+
  '<form class="dlg-body" id="dlg-form">'+bodyHTML+
  '<div class="dlg-foot"><button type="button" class="btn" data-dlg-close>取消</button>'+
  '<button type="submit" class="btn btn-primary" id="dlg-submit">'+esc(submitLabel||'确定')+'</button></div></form></div>';
  var form=$('#dlg-form');
  form.addEventListener('submit',async function(ev){
    ev.preventDefault();
    var btn=$('#dlg-submit');btn.disabled=true;btn.textContent='处理中…';
    try{var r=await onSubmit(form);if(r!==false)closeDialog();}
    catch(e){toastErr(e);btn.disabled=false;btn.textContent=submitLabel||'确定';}
  });
  var f=form.querySelector('input,select,textarea');if(f)setTimeout(function(){f.focus();},60);
}
function confirmDlg(title,msg,okLabel,onOk,danger){
  $('#dialog-root').innerHTML=
  '<div class="dlg-mask" data-dlg-close></div><div class="dlg dlg-sm reveal">'+
  '<div class="dlg-head"><h3>'+esc(title)+'</h3><button class="icon-btn" data-dlg-close>'+I.x+'</button></div>'+
  '<div class="dlg-body"><p class="dlg-msg">'+esc(msg)+'</p>'+
  '<div class="dlg-foot"><button type="button" class="btn" data-dlg-close>取消</button>'+
  '<button type="button" class="btn '+(danger?'btn-danger-ghost':'btn-primary')+'" id="dlg-ok">'+esc(okLabel||'确定')+'</button></div></div>';
  $('#dlg-ok').addEventListener('click',async function(){
    var b=$('#dlg-ok');b.disabled=true;b.textContent='处理中…';
    try{await onOk();closeDialog();}catch(e){toastErr(e);b.disabled=false;b.textContent=okLabel||'确定';}
  });
}
document.addEventListener('click',function(e){if(e.target.closest('[data-dlg-close]'))closeDialog();});
function fieldHTML(label,name,attrs,help){
  return '<label class="f-field"><span>'+esc(label)+'</span><input class="f-input" name="'+name+'" '+(attrs||'')+'>'+(help?'<small>'+esc(help)+'</small>':'')+'</label>';
}
function selectHTML(label,name,options,value){
  return '<label class="f-field"><span>'+esc(label)+'</span><select class="f-input" name="'+name+'">'+
  options.map(function(o){var v=Array.isArray(o)?o[0]:o,t=Array.isArray(o)?o[1]:o;
    return '<option value="'+esc(v)+'"'+(String(v)===String(value)?' selected':'')+'>'+esc(t)+'</option>';}).join('')+'</select></label>';
}
function fdVal(form,name){var el=form.elements[name];return el?el.value.trim():'';}

/* ---------- 骨架屏 / 空态 / 错误态 ---------- */
function skeleton(){return '<div class="sk"><div class="sk-bar"></div><div class="sk-grid"><div class="sk-block"></div><div class="sk-block"></div><div class="sk-block"></div><div class="sk-block"></div></div><div class="sk-line"></div><div class="sk-line" style="width:82%"></div><div class="sk-line" style="width:58%"></div></div>';}
function emptyHTML(msg){return '<div class="cmdk-empty" style="padding:42px">'+esc(msg||'暂无数据')+'</div>';}
function errHTML(e,retryAct){
  return '<div class="err-panel reveal">'+I.alert+'<div><b>数据加载失败</b><p>'+esc((e&&e.detail)||'未知错误')+'</p></div>'+
  (retryAct?'<button class="btn btn-sm" data-act="'+retryAct+'">'+I.sync+' 重试</button>':'')+'</div>';
}
function pageHead(title,sub,right){
  return '<div class="page-head reveal"><div><h2 class="page-title">'+esc(title)+'</h2><p class="page-sub">'+esc(sub)+'</p></div>'+(right||'')+'</div>';
}

/* ---------- 鉴权流程（health → bootstrap / login → me） ---------- */
function showAuth(mode,hint){
  $('#app-screen').hidden=true; $('#auth-screen').hidden=false;
  var boot=mode==='bootstrap';
  $('#auth-title').textContent=boot?'初始化管理员':'登录';
  $('#auth-sub').textContent=boot?'首次运行，创建 Owner 账号（仅本机可访问）':'使用管理员账号登录运营台';
  $('#auth-name-wrap').hidden=!boot;
  $('#auth-submit').textContent=boot?'创建并进入':'登 录';
  $('#auth-hint').textContent=boot?'Owner 拥有全部权限 · 密码 PBKDF2 加密存储于本机 SQLite':'凭据仅存本机 · 7 天会话 · 服务端强制 RBAC 校验';
  if(hint)authErr(hint);
}
function authErr(msg){var e=$('#auth-err');e.hidden=false;e.textContent=msg;}
async function bootAuth(){
  var health;
  try{health=await api('/health');}
  catch(e){$('#auth-health').textContent='⚠ 无法连接本机服务 —— 请确认 FastAPI 已启动（scripts/operations.sh start）';$('#auth-health').style.color='var(--red)';showAuth('login','无法连接本机服务 :18765');return;}
  $('#auth-health').textContent='● 本机服务已连接 · v'+health.version;
  $('#auth-health').style.color='var(--green)';
  showAuth(health.initialized?'login':'bootstrap');
  $('#auth-form').addEventListener('submit',async function(ev){
    ev.preventDefault();
    var u=fdVal($('#auth-form'),'')||$('#auth-user').value.trim(),p=$('#auth-pass').value;
    var btn=$('#auth-submit');btn.disabled=true;btn.textContent='处理中…';
    try{
      if(!health.initialized){
        await apiPost('/bootstrap',{username:u,display_name:$('#auth-name').value.trim()||u,password:p});
        toast('管理员账号已创建','shield');
      }
      var r=await apiPost('/auth/login',{username:u,password:p,client_name:'web'});
      S.token=r.token;localStorage.setItem('pdd_ops_token',r.token);
      await enterApp();
    }catch(e){
      authErr((e&&e.detail)||'登录失败');
      btn.disabled=false;btn.textContent=health.initialized?'登 录':'创建并进入';
    }
  });
}
function forceLogout(msg){
  S.token='';S.me=null;localStorage.removeItem('pdd_ops_token');
  Object.keys(POLLS).forEach(clearPoll);
  $('#app-screen').hidden=true;$('#auth-screen').hidden=false;
  showAuth('login',msg||'');
}
async function enterApp(){
  var me=await api('/me');
  S.me=me.user||me; S.perms=me.permissions||[];
  $('#auth-screen').hidden=true; $('#app-screen').hidden=false;
  var av=$('#me-avatar');av.textContent=(S.me.display_name||S.me.username||'?').slice(0,1).toUpperCase();
  av.title=(S.me.display_name||S.me.username)+' · '+S.me.role+' · 点击退出';
  $('#theme-ic').innerHTML=S.theme==='dark'?I.moon:I.sun;
  loadScope();
  renderNav(); updateBadges();
  setPoll('g:alerts','/alerts',20,function(d){if(d)S.data.alerts=d.items;updateBadges();if(S.route==='alerts')renderAlertsList();});
  setPoll('g:runtime','/runtime',30,function(d){if(d)S.data.runtime=d.items;renderSvc();});
  api('/health').then(function(h){$('#svc-ver').textContent='v'+h.version+' · Mac 原生端';}).catch(function(){});
  go(S.route||'warroom');
}
function loadScope(){
  api('/shops').then(function(d){
    S.data.shops=d;
    var sel=$('#scope-sel');
    sel.innerHTML='<option value="all">全部店铺</option>'+
    (d.items||[]).map(function(a){return '<option value="'+esc(a.shop_id)+'">'+esc(a.shop_name||a.username)+'</option>';}).join('');
    sel.value=S.scope;
    renderSvc();
  }).catch(function(){});
}
function renderSvc(){
  var rt=S.data.runtime||[];
  var run=rt.filter(function(r){return r.state==='running';}).length;
  $('#svc-rt-cnt').textContent=rt.length?run+'/'+rt.length:'—';
  var dot=$('#svc-rt-dot');
  dot.className='pulse-dot '+(run>0?'green':rt.length?'red':'green');
  $('#svc-rt-name').textContent=run>0?'托管账号运行中':rt.length?'托管账号已停止':'暂无托管账号';
}

/* ---------- 全局 1s 心跳：时钟 + 截止倒计时 ---------- */
function tick(){
  var d=new Date(),s=pad(d.getHours())+':'+pad(d.getMinutes())+':'+pad(d.getSeconds());
  var c=$('#tb-clock');if(c)c.textContent=s;
  document.querySelectorAll('[data-deadline]').forEach(function(el){
    var dl=+el.getAttribute('data-deadline'),diff=dl-Date.now();
    if(diff<=0){el.innerHTML=I.clock+' 超时 '+fmtDur(-diff);el.className='dl mono dl-over';}
    else{el.innerHTML=I.clock+' '+fmtDur(diff);el.className='dl mono '+(diff<3600000?'dl-soon':'dl-ok');}
  });
}
setInterval(tick,1000);
