
'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const html = (id, value) => { $(id).innerHTML = value; };
const pill = (value, tone = 'sky') => `<span class="pill ${tone}">${esc(value)}</span>`;
const empty = label => `<p class="muted">${esc(label)}</p>`;
const statuses = ['open','in_progress','resolved','closed'];
const state = {projects:[], issues:[], tasks:[], memories:[], tab:'history'};
const personal = () => $('mode').value === 'personal';
const owner = () => state.user?.id === state.project?.owner_id;
const projectUrl = () => `/projects/${state.project.id}`;
const agentUrl = () => '/agent' + projectUrl();
const issueUrl = () => `/issues/${state.issue.id}`;
let timer;
function toast(message) {
  $('toast').textContent = message;
  clearTimeout(timer);
  timer = setTimeout(() => $('toast').textContent = '', 5500);
}
function signOut() {
  sessionStorage.removeItem('bugflow.token');
  state.user = state.project = state.issue = state.task = null;
  $('user').textContent = '';
  html('project','');
  $('layout').hidden = true;
  if ($('create').open) $('create').close();
  if (!$('login').open) $('login').showModal();
}
async function api(path, method = 'GET', data) {
  const headers = {};
  const token = sessionStorage.getItem('bugflow.token');
  if (token) headers.Authorization = 'Bearer ' + token;
  if (data) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {method, headers, body:JSON.stringify(data)});
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    if (response.status === 401 && path !== '/auth/login') signOut();
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail || response.statusText));
  }
  return response.json();
}
// Serialize navigation and writes, including the separate creation and approval requests.
let busy = false;
async function action(work) {
  if (busy) return;
  busy = true;
  const regions = document.querySelectorAll('header,main,dialog');
  regions.forEach(el => el.inert = true);
  try { await work(); }
  catch (error) {
    toast(error.message);
    if ($('login').open) $('loginError').textContent = error.message;
  } finally { regions.forEach(el => el.inert = false); busy = false; }
}
const on = (id, event, work) => $(id).addEventListener(event, e => {
  e.preventDefault();
  action(() => work(e));
});
async function pages(path) {
  const rows = [];
  let page;
  do {
    const join = path.includes('?') ? '&' : '?';
    page = await api(`${path}${join}limit=100&offset=${rows.length}`);
    rows.push(...page);
  } while (page.length === 100);
  return rows;
}
function modeLayout() {
  document.body.classList.toggle('solo',personal());
  $('heading').textContent = personal() ? '个人 Debug 工作台' : 'Issue 工作台';
  $('listTitle').textContent = personal() ? '最近 Issues' : 'Issues';
  $('submitTask').textContent = personal() ? '一键发起并批准 Debug' : '提交 Debug 任务';
}
async function session() {
  state.user = await api('/auth/me');
  state.projects = await api('/projects');
  html('project',state.projects.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join(''));
  $('user').textContent = state.user.username;
  $('login').close();
  await projectChanged();
}
async function projectChanged() {
  state.project = state.projects.find(p => p.id === Number($('project').value));
  state.issue = state.task = state.spec = null;
  $('filters').reset();
  $('scope').value = 'project';
  $('repo').value = '';
  $('layout').hidden = !state.project;
  if (state.project) await refresh();
  else toast('当前账号没有可访问的项目');
}
async function refresh(preferredIssue = state.issue?.id, preferredTask = state.task?.id) {
  const query = new URLSearchParams();
  if (!personal()) for (const [key,value] of new FormData($('filters'))) {
    if (value.trim()) query.set(key,value.trim());
  }
  const [issues,tasks,memories] = await Promise.all([
    pages(projectUrl()+'/issues?'+query),api(agentUrl()+'/tasks'),api(agentUrl()+'/memories')
  ]);
  state.issues = issues.reverse();
  state.tasks = tasks;
  state.memories = memories;
  await selectIssue(issues.find(i => i.id === preferredIssue) || state.issues[0], preferredTask);
}
const row = (attr,id,title,meta,selected) => `<button class="row" data-${attr}="${esc(id)}" aria-pressed="${selected}"><strong>${esc(title)}</strong>${meta}</button>`;
function issueList() {
  const issues = personal() ? state.issues.slice(0,10) : state.issues;
  html('issues',issues.map(i => row('issue',i.id,`#${i.id} ${i.title}`,pill(i.priority,['high','urgent'].includes(i.priority)?'rose':'amber')+pill(i.status),i.id===state.issue?.id)).join('') || empty('没有匹配的 Issue'));
}
function taskList() {
  const rows = $('scope').value === 'issue' ? state.tasks.filter(t => t.issue_id === state.issue?.id) : state.tasks;
  const render = tasks => tasks.map(t => row('task',t.id,`#${t.issue_id ?? '—'} · ${t.id}`,pill(t.status,t.status==='succeeded'?'green':'amber'),t.id===state.task?.id)).join('') || empty('暂无任务');
  html('tasks',render(rows));
  html('recent',render(state.tasks.slice(0,8)));
}
async function selectIssue(issue, preferredTask) {
  if (state.issue?.id !== issue?.id) state.spec = null;
  state.issue = issue;
  issueList();
  $('run').disabled = !issue;
  $('submitTask').disabled = !issue || (personal() && !owner());
  $('submitTask').title = personal() && !owner() ? '需要项目 Owner 批准执行' : '';
  $('comment').hidden = !issue;
  html('detail',issue ? `<small>ISSUE #${issue.id}</small><h2>${esc(issue.title)}</h2><p class="prose">${esc(issue.description)}</p>${pill(issue.priority,'amber')}${pill(issue.status)}<div class="team"><small>Assignee ${esc(issue.assignee_id ?? '—')}</small> <select id="transition" aria-label="更新状态"><option value="">更新状态</option>${statuses.slice(statuses.indexOf(issue.status)+1,statuses.indexOf(issue.status)+2).map(s=>'<option>'+s+'</option>')}</select></div>` : empty('选择或创建 Issue'));
  if ($('transition')) on('transition','change',async () => {
    if (!$('transition').value) return;
    await api(issueUrl()+'/status','PATCH',{status:$('transition').value,expected_status:issue.status});
    toast('状态已更新'); await refresh();
  });
  renderSpec();
  const negative = state.memories.filter(m=>m.is_negative);
  $('warnings').hidden = !negative.length;
  html('warnings','<h2>Anti-Pattern 警告</h2>'+memoryCards(negative));
  html('comments',''); html('intel','');
  const chosen = state.tasks.find(t=>t.id===preferredTask && (personal() || $('scope').value==='project' || t.issue_id===issue?.id))
    || state.tasks.find(t=>t.issue_id===issue?.id) || ($('scope').value==='project' && state.tasks[0]);
  await inspect(chosen);
  if (personal()) {
    if (issue && !state.spec) await triage();
  } else {
    await intelligence();
    if (issue) await comments();
  }
}
async function comments() {
  const rows = await pages(issueUrl()+'/comments');
  html('comments',rows.map(c=>`<div class="item"><small>User #${c.author_id}</small><p class="prose">${esc(c.body)}</p></div>`).join('') || empty('暂无评论'));
}
function memoryCards(rows) {
  return rows.map(m=>`<div class="item">${pill(m.is_negative?'Negative · Anti-Pattern':'Positive · Verified Fix',m.is_negative?'rose':'green')}<h3>${esc(m.title)}</h3><p>${esc(m.summary)}</p><p>${esc(m.review_note)}</p>${m.files_changed.map(f=>pill(f)).join('')}</div>`).join('') || empty('暂无修复经验');
}
async function intelligence() {
  for (const tab of ['history','memory']) $(tab).setAttribute('aria-pressed',state.tab===tab);
  if (state.tab==='memory') return html('intel',memoryCards(state.memories));
  if (!state.issue) return html('intel',empty('选择 Issue 以查询相似历史'));
  const query = new URLSearchParams({q:state.issue.title,issue_id:state.issue.id});
  const rows = await api(agentUrl()+'/related-issues?'+query);
  html('intel',rows.map(r=>`<div class="item"><h3>#${r.issue_id} ${esc(r.title)}</h3>${pill(r.score.toFixed(4),'green')}${[...r.channels,...r.matched_symbols,...r.matched_terms].map(s=>pill(s)).join('')}<p>${esc(r.excerpt)}</p></div>`).join('') || empty('没有相似历史'));
}
async function triage() {
  const alias = $('repo').value.trim();
  state.spec = await api(agentUrl()+issueUrl()+'/triage','POST',{repository:alias || null,use_llm:false});
  renderSpec();
  return state.spec;
}
function renderSpec() {
  const s = state.spec;
  if (!s) return html('spec',empty('运行 Triage 定位候选模块与调用链'));
  const c = s.contract;
  html('spec',`<div class="item">${pill(s.clarity,s.needs_clarification?'amber':'green')}${s.clarifying_questions.map(q=>'<p class="amber">'+esc(q)+'</p>').join('')}<h3>BugSpec</h3><p>${esc(c.symptom)}</p><p>${esc(c.suspected_Mechanism)}</p><p>${esc(c.fix_objective)}</p>${c.regression_invariants.map(v=>'<p>'+esc(v)+'</p>').join('')}<h3>AST 候选模块</h3>${s.candidate_modules.map(m=>`<details class="item"><summary><code>${esc(m.path)}</code></summary>${m.symbols.map(v=>pill(v)).join('')}${m.imports.map(v=>pill('→ '+v,'green')).join('')}</details>`).join('')}</div>`);
}

