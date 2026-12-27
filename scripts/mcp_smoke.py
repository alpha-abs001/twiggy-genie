"""Independent live-network MCP protocol smoke test; no imports from the application."""
import argparse,json,httpx,time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--url',default='http://127.0.0.1:8000');p.add_argument('--output',default='evidence/mcp-http-test.json');a=p.parse_args();base=a.url.rstrip('/');log=[]
with httpx.Client(base_url=base,timeout=20) as c:
    assert c.get('/api/health').json()['dishes']==3000
    t=c.post('/api/eval/token',json={'city':'Bengaluru','diet':'veg','allergens':['peanut'],'budget':500}).raise_for_status().json()['token'];c.headers.update({'Authorization':'Bearer '+t,'Accept':'application/json, text/event-stream'})
    def rpc(method,params=None):
        i=len(log)+1;r=c.post('/mcp',json={'jsonrpc':'2.0','id':i,'method':method,'params':params or {}}).raise_for_status().json();assert r['id']==i and 'result' in r;r=r['result'];log.append({'method':method,'tool':(params or {}).get('name'),'isError':r.get('isError',False)});return r
    def call(name,**args):return rpc('tools/call',{'name':name,'arguments':args})
    assert rpc('initialize',{'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'twiggy-http-smoke','version':'1'}})['protocolVersion']=='2025-11-25'
    assert c.post('/mcp',json={'jsonrpc':'2.0','method':'notifications/initialized'}).status_code==202
    assert len(rpc('tools/list')['tools'])==8
    matches=call('search_restaurants',max_price=300,max_eta=30)['structuredContent']['matches'];assert matches;d=matches[0];assert 'peanut' not in d['allergens'] and d['veg_type']=='veg'
    assert call('get_menu',restaurant_id=d['restaurant_id'])['structuredContent']['dishes'];assert call('place_order',confirmation_id='not-valid')['isError'];assert call('add_to_cart',dish_id=d['id'])['structuredContent']['total']<=300
    assert call('view_cart')['structuredContent']['items'];pre=call('preview_order')['structuredContent'];o=call('place_order',confirmation_id=pre['confirmation_id'])['structuredContent'];assert o['status']=='PLACED';assert call('place_order',confirmation_id=pre['confirmation_id'])['isError'];assert call('track_order',order_id=o['order_id'])['structuredContent']['status']=='PLACED'
    with c.stream('GET','/api/orders/'+o['order_id']+'/events') as stream:
        assert stream.status_code==200;first=next(x for x in stream.iter_lines() if x.startswith('data: '));assert json.loads(first[6:])['order_id']==o['order_id'];log.append({'method':'SSE first event','isError':False})
    assert call('cancel_order',order_id=o['order_id'])['structuredContent']['status']=='CANCELLED'
Path(a.output).parent.mkdir(parents=True,exist_ok=True);Path(a.output).write_text(json.dumps({'result':'PASS','transport':'real HTTP','operations':log},indent=2));print('PASS: independent HTTP MCP client, all eight tools, approval, replay rejection, SSE first event and cancellation.')
