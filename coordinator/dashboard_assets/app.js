'use strict';
const $ = id => document.getElementById(id);
const activeStates = new Set(['queued', 'reserved', 'sent', 'uncertain']);
const completedStates = new Set(['accepted', 'integrated', 'cancelled']);
let snapshot = null;
let selectedTask = null;
let fetching = false;
function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}
function secondsAgo(stamp) {
  if (!stamp) return null;
  return Math.max(0, Math.floor(Date.now() / 1000 - (stamp > 1e11 ? stamp / 1000 : stamp)));
}
function age(stamp) {
  const seconds = secondsAgo(stamp);
  if (seconds === null) return 'No activity recorded';
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s ago`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m ago`;
}
function words(value) { return (value || '').replaceAll('_', ' '); }
function renderAgents(data) {
  const grid = $('agents'); grid.replaceChildren();
  const roleOrder = {planner: 0, worker: 1, reviewer: 2, operator: 3};
  const agents = [...data.agents].sort((a,b) => roleOrder[a.role] - roleOrder[b.role] || a.id.localeCompare(b.id));
  for (const agent of agents) {
    const execution = data.executions.find(e => e.agent === agent.id && activeStates.has(e.state));
    const activity = data.activity[agent.id];
    const items = [...(activity?.items || [])].sort((a,b) => (b.created || 0) - (a.created || 0));
    const latest = items[0];
    const tools = items.flatMap(m => m.parts.filter(p => p.type === 'tool').map(p => ({...p, created:m.created})));
    const latestTool = tools[0];
    const busy = Boolean(execution);
    const card = node('article', `agent${busy ? ' busy' : ''}`);
    const top = node('div', 'agent-top');
    const identity = node('div'); identity.append(node('div','agent-name',agent.id),node('div','role',agent.role));
    const status = node('span','agent-status'); status.append(node('i', busy ? 'live-dot' : 'idle-dot'), document.createTextNode(execution?.state || (agent.role === 'operator' ? 'Human' : agent.active ? 'Idle' : 'Disabled')));
    top.append(identity,status); card.append(top);
    let action = agent.role === 'operator' ? 'Operator access' : 'Waiting for assignment';
    if (latest?.parts.some(p => p.type === 'reasoning') && !latest.parts.some(p => p.type === 'tool')) action = 'Reasoning activity';
    else if (latestTool) action = `${latestTool.tool || 'Tool'} · ${latestTool.status || 'recorded'}`;
    else if (latest) action = `${words(latest.type)} activity`;
    else if (busy) action = 'Waiting for session activity';
    card.append(node('div','agent-action',action));
    card.append(node('div','agent-time',latest ? `Last activity ${age(latest.created)}` : busy ? `Request reserved ${age(execution.created)}` : 'No outstanding request'));
    const task = data.tasks.find(t => t.id === execution?.task_id) || data.tasks.find(t => t.owner === agent.id && !completedStates.has(t.state));
    const meta = node('div','agent-task', task ? task.id : execution ? execution.id : agent.role === 'reviewer' ? 'Available for review' : agent.role === 'operator' ? 'Available for decisions' : 'No assigned task');
    if (execution) meta.title = `Execution ${execution.id} · reserved ${age(execution.created)}`;
    card.append(meta); grid.append(card);
  }
}
function renderDetail(data) {
  const detail = $('task-detail'); detail.replaceChildren();
  const task = data.tasks.find(t => t.id === selectedTask);
  if (!task) { detail.append(node('p','muted','Select a task to inspect its dependencies and latest review.')); return; }
  detail.append(node('h3','',task.title || task.id));
  detail.append(node('p','',`Version ${task.version} · ${task.kind} · ${words(task.state)}`));
  if (task.revision) detail.append(node('p','',`Revision ${task.revision}`));
  const deps = data.dependencies.filter(d => d.task === task.id).map(d => {
    const dependency = data.tasks.find(t => t.id === d.dependency);
    return `${d.dependency} (${words(dependency?.state || 'unknown')})`;
  });
  detail.append(node('p','',deps.length ? `Depends on ${deps.join(', ')}` : 'No recorded task dependencies.'));
  const review = data.reviews.find(r => r.task === task.id);
  if (!review) { detail.append(node('p','muted','No review decision recorded yet.')); return; }
  detail.append(node('p','',`Latest review · ${review.author} · ${words(review.verdict)} · ${age(review.created)}`));
  let findings = review.findings;
  try { if (typeof findings === 'string') findings = JSON.parse(findings); } catch { findings = []; }
  if (!Array.isArray(findings)) findings = [];
  for (const finding of findings) {
    const block = node('div','finding');
    block.append(node('strong','',`${finding.blocking ? 'Blocking · ' : ''}${finding.title || finding.severity || 'Finding'}`));
    if (finding.evidence) block.append(node('p','',finding.evidence));
    if (finding.remedy) block.append(node('p','',finding.remedy));
    detail.append(block);
  }
}
function renderTasks(data) {
  const rows = $('task-rows'); rows.replaceChildren();
  const filter = $('filter').value;
  const tasks = data.tasks.filter(t => filter === 'all' || (filter === 'open' ? !completedStates.has(t.state) : t.state === filter));
  if (!tasks.length) {
    const row = node('tr'); const cell = node('td','empty','No tasks match this view.'); cell.colSpan=3; row.append(cell); rows.append(row);
  }
  for (const task of tasks) {
    const row = node('tr',selectedTask === task.id ? 'selected' : '');
    const title = node('td'); const button = node('button','task-button',task.id);
    button.type='button'; button.onclick = () => { selectedTask = task.id; renderTasks(snapshot); };
    title.append(button,node('small','',`${task.kind} · v${task.version}`));
    const state = node('td'); state.append(node('span',`badge ${task.state}`,words(task.state)));
    row.append(title,state,node('td','',task.owner || 'Unassigned')); rows.append(row);
  }
  renderDetail(data);
}
function renderEvents(data) {
  const list = $('event-list'); list.replaceChildren();
  if (!data.events.length) list.append(node('div','empty','Workflow events will appear here.'));
  for (const event of data.events) {
    const item = node('div','event'); const head = node('div','event-head');
    const time = node('time','',age(event.created)); time.title = new Date(event.created*1000).toLocaleString();
    head.append(node('span','event-kind',event.kind.replaceAll('.',' / ')),time);
    item.append(head,node('p','',`${event.author} ${Object.entries(event.details).map(([key,value]) => key === 'revision' ? value.slice(0,12) : value).join(' · ')}`));
    list.append(item);
  }
}
function render(data) {
  $('project').textContent = data.project; document.title = `${data.project} · Agent Workbench`;
  $('environment').textContent=data.environment;
  $('connection').textContent = data.coordinator_online ? 'Coordinator online' : 'Coordinator offline';
  $('connection-dot').className = data.coordinator_online ? 'live-dot' : 'idle-dot';
  $('updated').textContent=`Snapshot ${age(data.captured_at)}`;
  const active = data.executions.filter(e => activeStates.has(e.state));
  const outstanding = active.filter(e => e.state !== 'queued');
  const reviewed = data.tasks.filter(t => t.state === 'awaiting_review');
  const done = data.tasks.filter(t => ['accepted','integrated'].includes(t.state));
  const attention = data.tasks.filter(t => ['changes_requested','failed','blocked'].includes(t.state));
  $('running').textContent=outstanding.length; $('running-detail').textContent=`${active.filter(e=>e.state==='queued').length} queued for capacity`;
  $('review-count').textContent=reviewed.length; $('completed').textContent=done.length;
  $('completed-detail').textContent=`Of ${data.tasks.length} recorded tasks`;
  $('attention').textContent=attention.length;
  const plan = data.tasks.find(t=>t.kind==='plan' && t.state==='awaiting_review');
  $('summary').textContent=plan ? 'The plan is in review. Implementation begins after acceptance.' : active.length ? `${active.length} outstanding requests across your team. Inspect recent activity below.` : data.tasks.some(t=>!completedStates.has(t.state)) ? 'Unfinished work has no outstanding request. Check the latest events.' : 'The coordinator is ready. No outstanding requests.';
  $('team-description').textContent=`${data.agents.filter(a=>a.role!=='operator' && a.active).length} model agents · ${data.agents.filter(a=>a.role==='operator').length} operator identity`;
  if (!selectedTask && data.tasks.length) selectedTask=data.tasks.find(t=>!completedStates.has(t.state))?.id || data.tasks[0].id;
  renderAgents(data); renderTasks(data); renderEvents(data);
}
async function refresh() {
  if (fetching) return;
  fetching=true;
  try {
    const response = await fetch('/api/snapshot', {cache:'no-store'});
    if (!response.ok) throw new Error('HTTP response unavailable');
    const payload=await response.json();
    if (payload.snapshot) { snapshot=payload.snapshot; render(snapshot); }
    $('error').hidden=!payload.error;
    $('error').textContent=payload.error ? `${payload.error} ${snapshot ? 'Showing the last successful snapshot.' : ''}` : '';
  } catch {
    $('error').hidden=false;
    $('error').textContent='Dashboard connection lost. Showing the last successful snapshot when available.';
    $('connection').textContent='Dashboard disconnected';
    $('connection-dot').className='idle-dot';
  } finally { fetching=false; }
}
$('refresh').onclick=refresh;
$('filter').onchange=()=>{if(snapshot)renderTasks(snapshot);};
refresh(); setInterval(refresh,5000);