async function inspect(summary) {
  state.task = null;
  html('inspector',empty('选择任务查看验证结果和补丁'));
  if (!summary) return taskList();
  const base = '/agent/tasks/'+encodeURIComponent(summary.id);
  const t = await api(base);
  state.task = t;
  taskList();
  let lineage;
  try { lineage = (await api(base+'/lineage')).drift_status; }
  catch (e) { lineage = '不可用'; toast(e.message); }
  const report = t.report || {};
  const test = (name, passed) => pill(name+' · '+(passed==null?'未运行':passed?'通过':'失败'),passed==null?'amber':passed?'green':'rose');
  const diff = (report.diff || '').split('\n').map(line => {
    const color = line.startsWith('@@')?'sky':line.startsWith('+')?'green':line.startsWith('-')?'rose':'';
    return `<span class="${color}">${esc(line)}</span>`;
  }).join('');
  html('inspector',`<small>TASK INSPECTOR</small><h2>${esc(t.reason)}</h2><code>${esc(t.id)}</code> ${pill(t.status)} ${t.decision?pill(t.decision):''}
    <div class="item"><small>BASE COMMIT · ${esc(t.repository)}</small><p><code>${esc(t.revision)}</code></p>
    ${t.status==='awaiting_authorization' && owner()?'<button id="approve">批准执行 (SHA 绑定)</button>':''}</div>
    <div class="chips">${test('Candidate Tests',summary.candidate_passed)}${test('Independent Acceptance',summary.independent_passed)}${pill(summary.total_tokens+' tokens')}${pill(lineage,lineage==='conflict'?'rose':lineage==='up_to_date'?'green':'amber')}</div>
    <div class="item"><h3>Unified Diff</h3>${report.diff?'<pre class="diff">'+diff+'</pre>':empty('暂无补丁')}
    ${report.diff && t.status==='succeeded' && t.decision!=='rejected'?'<button id="patch">下载 .patch</button>':''}</div>
    ${report.review_note?'<p>'+esc(report.review_note)+'</p>':''}
    ${owner() && t.status==='succeeded' && !t.decision?'<form id="review"><label>审阅说明（可选）<textarea name="note" maxlength="600"></textarea></label><div><button value="accepted">Accept</button> <button value="rejected">Reject</button></div></form>':''}`);
  if ($('approve')) on('approve','click',async()=>{await approve(t); toast('已批准执行'); await refresh();});
  if ($('review')) on('review','submit',async e=>{
    await api(base+'/review','POST',{decision:e.submitter.value,review_note:$('review').elements.note.value || null});
    toast('已保存审阅'); await refresh();
  });
  if ($('patch')) on('patch','click',async()=>{
    const {patch,filename} = await api(base+'/patch');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([patch],{type:'text/x-diff'}));
    a.download = filename; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),1000);
    toast('补丁已下载');
  });
}
function approve(t) {
  return api('/agent/tasks/'+encodeURIComponent(t.id)+'/approve','POST',{authorize_code_execution:true,revision:t.revision});
}
on('submitTask','click',async()=>{
  const alias = $('repo').value.trim();
  let spec = state.spec;
  if (!spec || (alias && alias!==spec.repository)) spec = await triage();
  const t = await api(agentUrl()+'/tasks','POST',{issue_id:state.issue.id,repository:spec.repository,reason:state.issue.title});
  try {
    if (personal()) {
      if (spec.revision!==t.revision) throw new Error('仓库版本已变化，请核对新任务的 SHA 后批准');
      await approve(t);
    }
  } finally { await refresh(state.issue.id,t.id); }
  toast(personal()?'任务已创建并批准':'任务已提交');
});
for (const id of ['quick','create']) {
  $(id).append($('issueForm').content.cloneNode(true));
  const form = $(id).querySelector('.bug');
  if (id==='quick') form.querySelector('button').textContent='一键创建并 Triage';
  form.onsubmit = e=>{
    e.preventDefault(); action(async()=>{
      const data = Object.fromEntries(new FormData(form));
      const issue = await api(projectUrl()+'/issues','POST',data);
      form.reset(); $('create').close(); $('filters').reset();
      toast('Issue #'+issue.id+' 已创建'); await refresh(issue.id);
      if (id==='quick') toast('Issue 已创建并完成 Triage');
    });
  };
}
document.addEventListener('click', e=>{
  const button = e.target.closest('button');
  if (!button) return;
  const {issue,task,demo} = button.dataset;
  if (issue) action(()=>selectIssue(state.issues.find(i=>i.id===Number(issue))));
  if (task) action(()=>inspect(state.tasks.find(t=>t.id===task)));
  if (demo) {
    $('credentials').elements.username.value=demo+'@bugflow.dev';
    $('credentials').elements.password.value='demo123456';
  }
});
$('filters').elements.status.innerHTML = '<option value="">全部状态</option>'+statuses.map(s=>'<option>'+s+'</option>').join('');
on('credentials','submit',async()=>{
  const token = await api('/auth/login','POST',Object.fromEntries(new FormData($('credentials'))));
  sessionStorage.setItem('bugflow.token',token.access_token);
  $('credentials').reset(); $('loginError').textContent=''; await session();
});
$('login').oncancel = e=>e.preventDefault();
on('logout','click',signOut);
on('theme','click',()=>{
  const theme = document.documentElement.dataset.theme==='light'?'dark':'light';
  document.documentElement.dataset.theme=theme; localStorage.setItem('bugflow.theme',theme);
});
on('mode','change',async()=>{
  localStorage.setItem('bugflow.mode',$('mode').value); modeLayout();
  if (state.project) await refresh();
});
on('project','change',projectChanged);
on('filters','submit',()=>refresh());
on('scope','change',()=>selectIssue(state.issue));
on('refresh','click',()=>state.project?refresh():session());
on('newIssue','click',()=>$('create').showModal());
on('run','click',async()=>{await triage(); toast('Triage 已完成');});
on('comment','submit',async()=>{
  await api(issueUrl()+'/comments','POST',{body:$('comment').elements.body.value});
  $('comment').reset(); await comments(); toast('评论已提交');
});
for (const tab of ['history','memory']) on(tab,'click',async()=>{state.tab=tab; await intelligence();});
document.documentElement.dataset.theme=localStorage.getItem('bugflow.theme') || 'dark';
$('mode').value=localStorage.getItem('bugflow.mode')==='personal'?'personal':'team';
modeLayout();
if (sessionStorage.getItem('bugflow.token')) action(session); else signOut();
