'use strict';
const csrf=document.querySelector('meta[name="csrf-token"]').content;
async function api(path,options={}){const r=await fetch(path,{...options,headers:{'X-CSRF-Token':csrf,...options.headers}});if(r.status===401){location.href='/login';throw Error('请重新登录');}const data=await r.json();if(!r.ok)throw Error(data.error||'请求失败');return data;}
document.getElementById('logout')?.addEventListener('click',async()=>{await api('/logout',{method:'POST'});location.href='/login';});
const form=document.getElementById('submit-task');
if(form){
let mode=form.dataset.allowUpload==='1'?'upload':'url',paused=false;
const notice=document.getElementById('notice');
for(const name of ['upload','url']){const tab=document.getElementById(name+'-tab');if(tab)tab.onclick=()=>{mode=name;for(const other of ['upload','url']){const field=document.getElementById(other+'-field'),button=document.getElementById(other+'-tab');if(field)field.hidden=other!==name;if(button)button.classList.toggle('selected',other===name);}};}
const picker=document.getElementById('video');if(picker)picker.onchange=e=>{document.getElementById('file-name').textContent=e.target.files[0]?.name||'';};
form.onsubmit=async e=>{e.preventDefault();const button=document.getElementById('submit-button');button.disabled=true;notice.className='';try{const software=document.getElementById('software').value,voice=document.getElementById('voice').checked;let result;
if(mode==='url')result=await api('/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:document.getElementById('bili-url').value,software,voice})});
else{const file=document.getElementById('video').files[0];if(!file)throw Error('请先选择视频');const progress=document.getElementById('upload-progress');progress.hidden=false;result=await new Promise((resolve,reject)=>{const x=new XMLHttpRequest();x.open('POST','/api/upload?'+new URLSearchParams({filename:file.name,software,voice:String(voice)}));x.setRequestHeader('X-CSRF-Token',csrf);x.setRequestHeader('Content-Type','application/octet-stream');x.upload.onprogress=e=>{if(e.lengthComputable)progress.value=Math.round(e.loaded/e.total*100);};x.onload=()=>{try{const r=JSON.parse(x.responseText);if(x.status===401){location.href='/login';return;}x.status===202?resolve(r):reject(Error(r.error||'上传失败'));}catch{reject(Error('上传失败，请检查文件大小和网络'));}};x.onerror=()=>reject(Error('上传连接中断，请检查队列后再决定是否重试'));x.send(file);});progress.hidden=true;}
notice.textContent='已加入队列 · '+result.id.slice(0,8);await poll();}catch(error){notice.textContent=error.message;notice.className='error';}finally{button.disabled=false;}};
const states={uploading:'上传中',queued:'排队中',running:'处理中',completed:'已完成',failed:'失败',cancelled:'已取消',expired:'已过期'};
const phases={starting:'准备开始',downloading:'下载视频',checking:'检查视频',processing:'提炼步骤与证据',packaging:'整理 WebP 与 ZIP',done:'可以下载'};
function node(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;}
const expandedErrors=new Set();let lastTasks='';
async function poll(){
 try{
  const data=await api('/api/tasks');paused=data.paused;
  const q=data.quota;if(q&&document.getElementById('quota-hint'))document.getElementById('quota-hint').textContent='今日已处理 '+q.used+' / '+(q.limit||'不限')+' 条，排队预留 '+q.reserved+' 条；全站 '+q.global_used+' / '+(q.global_limit||'不限')+' 条（北京时间00:00刷新）。';
  document.getElementById('connection').textContent=data.worker_alive?'Worker 在线':'Worker 离线';
  document.getElementById('queue-hint').textContent=paused?'队列已暂停领取新任务，当前任务仍会继续。':(data.worker_alive?'全局一次处理一个视频；排队任务会依次开始。':'处理进程未在线，提交的任务会保留在队列中。');
  const pause=document.getElementById('pause-queue');if(pause)pause.textContent=paused?'恢复队列':'暂停领取新任务';
  const signature=JSON.stringify(data.tasks);if(signature===lastTasks)return;lastTasks=signature;
  const list=document.getElementById('task-list');list.replaceChildren();
  const table=node('table','queue-table');const head=node('thead');const hrow=node('tr');
  const columns=['视频 / 任务 ID','状态 / 阶段'];if(pause)columns.push('用户编号');columns.push('提交时间','操作');
  for(const title of columns)hrow.append(node('th','',title));head.append(hrow);table.append(head);
  const body=node('tbody');table.append(body);list.append(table);
  if(!data.tasks.length){const row=node('tr'),cell=node('td','empty','还没有任务，先提交一个视频吧。');cell.colSpan=columns.length;row.append(cell);body.append(row);return;}
  for(const task of data.tasks){
   const row=node('tr','task-row '+task.state);
   const title=node('td','video-cell');title.append(node('div','task-title',task.title),node('code','task-id',task.id.slice(0,8)));
   if(task.source_url){const a=node('a','source-link','原视频 ↗');a.href=task.source_url;a.target='_blank';a.rel='noopener noreferrer';title.append(a);}
   row.append(title);
   const status=node('td','status-cell');status.append(node('span','task-status status-'+task.state,states[task.state]||task.state),node('div','small muted',phases[task.phase]||(task.position?'队列位置 '+task.position:'')));
   if(task.error){const details=node('details','task-error'),summary=node('summary','','查看原因');details.append(summary,node('p','small error',task.error));details.open=expandedErrors.has(task.id);details.ontoggle=()=>{if(details.open)expandedErrors.add(task.id);else expandedErrors.delete(task.id);};status.append(details);}
   row.append(status);
   if(pause)row.append(node('td','ip-cell',task.user_label||'旧会话'));
   const date=new Date(task.created*1000),when=node('time','',date.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}));when.dateTime=date.toISOString();const timeCell=node('td','time-cell');timeCell.append(when);row.append(timeCell);
   const actions=node('td','action-cell'),links=node('div','task-links');
   if(task.own&&task.state==='completed'&&(!task.expires_at||task.expires_at*1000>Date.now())){
    for(const [file,label] of [['summary.md','复现入口'],['tutorial.md','完整步骤'],['evidence.md','原始证据']]){const a=node('a','',label);a.href='/tasks/'+task.id+'/view/'+file;links.append(a);}
    const zip=node('a','','下载 ZIP ↓');zip.href='/api/tasks/'+task.id+'/download';links.append(zip);if(task.expires_at)links.append(node('span','small muted','清理时间 '+new Date(task.expires_at*1000).toLocaleString('zh-CN')));
   }
   if(task.own&&['queued','running','uploading'].includes(task.state)){const cancel=node('button','quiet','取消');cancel.onclick=async()=>{await api('/api/tasks/'+task.id+'/cancel',{method:'POST'});poll();};links.append(cancel);}
   if(!links.childElementCount)links.append(node('span','muted','—'));
   actions.append(links);row.append(actions);body.append(row);
  }
 }catch(error){document.getElementById('connection').textContent='连接中断';}
}
document.getElementById('pause-queue')?.addEventListener('click',async()=>{try{await api('/api/admin/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused:!paused})});poll();}catch(error){notice.textContent=error.message;}});
poll();setInterval(poll,3000);
if(document.getElementById('user-list')){adminPoll();setInterval(adminPoll,15000);}

async function adminPoll(){try{
 const data=await api('/api/admin/users'),host=document.getElementById('user-list');
 if(!host.contains(document.activeElement)){
 host.replaceChildren();const table=node('table','queue-table'),body=node('tbody');table.append(body);host.append(table);
 for(const u of data.users){const row=node('tr');row.append(node('td','',u.label),node('td','','今日 '+u.quota.used+'，预留 '+u.quota.reserved));
 const cell=node('td'),limit=node('input');limit.type='number';limit.min='0';limit.max='1000';limit.value=u.daily_limit;limit.setAttribute('aria-label',u.label+' 每日额度');cell.append(limit);row.append(cell);
 const state=node('td'),toggle=node('input');toggle.type='checkbox';toggle.checked=u.enabled;toggle.setAttribute('aria-label',u.label+' 启用');state.append(toggle,document.createTextNode('启用'));row.append(state);
 const action=node('td'),save=node('button','quiet','保存');save.onclick=async()=>{try{await api('/api/admin/users/'+u.id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({daily_limit:Number(limit.value),enabled:toggle.checked})});save.textContent='已保存';}catch(e){save.textContent=e.message;}};action.append(save);row.append(action);body.append(row);}
 }
 const history=await api('/api/admin/usage'),out=document.getElementById('usage-list');out.replaceChildren();const table=node('table','queue-table'),head=node('tr');for(const t of ['用户 / 视频','结果 / 文件','请求数 / Token'])head.append(node('th','',t));table.append(head);
 for(const r of history.records){const row=node('tr');row.append(node('td','',(r.user_label||'旧会话')+' · '+r.title),node('td','',(states[r.outcome]||r.outcome||states[r.state]||r.state)+(r.state==='expired'?' · 文件已清理':'')),node('td','',r.usage_calls+' / '+r.usage_tokens));table.append(row);}out.append(table);
}catch(e){document.getElementById('user-list').textContent=e.message;}}

}