let chatToken = null;
let chatBusy = true;
let chatReading = false;
let chatSending = false;
let chatSignature = '';
let pendingChat = null;
let pendingKey = null;
function chatButton() {
  $('chat-send').disabled = chatSending || !chatToken || chatBusy || !$('chat-input').value.trim();
}
async function readChat() {
  if (chatReading) return;
  chatReading = true;
  try {
    const response = await fetch('/api/chat', {cache:'no-store'});
    if (!response.ok) throw new Error();
    const payload = await response.json();
    chatToken = payload.csrf;
    if (payload.error) throw new Error();
    const data = payload.result;
    const key = 'workbench-pending-chat:' + data.project;
    if (key !== pendingKey) {
      pendingKey = key;
      try { pendingChat = JSON.parse(sessionStorage.getItem(pendingKey)); } catch { pendingChat = null; }
      if (pendingChat?.text) $('chat-input').value = pendingChat.text;
    }
    chatBusy = data.busy;
    $('chat-status').textContent = !data.available ? 'Planner unavailable' : data.busy ? `Planner request ${data.execution.state}` : 'Ready for your message';
    if (!data.available) chatBusy = true;
    const signature = JSON.stringify(data.messages);
    if (signature !== chatSignature) {
      chatSignature = signature;
      const list = $('chat-messages');
      const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
      const initial = !list.querySelector('.chat-message');
      list.replaceChildren();
      if (!data.messages.length) list.append(node('p','muted','Ask the planner to verify the current revision or explain how to try the project.'));
      for (const message of data.messages) {
        const item = node('article',`chat-message ${message.role}`);
        const speaker = node('div','chat-speaker',message.role === 'user' ? 'You' : 'Planner');
        speaker.append(node('time','',age(message.created)));
        item.append(speaker,node('div','chat-text',message.text)); list.append(item);
      }
      if (atBottom || initial) list.scrollTop = list.scrollHeight;
    }
  } catch {
    chatBusy = true;
    $('chat-status').textContent = 'Planner connection unavailable';
  } finally { chatReading = false; chatButton(); }
}
$('chat-input').oninput = () => {
  if (pendingChat && pendingChat.text !== $('chat-input').value) {
    pendingChat = null; sessionStorage.removeItem(pendingKey);
  }
  chatButton();
};
$('chat-form').onsubmit = async event => {
  event.preventDefault();
  const text = $('chat-input').value;
  if (!text.trim() || chatSending || chatBusy || !chatToken) return;
  if (!pendingChat || pendingChat.text !== text) pendingChat = {request_id:crypto.randomUUID(),text};
  sessionStorage.setItem(pendingKey, JSON.stringify(pendingChat));
  chatSending = true; chatButton();
  $('chat-feedback').textContent = 'Sending through the coordinator…';
  try {
    const response = await fetch('/api/chat', {method:'POST', headers:{'Content-Type':'application/json','X-Workbench-CSRF':chatToken},body:JSON.stringify(pendingChat)});
    const payload = await response.json();
    if (!response.ok || payload.error) throw new Error(payload.error || 'Send failed. Retry the same message.');
    $('chat-feedback').textContent = `Request accepted · ${payload.result.execution}`;
    pendingChat = null; sessionStorage.removeItem(pendingKey); $('chat-input').value='';
    chatBusy = true;
    await readChat();
  } catch (error) {
    $('chat-feedback').textContent = error.message || 'Delivery outcome unknown. Retry the same message.';
  } finally { chatSending = false; chatButton(); }
};
readChat(); setInterval(readChat,4000);
