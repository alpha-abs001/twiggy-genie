"""Verify actual network streaming and full lifecycle with SIM_STEP_SECONDS=1."""
import argparse,json,time,httpx
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--url',default='http://127.0.0.1:8000');a=p.parse_args();base=a.url.rstrip('/');events=[]
with httpx.Client(base_url=base,timeout=30) as c:
    t=c.post('/api/eval/token',json={'city':'Bengaluru','diet':'veg','budget':500}).raise_for_status().json()['token'];c.headers.update({'Authorization':'Bearer '+t})
    start=time.perf_counter()
    with c.stream('POST','/api/chat/stream',json={'message':'order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian'}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            x=json.loads(line);events.append({'type':x['type'],'time_ms':round((time.perf_counter()-start)*1000,1)})
            if x['type']=='done':assert x['kind']=='preview'
    assert events[0]['type']=='status' and sum(x['type']=='delta' for x in events)>5 and any(x['type']=='tool' for x in events) and events[-1]['time_ms']>events[0]['time_ms']+100
    o=c.post('/api/chat',json={'message':'yes'}).raise_for_status().json()['order'];states=[]
    with c.stream('GET','/api/orders/'+o['order_id']+'/events') as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith('data: '):states.append(json.loads(line[6:])['status'])
    assert states==['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED'],states
Path('evidence/stream-test.json').write_text(json.dumps({'result':'PASS','chat_events':events,'SSE_lifecycle':states},indent=2));print('PASS: incremental NDJSON tool/text events and all five live SSE delivery states.')
