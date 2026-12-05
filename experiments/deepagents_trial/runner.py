#!/usr/bin/env python3
"""Explicit opt-in Deep Agents/LangGraph experiment; never a production coordinator."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from typing import TypedDict

# Dependencies live only in this experiment's dedicated venv.
from deepagents import create_deep_agent, register_harness_profile, HarnessProfile, GeneralPurposeSubagentProfile
from deepagents.backends import FilesystemBackend
from deepagents.middleware.filesystem import FilesystemPermission
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import StateGraph, START, END

HERE=Path(__file__).resolve().parent
ALLOWED={'tools/neural/eval/protocol_freeze.py','tools/neural/eval/test_protocol_freeze.py','docs/neural/validation/protocol-freeze.md'}


def git(root,*args):
    return subprocess.check_output(['git','-C',str(root),*args],text=True,stderr=subprocess.PIPE).strip()


def write_json(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,default=str)+'\n')
    path.chmod(0o600)


def model():
    config=json.loads((Path.home()/'.config/opencode/opencode.json').read_text())
    provider=config['providers']['studio']; settings=provider['settings']
    key=settings['apiKey']
    if key.startswith('{file:') and key.endswith('}'):
        key=Path(key[6:-1]).expanduser().read_text().strip()
    return ChatOpenAI(model=provider['models']['deepseek-v41-flash']['modelID'],
        base_url=settings['baseURL'],api_key=key,temperature=0,max_tokens=8192,
        timeout=900,max_retries=0,streaming=True,stream_usage=True,
        reasoning_effort='medium',extra_body={'chat_template_kwargs':{'enable_thinking':True}},
        disabled_params={'parallel_tool_calls':None})


class Audit(BaseCallbackHandler):
    def __init__(self,root,role):
        self.path=root/'events.jsonl';self.role=role;self.started={}
    def emit(self,event,**fields):
        with self.path.open('a') as f:
            f.write(json.dumps({'at':time.time(),'role':self.role,'event':event,**fields},default=str)+'\n')
        self.path.chmod(0o600)
    def on_chat_model_start(self,serialized,messages,*,run_id,**kwargs):
        self.started[str(run_id)]=time.monotonic()
        self.emit('model_start',call=str(run_id),messages=[[m.model_dump() for m in batch] for batch in messages])
    def on_llm_end(self,response,*,run_id,**kwargs):
        message=response.generations[0][0].message
        self.emit('model_end',call=str(run_id),seconds=time.monotonic()-self.started.pop(str(run_id),time.monotonic()),
                  message=message.model_dump(),usage=getattr(message,'usage_metadata',None),thinking_seconds=None)
    def on_llm_error(self,error,*,run_id,**kwargs):
        self.emit('model_error',call=str(run_id),error_type=type(error).__name__)
    def on_tool_start(self,serialized,input_str,*,run_id,**kwargs):
        self.started[str(run_id)]=time.monotonic()
        self.emit('tool_start',call=str(run_id),name=serialized.get('name'),input=input_str)
    def on_tool_end(self,output,*,run_id,**kwargs):
        self.emit('tool_end',call=str(run_id),seconds=time.monotonic()-self.started.pop(str(run_id),time.monotonic()),output=str(output))


def command_tool(root,workspace,readonly):
    workspace=workspace.resolve()
    scratch=root/'scratch';scratch.mkdir(exist_ok=True)
    def quote(p):return json.dumps(str(p))
    writable=[scratch,Path('/private/tmp'),Path(tempfile.gettempdir()).resolve()]
    if not readonly:writable.append(workspace)
    profile='(version 1)\n(allow default)\n(deny network*)\n(deny file-write*)\n'
    profile+='(allow file-write* '+ ' '.join('(subpath '+quote(p)+')' for p in writable)+' (literal "/dev/null"))\n'
    for p in [Path.home()/'.config',Path.home()/'.ssh',Path.home()/'.local/share/agent-workbench/projects']:
        profile+='(deny file-read* (subpath '+quote(p)+'))\n'
    profile_path=root/('sandbox-'+('readonly' if readonly else 'worker')+'.sb')
    profile_path.write_text(profile)
    @tool
    def run_shell(command:str)->str:
        """Run a shell command in this checkout. Output and time are bounded; no network or writes outside the trial checkout/scratch. Use relative paths for shell commands."""
        env={'PATH':str(Path(sys.executable).parent)+':/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin',
             'HOME':str(scratch),'TMPDIR':str(scratch),'PYTHONDONTWRITEBYTECODE':'1','LANG':'en_US.UTF-8',
             'GIT_TERMINAL_PROMPT':'0','GIT_CONFIG_GLOBAL':'/dev/null'}
        with tempfile.TemporaryFile() as output:
            proc=subprocess.Popen(['/usr/bin/sandbox-exec','-f',str(profile_path),'/bin/sh','-c',command],
                 cwd=workspace,env=env,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
            try:code=proc.wait(timeout=120)
            except BaseException:
                os.killpg(proc.pid,signal.SIGTERM)
                try:proc.wait(timeout=5)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
                raise
            output.seek(0);body=output.read(24000).decode(errors='replace')
        return f'Exit {code}\n{body}'
    return run_shell


def run_agent(root,role,workspace,prompt,extra_tools=()):
    register_harness_profile('openai',HarnessProfile(general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),excluded_tools=frozenset({'execute'})))
    readonly=role!='worker'
    permissions=[FilesystemPermission(operations=['write'],paths=['/**'],mode='deny')] if readonly else [FilesystemPermission(operations=['write'],paths=['/.git','/.git/**'],mode='deny')]
    agent=create_deep_agent(model(),name=role,backend=FilesystemBackend(workspace,virtual_mode=True),
        tools=[command_tool(root,workspace,readonly),*extra_tools],subagents=[],permissions=permissions,
        system_prompt=f'''You are the {role} in a bounded software engineering experiment. Follow the supplied assignment exactly.
Filesystem tool paths are virtual rooted at the checkout; shell paths are relative to the checkout. You have run_shell for tests.
Do not delegate, access credentials, use network services, change Git history, commit, or push. The runner handles commits.
Do not modify tests to conceal a bug or claim test success without running them. Shell writes outside the allowed checkout/scratch are denied.
Finish with a concise report. Do not wait for other agents. This turn performs only the assigned stage.''')
    audit=Audit(root,role);start=time.monotonic()
    audit.emit('stage_start',workspace=str(workspace))
    result=agent.invoke({'messages':[HumanMessage(prompt)]},config={'callbacks':[audit],'recursion_limit':150})
    audit.emit('stage_end',seconds=time.monotonic()-start)
    text=result['messages'][-1].content
    if not isinstance(text,str):text=json.dumps(text)
    return text


class State(TypedDict,total=False):
    assignment:str
    plan:str
    feedback:str
    revision:str
    round:int
    tests_ok:bool
    approved:bool
    status:str


def build_graph(root,checkpointer):
    work=root/'worker';repo=root/'repo';review=root/'review'
    def plan(state):
        print('Stage: planner',flush=True)
        return {'plan':run_agent(root,'planner',repo,state['assignment']+'\nInspect the repository and give a short implementation/test plan. Do not implement.'),'round':0}
    def implement(state):
        print('Stage: worker',flush=True)
        report=run_agent(root,'worker',work,state['assignment']+'\nPLAN:\n'+state['plan']+'\nREVIEW/TEST FEEDBACK:\n'+state.get('feedback','')+'\nImplement and test the requested utility now.')
        changed=set(git(work,'diff','--name-only','HEAD').splitlines())|set(git(work,'ls-files','--others','--exclude-standard').splitlines())
        if changed-ALLOWED:raise RuntimeError('Worker changed files outside the allowed write set')
        if changed:
            subprocess.run(['git','-C',str(work),'add','--',*sorted(changed)],check=True,stdout=subprocess.DEVNULL)
            subprocess.run(['git','-C',str(work),'-c','user.name=Workbench Experiment','-c','user.email=experiment@example.invalid',
                            'commit','-m','Implement protocol freeze trial'],check=True,stdout=subprocess.DEVNULL)
        return {'revision':git(work,'rev-parse','HEAD'),'feedback':report,'round':state['round']+1,'approved':False}
    def tests(state):
        print('Stage: independent acceptance tests',flush=True)
        env={**os.environ,'TRIAL_WORKTREE':str(work),'PYTHONDONTWRITEBYTECODE':'1'}
        command_tool(root,work,True)  # Create the same read-only shell sandbox for independent checks.
        env['TMPDIR']=str(root/'scratch')
        result=subprocess.run(['/usr/bin/sandbox-exec','-f',str(root/'sandbox-readonly.sb'),sys.executable,str(HERE/'acceptance.py')],env=env,capture_output=True,text=True,timeout=120)
        (root/f'acceptance-{state["round"]}.txt').write_text(result.stdout+result.stderr)
        return {'tests_ok':result.returncode==0,'feedback':state['feedback']+'\nIndependent acceptance results:\n'+result.stdout+result.stderr}
    def reviewer(state):
        print('Stage: reviewer',flush=True)
        if review.exists():
            subprocess.run(['git','-C',str(repo),'worktree','remove','--force',str(review)],check=True)
        subprocess.run(['git','-C',str(repo),'worktree','add','--detach',str(review),state['revision']],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        decisions=[]
        @tool
        def submit_review(verdict:str,revision:str,findings:str)->str:
            """Record review of the exact supplied commit. verdict must be approve or changes_requested. Explain findings and test evidence."""
            if verdict not in ('approve','changes_requested') or revision!=state['revision']:
                return 'Rejected: invalid verdict or revision. Use the exact submitted commit.'
            decisions.append({'verdict':verdict,'revision':revision,'findings':findings})
            return 'Review recorded. End your turn.'
        report=run_agent(root,'reviewer',review,state['assignment']+'\nReview commit '+state['revision']+
            '\nCompare against base '+json.loads((root/'manifest.json').read_text())['base']+
            '\nIndependently inspect the diff, run the worker test suite, check edge cases and use submit_review with the exact commit. Do not edit files.\n'+state['feedback'],[submit_review])
        clean=not git(review,'status','--porcelain','--untracked-files=all')
        approved=bool(decisions and decisions[-1]['verdict']=='approve' and clean)
        write_json(root/f'review-{state["round"]}.json',{'decisions':decisions,'report':report,'clean':clean})
        return {'approved':approved,'feedback':json.dumps(decisions)+'\n'+report+('' if clean else '\nReview checkout was modified; approval rejected.')}
    def finish(state):
        if git(work,'rev-parse','HEAD')!=state['revision'] or git(work,'status','--porcelain'):
            raise RuntimeError('Candidate changed after review')
        # Re-run fixed acceptance after review. Never merge into the real project.
        result=tests(state)
        if not result['tests_ok']:raise RuntimeError('Post-review acceptance failed')
        write_json(root/'result.json',{'status':'accepted_trial_only','revision':state['revision'],'rounds':state['round'],'original_workflow_updated':False})
        print('Trial accepted:',state['revision'],flush=True)
        return {'status':'accepted_trial_only'}
    g=StateGraph(State)
    for name,fn in [('plan',plan),('implement',implement),('tests',tests),('review',reviewer),('finish',finish)]:g.add_node(name,fn)
    g.add_edge(START,'plan');g.add_edge('plan','implement');g.add_edge('implement','tests')
    g.add_conditional_edges('tests',lambda s:'review' if s['tests_ok'] else 'implement')
    g.add_conditional_edges('review',lambda s:'finish' if s['approved'] else 'implement')
    g.add_edge('finish',END)
    return g.compile(checkpointer=checkpointer,interrupt_after=['plan'])


def initialize(root,source):
    if (root/'manifest.json').exists():raise RuntimeError('Run already initialized')
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if git(source,'status','--porcelain'):raise RuntimeError('Source checkout must be clean')
    base=git(source,'rev-parse','HEAD')
    subprocess.run(['git','clone','--no-hardlinks','--no-local',str(source),str(root/'repo')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    git(root/'repo','remote','remove','origin')
    git(root/'repo','worktree','add','-b','experiment/protocol-freeze',str(root/'worker'),base)
    write_json(root/'manifest.json',{'base':base,'source':str(source),'created':time.time(),'thread_id':str(uuid.uuid4()),'max_concurrent_model_requests':1})
    (root/'assignment.txt').write_text((HERE/'assignment.txt').read_text())


def probe(root):
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    nonce=uuid.uuid4().hex[:12]
    @tool
    def probe_value()->str:
        """Return the probe value needed for the compatibility check."""
        return nonce
    llm=model();audit=Audit(root,'probe')
    bound=llm.bind_tools([probe_value])
    prompt=HumanMessage('Call probe_value exactly once, then report its returned value. Do not invent it.')
    first=bound.invoke([prompt],config={'callbacks':[audit]})
    if len(first.tool_calls)!=1 or first.tool_calls[0]['name']!='probe_value':raise RuntimeError('Tool-call probe failed')
    last=bound.invoke([prompt,first,ToolMessage(nonce,tool_call_id=first.tool_calls[0]['id'])],config={'callbacks':[audit]})
    if nonce not in str(last.content):raise RuntimeError('Tool-result roundtrip failed')
    result={'streaming':True,'tool_call':True,'tool_result_roundtrip':True,'usage_reported':bool(first.usage_metadata and last.usage_metadata),
            'first_usage':first.usage_metadata,'last_usage':last.usage_metadata,'separate_thinking_seconds':None}
    write_json(root/'probe.json',result);print(json.dumps(result),flush=True)


def main():
    os.umask(0o077)
    os.environ['LANGSMITH_TRACING']='false';os.environ['LANGCHAIN_TRACING_V2']='false'
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['probe','init','run','resume','status'])
    parser.add_argument('--root',type=Path,required=True);parser.add_argument('--source',type=Path)
    a=parser.parse_args();root=a.root.expanduser().resolve()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (root/'runner.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.command=='probe':return probe(root)
        if a.command=='init':return initialize(root,a.source.resolve())
        manifest=json.loads((root/'manifest.json').read_text())
        with SqliteSaver.from_conn_string(str(root/'checkpoints.sqlite')) as saver:
            graph=build_graph(root,saver);config={'configurable':{'thread_id':manifest['thread_id']},'recursion_limit':10000}
            if a.command=='status':
                state=graph.get_state(config);print(json.dumps({'next':state.next,'status':state.values.get('status'),'round':state.values.get('round')}));return
            if a.command=='run' and graph.get_state(config).values:raise RuntimeError('Run exists: use resume')
            graph.invoke({'assignment':(root/'assignment.txt').read_text()} if a.command=='run' else None,config=config)
            state=graph.get_state(config)
            print('Checkpoint next:',state.next,flush=True)

if __name__=='__main__':main()
