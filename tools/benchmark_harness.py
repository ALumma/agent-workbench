#!/usr/bin/env python3
"""Opt-in isolated OpenCode overhead benchmark; no project agents or tools."""
import argparse
import concurrent.futures
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from coordinator.private_server import PrivateServer
from coordinator.opencode import RequestTimeout
from coordinator.store import uid
from tools.benchmark_inference import reference_text, TASK


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--concurrency',type=lambda s:[int(v) for v in s.split(',')],default=[1,3])
    args=parser.parse_args()
    output=Path(args.output);output.mkdir(parents=True,exist_ok=False)
    records=[]
    with tempfile.TemporaryDirectory(prefix='awb-harness-bench-') as tmp:
        root=Path(tmp)
        config={'providers':{'studio':{'models':{'deepseek-v41-flash':{
            'limit':{'output':512},'body':{'reasoning_effort':'none',
                'chat_template_kwargs':{'enable_thinking':False},'max_tokens':512,'temperature':0}}}}}}
        cfg=root/'opencode.json';cfg.write_text(json.dumps(config));cfg.chmod(0o600)
        with PrivateServer(root,cfg,root) as server:
            adapter=server.adapter;adapter.mcp_config_file=None
            prompt=reference_text(4000)+'\n'+TASK
            for trial in range(args.repeats):
                levels=list(args.concurrency)
                if trial%2:levels.reverse()
                for concurrency in levels:
                    sessions=[]
                    for _ in range(concurrency):
                        session=uid('ses')
                        adapter.api('POST','/api/session',{'id':session,'agent':'build','location':{'directory':str(root)},
                            'model':{'providerID':'studio','id':'deepseek-v41-flash'},
                            'permissions':[{'action':'*','resource':'*','effect':'deny'}]})
                        sessions.append(session)
                    barrier=threading.Barrier(concurrency)
                    def one(session):
                        barrier.wait();start=time.perf_counter()
                        adapter.prompt(session,uid('msg_'),prompt)
                        for _ in range(20):
                            try:adapter.wait(session,timeout=50);break
                            except RequestTimeout:continue
                        else:raise RuntimeError('Native request did not finish')
                        end=time.perf_counter()
                        messages=adapter.messages(session)['data']
                        assistants=[m for m in messages if m.get('type')=='assistant']
                        tokens=[m.get('tokens') or {} for m in assistants]
                        count=sum(t.get('output',0)+t.get('reasoning',0) for t in tokens)
                        tools=sum(p.get('type')=='tool' for m in assistants for p in m.get('content',[]))
                        model_seconds=sum((m.get('time',{}).get('streamed',m.get('time',{}).get('completed',0))-m.get('time',{}).get('created',0))/1000 for m in assistants)
                        row={'model_seconds':model_seconds,'non_model_seconds':end-start-model_seconds,
                             'reported_output_tokens':sum(t.get('output',0) for t in tokens),
                             'reasoning_tokens':sum(t.get('reasoning',0) for t in tokens),
                             'cached_prompt_tokens':sum(t.get('cache',{}).get('read',0) for t in tokens),
                             'trial':trial,'concurrency':concurrency,'start':start,'end':end,'seconds':end-start,
                             'generated_tokens':count,'prompt_tokens':sum(t.get('input',0)+t.get('cache',{}).get('read',0)+t.get('cache',{}).get('write',0) for t in tokens),
                             'assistant_messages':len(assistants),'tool_calls':tools}
                        if tools or not count:raise RuntimeError('Harness request was not a clean generation')
                        return row
                    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                        batch=list(pool.map(one,sessions))
                    records.extend(batch)
                    (output/'requests.json').write_text(json.dumps(records,indent=2))
                    print(json.dumps({'concurrency':concurrency,'trial':trial,
                        'aggregate_tokens_per_second':sum(r['generated_tokens'] for r in batch)/(max(r['end'] for r in batch)-min(r['start'] for r in batch)),
                        'median_seconds':statistics.median(r['seconds'] for r in batch),
                        'prompt_tokens':batch[0]['prompt_tokens'],'tokens_per_request':batch[0]['generated_tokens'],
                        'median_non_model_seconds':statistics.median(r['non_model_seconds'] for r in batch),
                        'reasoning_tokens':sum(r['reasoning_tokens'] for r in batch)}),flush=True)
    print('RESULTS '+str(output),flush=True)


if __name__=='__main__':main()
