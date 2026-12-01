'use strict';
function summarizeHistory(messages) {
  const ordered = [...new Map(messages.map(m => [m.id, m])).values()].sort((a,b) => (a.created || 0) - (b.created || 0));
  const turns = []; let turn;
  for (const message of ordered) {
    if (!turn || message.role === 'user') {
      turn = {prompt: message.role === 'user' ? message : null, responses: []}; turns.push(turn);
    }
    if (message.role === 'assistant') turn.responses.push(message);
  }
  for (const turn of turns) {
    turn.usage = {input:0, output:0, reasoning:0, cached:0, cache_write:0, total:0};
    const measured = turn.responses.filter(m => m.usage);
    for (const m of measured) for (const key of Object.keys(turn.usage)) turn.usage[key] += m.usage[key] || 0;
    turn.hasUsage = measured.length > 0;
    turn.partial = !turn.prompt || measured.length < turn.responses.length;
    const sumTime = key => turn.responses.some(m=>m[key]!=null) ? turn.responses.reduce((s,m)=>s+(m[key]||0),0) : null;
    turn.modelSeconds = sumTime('model_seconds');
    turn.elapsedSeconds = sumTime('elapsed_seconds');
    turn.elapsedPartial = turn.responses.some(m=>m.elapsed_seconds==null);
  }
  return turns.reverse();
}
if (typeof module !== 'undefined') module.exports = {summarizeHistory};
