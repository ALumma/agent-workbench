'use strict';
// Navigation owns presentation only; coordinator remains the source of truth.
const workspaceMain = document.querySelector('main');
const workspaceViews = {};
const workspaceNav = node('nav', 'workspace-nav');
workspaceNav.setAttribute('aria-label', 'Workspace');
const agentNav = node('div', 'agent-nav');
agentNav.setAttribute('aria-label', 'Agent conversations');
const sidebar = document.querySelector('.sidebar');
sidebar.querySelectorAll('.nav,.workspace').forEach(el => el.remove());
sidebar.insertBefore(workspaceNav, sidebar.querySelector('.sidebar-bottom'));
sidebar.insertBefore(agentNav, sidebar.querySelector('.sidebar-bottom'));
for (const [key, label] of [['conversations','Conversations'],['progress','Specification & progress'],['actions','Actions & jobs']]) {
  const view = node('section', 'workspace-view'); view.id = `view-${key}`;
  workspaceViews[key] = view; workspaceMain.append(view);
  const button = node('button', 'workspace-tab', label); button.dataset.view = key;
  button.onclick = () => showWorkspace(key); workspaceNav.append(button);
}
function showWorkspace(key) {
  for (const [id, view] of Object.entries(workspaceViews)) view.hidden = id !== key;
  workspaceNav.querySelectorAll('button').forEach(button => {
    button.classList.toggle('selected', button.dataset.view === key);
    button.setAttribute('aria-current', button.dataset.view === key ? 'page' : 'false');
  });
  document.querySelector('.page-title h1').textContent = {conversations:'Agent conversations',progress:'Specification & progress',actions:'Actions & jobs'}[key];
}
workspaceViews.conversations.append($('agent-history'), $('planner-chat'));
$('agent-history').hidden = false;
$('history-close').hidden = true;
$('chat-messages').hidden = true;
$('planner-chat').querySelector('h2').textContent = 'Message the planner';
const specPanel = node('section', 'panel original-spec');
specPanel.append(node('h2', '', 'Original assignment'), node('p', 'muted', 'Submitted specification documents. The checklist below shows their implementation and review status.'));
const specDocuments = node('div'); specPanel.append(specDocuments);
const progressOverview = node('section', 'panel progress-overview');
workspaceViews.progress.append(progressOverview, document.querySelector('.metrics'), specPanel, $('events'), $('tasks'));
workspaceViews.actions.append($('operator-panel'), document.querySelector('.control-grid'));
for (const selector of ['.activity-panel','.section-heading','#agents','.lower-grid','footer']) document.querySelector(selector).hidden = true;
$('agent-history').querySelector('.chat-subtitle').textContent = 'Full prompts, responses and tool results. Choose any recorded session.';
const conversationControls = node('div', 'conversation-controls');
const loadFull = node('button', '', 'Load entire session');
const jumpLatest = node('button', '', 'Jump to latest');
const transcriptStatus = node('span', 'muted'); transcriptStatus.setAttribute('role','status');
const promptPicker=node('select'); promptPicker.setAttribute('aria-label','Jump to incoming prompt');
const searchHistory = node('input'); searchHistory.type = 'search'; searchHistory.placeholder = 'Find in loaded conversation'; searchHistory.setAttribute('aria-label','Find in loaded conversation');
conversationControls.append(loadFull, jumpLatest, promptPicker, searchHistory, transcriptStatus);
promptPicker.onchange=()=>{ const target=document.getElementById(promptPicker.value); if(target){searchHistory.value='';filterConversation();target.scrollIntoView({block:'start',behavior:'smooth'});} };
let promptSignature='';
$('history-messages').before(conversationControls);
let loadingFull = false, pollingHistory = false;
function filterConversation() {
  const query = searchHistory.value.toLowerCase();
  for (const item of $('history-messages').children) item.hidden = Boolean(query) && !item.textContent.toLowerCase().includes(query);
}
searchHistory.oninput = filterConversation;
jumpLatest.onclick = () => { searchHistory.value=''; filterConversation(); $('history-messages').scrollTop = $('history-messages').scrollHeight; };
loadFull.onclick = async () => {
  if (loadingFull) { loadingFull = false; return; }
  loadingFull = true; loadFull.textContent = 'Stop loading';
  const agent = historyAgent, session = historySession;
  while (loadingFull && historyCursor && agent === historyAgent && session === historySession) {
    const cursor = historyCursor;
    await loadHistory(true);
    transcriptStatus.textContent = `${historyMessages.length} messages loaded`;
    if (cursor === historyCursor) break; // Failed request or non-advancing cursor.
  }
  loadingFull = false; loadFull.textContent = 'Load entire session';
  transcriptStatus.textContent = historyCursor ? `${historyMessages.length} messages loaded · More available` : `${historyMessages.length} messages · Beginning of session reached`;
  filterConversation();
};
async function chooseConversation(agent) {
  loadingFull = false;
  historyAgent = agent; historySession = null; historyCursor = null; historyMessages = [];
  searchHistory.value = ''; transcriptStatus.textContent = '';
  $('history-title').textContent = agent;
  $('planner-chat').hidden = agent !== 'planner';
  showWorkspace('conversations'); updateWorkspace();
  await loadHistory(); jumpLatest.click();
}
let lastSpec = '';
function updateWorkspace() {
  const prompts=historyMessages.filter(m=>m.role==='user').sort((a,b)=>(a.created||0)-(b.created||0));
  const signature=prompts.map(m=>m.id).join(',');
  if(signature!==promptSignature){
    promptSignature=signature;promptPicker.replaceChildren(node('option','','Jump to incoming prompt…'));
    for(const prompt of prompts){
      const option=node('option','',`${new Date(prompt.created>1e11?prompt.created:prompt.created*1000).toLocaleString()} · ${(prompt.text||'Prompt').replace(/\s+/g,' ').slice(0,90)}`);
      option.value='prompt-'+prompt.id;promptPicker.append(option);
    }
  }
  if (!snapshot) return;
  agentNav.replaceChildren(node('h2', '', 'Agents'));
  for (const agent of snapshot.agents.filter(a => ['planner','worker','reviewer'].includes(a.role))) {
    const run = snapshot.executions.find(e => e.agent === agent.id && activeStates.has(e.state));
    const button = node('button', 'agent-link');
    button.classList.toggle('selected', agent.id === historyAgent);
    button.append(node('strong','',agent.id), node('span',run ? 'agent-running' : 'muted',run ? words(run.state) : 'idle'));
    button.onclick = () => chooseConversation(agent.id); agentNav.append(button);
  }
  const blocks = snapshot.checklist?.blocks || [];
  const counts = {'Done':0,'In progress':0,'In review':0,'Not started':0};
  for (const block of blocks) counts[taskProgress(block)]++;
  progressOverview.replaceChildren(node('h2','',`${counts.Done} of ${blocks.length} planned items complete`));
  const bar = node('progress'); bar.max = blocks.length || 1; bar.value = counts.Done; bar.setAttribute('aria-label','Completed planned items');
  progressOverview.append(bar, node('p','muted', Object.entries(counts).map(([key,value])=>`${value} ${key.toLowerCase()}`).join(' · ')));
  const specs = snapshot.checklist?.specifications || [];
  const encoded = JSON.stringify(specs);
  if (encoded !== lastSpec) {
    lastSpec = encoded; specDocuments.replaceChildren();
    for (const spec of specs) {
      const details = node('details'); details.open = specs.length === 1;
      details.append(node('summary','',spec.name),readableContent(spec.text,'spec-text')); specDocuments.append(details);
    }
    if (!specs.length) specDocuments.append(node('p','muted','No saved specification document is available. The current plan and mapped requirements are shown below.'));
  }
}
async function pollConversation() {
  updateWorkspace();
  if (!historyAgent || !historySession || loadingFull || pollingHistory || $('history-refresh').disabled) return;
  pollingHistory = true;
  const agent = historyAgent, session = historySession, request = historyRequest;
  try {
    const response = await fetch('/api/history?' + new URLSearchParams({agent,session}), {cache:'no-store'});
    if (!response.ok) throw new Error('History refresh failed');
    const data = await response.json();
    if (data.error) throw new Error(data.error);
    if (agent !== historyAgent || session !== historySession || request !== historyRequest) return;
    const box = $('history-messages');
    // Do not replace nodes while reading, selecting text or inspecting tool details.
    const incoming = new Map(historyMessages.map(m => [m.id,m]));
    for (const message of data.messages || []) incoming.set(message.id,message);
    const merged = [...incoming.values()];
    if (JSON.stringify(merged) !== JSON.stringify(historyMessages)) {
      const follow = box.scrollHeight-box.scrollTop-box.clientHeight < 80;
      const top = box.scrollTop;
      const inspecting = new Set([...box.querySelectorAll('.response-inputs[open]')].map(el=>el.dataset.message));
      const closed = new Set([...box.querySelectorAll('.history-step:not([open])')].map(el=>el.dataset.message));
      historyMessages = merged; renderHistoryTurns(); filterConversation();
      box.querySelectorAll('.history-step').forEach(el=>{if(closed.has(el.dataset.message))el.open=false;});
      box.querySelectorAll('.response-inputs').forEach(el=>{if(inspecting.has(el.dataset.message))el.open=true;});
      box.scrollTop = follow ? box.scrollHeight : top;
    }
    $('history-usage').textContent = 'Session totals · ' + usageLabel(data.usage);
    transcriptStatus.textContent = `${historyMessages.length} messages loaded · Updated ${new Date().toLocaleTimeString()}`;
    // Expose newly created sessions without changing what the user is reading.
    for (const item of data.sessions || []) if (![...$('history-session').options].some(o=>o.value===item.id)) {
      const option = node('option','',`${new Date(item.created*1000).toLocaleString()} · ${item.state} · ${item.id}`);
      option.value=item.id; $('history-session').prepend(option);
    }
  } catch (error) { if (agent === historyAgent) transcriptStatus.textContent = error.message; }
  finally { pollingHistory = false; }
}
showWorkspace('conversations');
chooseConversation('planner');
setInterval(pollConversation,5000);
