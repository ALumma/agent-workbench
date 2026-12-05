'use strict';
// Render a useful Markdown subset, escaping all source HTML and restricting links.
function markdownHTML(source) {
  const escape = text => String(text).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
  function inline(text) {
    const saved = [];
    const stash = html => `\u0000${saved.push(html)-1}\u0000`;
    text = text.replace(/`([^`]+)`/g, (_,code)=>stash(`<code>${escape(code)}</code>`));
    text = text.replace(/\[([^\]]+)\]\(([^\s)]+)\)/g, (_,label,url)=> {
      const safe = /^(https?:\/\/|mailto:|#)/i.test(url);
      return stash(safe ? `<a href="${escape(url)}" target="_blank" rel="noopener noreferrer">${escape(label)}</a>` : escape(label));
    });
    text = escape(text).replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>').replace(/__([^_]+)__/g,'<strong>$1</strong>')
      .replace(/\*([^*\n]+)\*/g,'<em>$1</em>').replace(/\b_([^_\n]+)_\b/g,'<em>$1</em>').replace(/~~([^~]+)~~/g,'<del>$1</del>');
    return text.replace(/\u0000(\d+)\u0000/g, (_,i)=>saved[Number(i)] || '');
  }
  const lines = String(source || '').replaceAll('\r\n','\n').split('\n');
  let i = 0;
  const cell = line => line.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(s=>s.trim());
  function blocks(indent=0) {
    let html = '';
    while (i < lines.length) {
      let line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (indent && line.search(/\S/) < indent) break;
      line = line.slice(indent);
      const fence = line.match(/^\s*(`{3,}|~{3,})(.*)$/);
      if (fence) {
        i++; const code=[];
        while(i<lines.length && !lines[i].trim().startsWith(fence[1])) code.push(lines[i++].slice(indent));
        if(i<lines.length)i++;
        html += `<pre><code>${escape(code.join('\n'))}</code></pre>`; continue;
      }
      if(i+1<lines.length && /^(?:===+|---+)\s*$/.test(lines[i+1].trim())) {
        const level=lines[i+1].trim()[0]==='='?1:2;html+=`<h${level}>${inline(line)}</h${level}>`;i+=2;continue;
      }
      const heading=line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
      if(heading){html+=`<h${heading[1].length}>${inline(heading[2])}</h${heading[1].length}>`;i++;continue;}
      if(/^\s*(---+|\*\*\*+|___+)\s*$/.test(line)){html+='<hr>';i++;continue;}
      if(line.startsWith('>')){
        const quoted=[];
        while(i<lines.length && lines[i].slice(indent).startsWith('>'))quoted.push(lines[i++].slice(indent).replace(/^> ?/,''));
        html+=`<blockquote>${markdownHTML(quoted.join('\n'))}</blockquote>`;continue;
      }
      if(line.includes('|') && i+1<lines.length && /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[i+1])){
        html+='<div class="markdown-table"><table><thead><tr>'+cell(line).map(c=>`<th>${inline(c)}</th>`).join('')+'</tr></thead><tbody>';i+=2;
        while(i<lines.length && lines[i].includes('|') && lines[i].trim())html+='<tr>'+cell(lines[i++]).map(c=>`<td>${inline(c)}</td>`).join('')+'</tr>';
        html+='</tbody></table></div>';continue;
      }
      const list=line.match(/^(\s*)([-+*]|\d+[.)])\s+(.+)$/);
      if(list){
        const ordered=/\d/.test(list[2]), tag=ordered?'ol':'ul', level=indent+list[1].length;
        html+=`<${tag}${ordered?` start="${parseInt(list[2],10)}"`:''}>`;
        while(i<lines.length){
          const match=lines[i].match(/^(\s*)([-+*]|\d+[.)])\s+(.+)$/);
          if(!match || match[1].length!==level || /\d/.test(match[2])!==ordered)break;
          let body=match[3];
          const check=body.match(/^\[([ xX])\]\s+(.*)$/);
          html+='<li>'+(check?`<input type="checkbox" disabled${check[1]!==' '?' checked':''}> ${inline(check[2])}`:inline(body));i++;
          if(i<lines.length && lines[i].trim() && lines[i].search(/\S/)>level)html+=blocks(level+2);
          html+='</li>';
        }
        html+=`</${tag}>`;continue;
      }
      const paragraph=[line];i++;
      while(i<lines.length && lines[i].trim() && !/^\s*(#{1,6}\s|>|`{3}|~{3}|[-+*]\s|\d+[.)]\s)/.test(lines[i]) && (!indent || lines[i].search(/\S/)>=indent))paragraph.push(lines[i++].slice(indent));
      html+='<p>'+inline(paragraph.join('\n')).replace(/  \n/g,'<br>')+'</p>';
    }
    return html;
  }
  return blocks();
}
function markdownView(text, className='') {
  const container=document.createElement('div');container.className=`markdown-content ${className}`;
  container.innerHTML=markdownHTML(text);
  return container;
}
function readableContent(text, className='') {
  const container=document.createElement('div');container.className=`readable-content ${className}`;
  const button=document.createElement('button');button.className='source-toggle';button.type='button';button.textContent='View Markdown source';
  const rendered=markdownView(text), raw=document.createElement('pre');raw.className='history-text';raw.textContent=text;raw.hidden=true;
  button.onclick=()=>{raw.hidden=!raw.hidden;rendered.hidden=!raw.hidden;button.textContent=raw.hidden?'View Markdown source':'View rendered text';};
  container.append(button,rendered,raw);return container;
}
if(typeof module!=='undefined')module.exports={markdownHTML};
function toolOutputView(tool) {
  const text=tool.output || '';
  if(inputSegments(text).some(s=>s.kind==='data'))return inputContent(text);
  if (/\.md(?:["'\s:]|$)/i.test(tool.arguments || '') || /^(?:#{1,6} |```|> |[-*] \[[ xX]\])/m.test(text)) return readableContent(text,'tool-output');
  const pre=document.createElement('pre');pre.className='history-text tool-output';pre.textContent=text;return pre;
}

// Coordinator prompts may end in a JSON context package after prose instructions.
function inputSegments(text) {
  text=String(text ?? '');
  const parse=value=>{try{const result=JSON.parse(value);return result && typeof result==='object'?result:null;}catch{return null;}};
  const whole=parse(text);
  if(whole)return [{kind:'data',value:whole}];
  const fenced=/^```(?:json)?\s*\n([\s\S]*?)\n```\s*$/gm;
  let match;
  while((match=fenced.exec(text))) {
    const data=parse(match[1]);
    if(data)return [...inputSegments(text.slice(0,match.index)),{kind:'data',value:data},...inputSegments(text.slice(fenced.lastIndex))];
  }
  const starts=/^[ \t]*[\[{]/gm;
  while((match=starts.exec(text))) {
    const data=parse(text.slice(match.index));
    if(data)return [...inputSegments(text.slice(0,match.index)),{kind:'data',value:data}];
  }
  return text.trim()?[{kind:'markdown',value:text}]:[];
}
function structuredValue(value,depth=0) {
  const root=document.createElement('div');root.className='structured-value';
  if(depth>12){const raw=document.createElement('pre');raw.className='history-text';raw.textContent=JSON.stringify(value,null,2);root.append(raw);return root;}
  if(typeof value==='string') {
    for(const segment of inputSegments(value))root.append(segment.kind==='data'?structuredValue(segment.value,depth+1):markdownView(segment.value));
    if(!value)root.textContent='Empty';
  } else if(Array.isArray(value)) {
    if(!value.length){root.classList.add('muted');root.textContent='None';}
    for(const [index,item] of value.entries()) {
      const card=document.createElement('section');card.className='structured-item';
      if(item && typeof item==='object'){
        const label=document.createElement('div');label.className='structured-item-title';label.textContent=item.title || item.id || item.name || `Item ${index+1}`;card.append(label);
      }
      card.append(structuredValue(item,depth+1));root.append(card);
    }
  } else if(value && typeof value==='object') {
    const fields=document.createElement('dl');fields.className='structured-fields';
    for(const [key,item] of Object.entries(value)) {
      const title=document.createElement('dt');title.textContent=key.replace(/_/g,' ').replace(/([a-z])([A-Z])/g,'$1 $2').replace(/^./,c=>c.toUpperCase());
      const body=document.createElement('dd');body.append(structuredValue(item,depth+1));fields.append(title,body);
    }
    root.append(fields);
  } else {root.textContent=value===null?'Not provided':typeof value==='boolean'?(value?'Yes':'No'):String(value);}
  return root;
}
function inputContent(text) {
  const segments=inputSegments(text);
  if(!segments.some(s=>s.kind==='data'))return readableContent(text);
  const wrapper=document.createElement('div');wrapper.className='readable-content structured-content';
  const button=document.createElement('button');button.type='button';button.className='source-toggle';button.textContent='View original input';
  const rendered=document.createElement('div');
  for(const segment of segments)rendered.append(segment.kind==='data'?structuredValue(segment.value):markdownView(segment.value));
  const raw=document.createElement('pre');raw.className='history-text';raw.textContent=text;raw.hidden=true;
  button.onclick=()=>{raw.hidden=!raw.hidden;rendered.hidden=!raw.hidden;button.textContent=raw.hidden?'View original input':'View readable input';};
  wrapper.append(button,rendered,raw);return wrapper;
}
if(typeof module!=='undefined')module.exports.inputSegments=inputSegments;
