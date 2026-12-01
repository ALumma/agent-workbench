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
  const agents = data.agents.filter(a=>a.role!=='host').sort((a,b) => roleOrder[a.role] - roleOrder[b.role] || a.id.localeCompare(b.id));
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
    const task = data.tasks.find(t => t.id === execution?.task_id) || data.tasks.find(t => t.owner === agent.id && !completedStates.has(t.state) && !['deferred','superseded'].includes(data.dispositions?.[t.id]?.disposition));
    const meta = node('div','agent-task', task ? task.id : execution ? execution.id : agent.role === 'reviewer' ? 'Available for review' : agent.role === 'operator' ? 'Available for decisions' : 'No assigned task');
    if (execution) meta.title = `Execution ${execution.id} · reserved ${age(execution.created)}`;
    if(execution?.timing) {const t=execution.timing;card.append(node('div','agent-time',`Queue ${durationLabel(t.queue_seconds)} · Maintenance ${durationLabel(t.maintenance_seconds)} · Request ${durationLabel(t.request_seconds)}`));if(t.usage?.steps)card.append(node('div','agent-time',`Model incl. thinking ${durationLabel(t.usage.model_seconds)} · Tool-step sum ${durationLabel(t.usage.tool_seconds)}`));}
    card.append(meta);
    card.tabIndex = 0; card.setAttribute('role', 'button');
    card.setAttribute('aria-label', `View ${agent.id} prompt and response history`);
    card.addEventListener('click', () => openHistory(agent.id));
    card.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openHistory(agent.id); }
    });
    grid.append(card);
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
  const tasks = data.tasks.filter(t => filter === 'all' || (filter === 'open' ? !completedStates.has(t.state) && !['deferred','superseded'].includes(data.dispositions?.[t.id]?.disposition) : t.state === filter));
  if (!tasks.length) {
    const row = node('tr'); const cell = node('td','empty','No tasks match this view.'); cell.colSpan=3; row.append(cell); rows.append(row);
  }
  for (const task of tasks) {
    const row = node('tr',selectedTask === task.id ? 'selected' : '');
    const title = node('td'); const button = node('button','task-button',task.id);
    button.type='button'; button.onclick = () => { selectedTask = task.id; renderTasks(snapshot); };
    title.append(button,node('small','',`${task.kind} · v${task.version}`));
    const state = node('td'); const disposition=data.dispositions?.[task.id];state.append(node('span',`badge ${task.state}`,words(task.state)));if(disposition && disposition.disposition!=='active')state.append(node('small','',`${disposition.disposition}${disposition.replacement ? ' → '+disposition.replacement : ''}`));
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
function renderControls(data) {
  const requests=data.operator_requests || [];
  $('operator-count').textContent=`${requests.length} unresolved`;
  $('operator-panel').classList.toggle('needs-action',requests.length>0);
  if (!document.activeElement?.closest('#operator-inbox')) {
    const list=$('operator-inbox'); list.replaceChildren();
    if (!requests.length) list.append(node('p','empty','No operator requests.'));
    for (const request of requests) {
      const item=node('article','operator-item');
      item.append(node('h3','',request.title),node('p','muted',`${request.state} · ${request.author} · ${age(request.created)}`),node('pre','history-text',request.body));
      if (request.note) item.append(node('p','',`Last decision: ${request.note}`));
      const note=node('textarea');note.rows=2;note.maxLength=12000;note.setAttribute('aria-label',`Decision note for ${request.title}`);note.placeholder='Record the action taken or evidence supplied';
      const status=node('span','muted');const controls=node('div','decision-controls');
      for (const [state,label] of [['acknowledged','Acknowledge'],['resolved','Resolve'],['resume','Resolve and resume planner']]) {
        const button=node('button','',label);button.type='button';
        button.onclick=async()=>{
          if (!note.value.trim()) {status.textContent='Enter a decision note first.';return;}
          button.disabled=true;
          try {
            if (!chatToken) await readChat();
            const response=await fetch('/api/operator',{method:'POST',headers:{'Content-Type':'application/json','X-Workbench-CSRF':chatToken},body:JSON.stringify({request_id:request.id,expected_version:request.version,state:state==='resume'?'resolved':state,resume:state==='resume',note:note.value})});
            const result=await response.json();if(!response.ok || result.error)throw new Error(result.error || 'Decision failed');
            note.blur();item.remove();await refresh();
          } catch(error) {status.textContent=error.message;} finally {button.disabled=false;}
        };
        controls.append(button);
      }
      item.append(note,controls,status);list.append(item);
    }
  }
  const milestones=$('milestone-list');milestones.replaceChildren();
  for (const m of data.milestones || []) {
    const item=node('article','operator-item');item.append(node('h3','',m.title),node('span',`badge ${m.state}`,words(m.state)),node('p','',m.evidence || 'Acceptance evidence pending'),node('p','muted',`${m.tasks.length} linked deliverables`));milestones.append(item);
  }
  if (!(data.milestones || []).length) milestones.append(node('p','empty','No product milestones recorded yet. Task acceptance alone does not imply project completion.'));
  $('native-hosts').textContent=(data.native_hosts || []).map(h=>`${h.host}: heartbeat ${age(h.heartbeat)}`).join(' · ') || 'No native host registered';
  const jobs=$('native-jobs');jobs.replaceChildren();
  for (const job of data.host_jobs || []) {
    const item=node('article','operator-item');let result={};try{result=JSON.parse(job.result || '{}');}catch{}
    item.append(node('h3','',job.template),node('span',`badge ${job.state}`,words(job.state)),node('p','muted',`${job.id} · updated ${age(job.updated)}`));
    if (result.hands!=null) item.append(node('p','',`${result.episodes || 0} episodes · ${result.hands} hands · ${result.learning_steps || 0} updates · ${result.memory?.device || 'device pending'}`));
    jobs.append(item);
  }
  if (!(data.host_jobs || []).length) jobs.append(node('p','empty','No native jobs requested. Only operator-configured templates can run.'));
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
  const milestones=data.milestones || [];
  const effective=data.tasks.filter(t=>!['superseded','deferred'].includes(data.dispositions?.[t.id]?.disposition));
  const done = effective.filter(t => ['accepted','integrated'].includes(t.state));
  const attention = effective.filter(t => ['changes_requested','failed','blocked'].includes(t.state));
  $('running').textContent=outstanding.length; $('running-detail').textContent=`${active.filter(e=>e.state==='queued').length} queued for capacity`;
  $('review-count').textContent=reviewed.length; $('completed').textContent=milestones.length ? milestones.filter(m=>m.state==='complete').length : done.length;
  $('completed-label').textContent=milestones.length?'Milestones complete':'Accepted tasks';
  $('completed-detail').textContent=milestones.length ? `Of ${milestones.length} product milestones` : `Of ${data.tasks.length} recorded tasks; no milestone ledger`;
  $('attention').textContent=attention.length+(data.operator_requests || []).length+milestones.filter(m=>m.state==='blocked').length;
  const plan = data.tasks.find(t=>t.kind==='plan' && t.state==='awaiting_review');
  $('summary').textContent=plan ? 'The plan is in review. Implementation begins after acceptance.' : active.length ? `${active.length} outstanding requests across your team. Inspect recent activity below.` : data.tasks.some(t=>!completedStates.has(t.state)) ? 'Unfinished work has no outstanding request. Check the latest events.' : 'The coordinator is ready. No outstanding requests.';
  $('team-description').textContent=`${data.agents.filter(a=>['planner','worker','reviewer'].includes(a.role) && a.active).length} model agents · ${data.agents.filter(a=>a.role==='operator').length} operator identity`;
  if (!selectedTask && data.tasks.length) selectedTask=data.tasks.find(t=>!completedStates.has(t.state))?.id || data.tasks[0].id;
  if ((data.operator_requests || []).length) $('summary').textContent='Waiting for an operator decision. Read the request below.';
  else if(data.workflow_paused) $('summary').textContent='Admission is paused. Existing turns may be draining; no new requests will start.';
  else if((data.host_jobs || []).some(j=>['queued','claimed','running'].includes(j.state))) $('summary').textContent='A native Mac job is progressing while model agents can remain idle.';
  else if(milestones.some(m=>m.state==='blocked')) $('summary').textContent='A product milestone is blocked. Its evidence and next action are recorded below.';
  else if(milestones.length && milestones.every(m=>['complete','deferred'].includes(m.state))) $('summary').textContent='Recorded milestones are complete. Deferred work remains separately recorded.';
  renderControls(data); renderAgents(data); renderTasks(data); renderEvents(data);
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
    if (!data.available || data.native_unavailable) chatBusy = true;
    if(data.native_unavailable) $('chat-status').textContent='Native session unavailable; showing saved conversation';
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

let historyAgent = null, historySession = null, historyCursor = null, historyRequest = 0, historyMessages = [];
const number = value => Number(value || 0).toLocaleString();
const durationLabel = value => value == null ? 'Unavailable' : `${value.toFixed(2)}s`;
function usageLabel(usage) {
  return usage ? `${number(usage.total)} total tokens · Input ${number(usage.input)} · Cached ${number(usage.cached)} · Cache write ${number(usage.cache_write)} · Output ${number(usage.output)} · Thinking ${number(usage.reasoning)}` : 'Token usage unavailable';
}
async function loadHistory(older = false) {
  const request = ++historyRequest;
  const params = new URLSearchParams({agent: historyAgent});
  if (historySession) params.set('session', historySession);
  if (older && historyCursor) params.set('cursor', historyCursor);
  $('history-refresh').disabled = true; $('history-more').disabled = true;
  if (!older) $('history-messages').replaceChildren(node('p', 'muted', 'Loading history…'));
  try {
    const response = await fetch(`/api/history?${params}`, {cache: 'no-store'});
    if (!response.ok) throw new Error('History request failed');
    const data = await response.json();
    if (request !== historyRequest) return;
    historySession = data.session || null; historyCursor = data.next_cursor || null;
    const select = $('history-session'); select.replaceChildren();
    for (const session of data.sessions || []) {
      const option = node('option', '', `${new Date(session.created * 1000).toLocaleString()} · ${session.state} · ${session.id}`);
      option.value = session.id; option.selected = session.id === historySession; select.append(option);
    }
    $('history-usage').textContent = usageLabel(data.usage);
    if (data.error) throw new Error(data.error);
    if (!older) $('history-messages').replaceChildren();
    if (!older) historyMessages = [];
    const known = new Set(historyMessages.map(m => m.id));
    historyMessages.push(...(data.messages || []).filter(m => !known.has(m.id)));
    renderHistoryTurns();
    if (!(data.sessions || []).length) $('history-messages').append(node('p', 'muted', 'No model session history for this agent.'));
    $('history-more').hidden = !historyCursor;
  } catch (error) {
    if (request === historyRequest) $('history-messages').append(node('p', 'error', error.message));
  } finally {
    if (request === historyRequest) { $('history-refresh').disabled = false; $('history-more').disabled = false; }
  }
}
function renderHistoryTurns() {
  const turns = summarizeHistory(historyMessages);
  $('history-messages').replaceChildren();
  for (const turn of turns) {
    const item = node('article', 'history-message');
    const stamp = (turn.prompt || turn.responses[0])?.created;
    item.append(node('h3', '', `${turn.prompt ? 'Prompt turn' : 'Partial turn · load older messages for its prompt'} · ${stamp ? new Date(stamp > 1e11 ? stamp : stamp * 1000).toLocaleString() : 'Time unavailable'}`));
    item.append(node('p', 'history-totals', `${turn.hasUsage ? usageLabel(turn.usage) : 'Usage not yet available'}${turn.partial ? ' · Partial metrics' : ''}`));
    item.append(node('p', 'muted', `${turn.responses.length} model responses · Model including thinking ${durationLabel(turn.modelSeconds)} · Summed response elapsed ${durationLabel(turn.elapsedSeconds)}${turn.elapsedPartial ? ' (incomplete)' : ''}`));
    if (turn.prompt) { item.append(node('h4', '', 'Prompt'), node('pre', 'history-text', turn.prompt.text || 'Prompt text unavailable')); }
    for (const message of turn.responses) {
      const details = node('details', 'history-step');
      const label = message.tools?.length ? `Tool action · ${message.tools.map(t=>t.name).join(', ')}` : message.text ? 'Text response' : 'Thinking / model step';
      details.append(node('summary', '', `${label} · ${message.usage ? number(message.usage.total) + ' tokens' : 'Usage pending'} · Model ${durationLabel(message.model_seconds)}`));
      if (message.text) details.append(node('pre', 'history-text', message.text));
      for (const tool of message.tools || []) {
        details.append(node('p','muted', `${tool.name} · ${tool.status || 'pending'} · ${durationLabel(tool.seconds)}`));
        details.append(node('pre','history-text', tool.arguments || '{}'));
        if (tool.arguments_truncated) details.append(node('p','muted','Arguments truncated at 12,000 characters.'));
      }
      if (!message.text && !message.tools?.length) details.append(node('p','muted','No text answer or tool action has been recorded yet.'));
      item.append(details);
    }
    $('history-messages').append(item);
  }
}
function openHistory(agent) {
  historyAgent = agent; historySession = null; historyCursor = null;
  $('agent-history').hidden = false; $('history-title').textContent = `${agent} history`;
  $('agent-history').scrollIntoView({behavior: 'smooth', block: 'start'});
  loadHistory();
}
$('history-close').addEventListener('click', () => { ++historyRequest; $('agent-history').hidden = true; });
$('history-refresh').addEventListener('click', () => loadHistory());
$('history-more').addEventListener('click', () => loadHistory(true));
$('history-session').addEventListener('change', event => { historySession = event.target.value; historyCursor = null; loadHistory(); });
