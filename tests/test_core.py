import os,time,json,pytest,sqlite3
from fastapi.testclient import TestClient
from app.main import app
from app import core
@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv('TWIGGY_DB',str(tmp_path/'test.db'));monkeypatch.setenv('SIM_STEP_SECONDS','1');monkeypatch.delenv('LLM_API_KEY',raising=False)
    with TestClient(app) as c:yield c
def user(c,**p):
    r=c.post('/api/eval/token',json={'city':'Bengaluru','diet':'veg','budget':500,**p});assert r.status_code==200;return {'Authorization':'Bearer '+r.json()['token']}
def tool(c,h,name,**args):
    r=c.post('/mcp',headers={**h,'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':name,'arguments':args}});assert r.status_code==200;return r.json()['result']
def ok(c,h,name,**args):
    r=tool(c,h,name,**args);assert not r.get('isError'),r;return r['structuredContent']
def pick(c,h,**f):return ok(c,h,'search_restaurants',**f)['matches'][0]
def test_seed_and_schema(client):
    c=client;assert c.get('/api/health').json()['dishes']==3000;h=user(c);assert c.post('/mcp',json={}).status_code==401
    r=c.post('/mcp',headers=h,json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}}).json();assert r['result']['protocolVersion']=='2025-11-25'
    r=c.post('/mcp',headers=h,json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).json();assert len(r['result']['tools'])==8;assert all('outputSchema' in x for x in r['result']['tools'])
    assert c.get('/mcp',headers=h).status_code==405
    assert c.post('/mcp',headers=h,json={'jsonrpc':'2.0','method':'notifications/initialized'}).status_code==202
    assert c.post('/mcp',headers={**h,'Origin':'https://evil.invalid'},json={}).status_code==403
@pytest.mark.parametrize('diet,allergen',[('veg','peanut'),('jain','gluten'),('eggetarian','egg'),('nonveg','shellfish')])
def test_filters(client,diet,allergen):
    c=client;h=user(c,diet=diet,allergens=[allergen]);out=ok(c,h,'search_restaurants',max_price=300,max_eta=40,limit=50)
    assert out['matches'];assert all(core.diet_ok(x,diet) and allergen not in x['allergens'] and x['price']<=300 and x['eta_minutes']<=40 for x in out['matches'])
    assert all('description' not in r for r in out['restaurants'])
def test_allergen_diet_closed_and_budget(client):
    c=client;h=user(c,allergens=['peanut']);
    with core.db() as db:
        rs={x['id']:json.loads(x['data']) for x in db.execute('SELECT * FROM restaurants')};ds=[json.loads(x['data']) for x in db.execute('SELECT * FROM dishes')]
    local=[d for d in ds if rs[d['restaurant_id']]['city']=='Bengaluru'];
    for pred in [lambda d:rs[d['restaurant_id']]['is_open'] and 'peanut' in d['allergens'] and d['veg_type']=='veg',lambda d:rs[d['restaurant_id']]['is_open'] and d['veg_type']=='nonveg',lambda d:not rs[d['restaurant_id']]['is_open']]:
        d=next(d for d in local if pred(d));assert tool(c,h,'add_to_cart',dish_id=d['id']).get('isError')
    d=pick(c,h);assert tool(c,h,'add_to_cart',dish_id=d['id'],quantity=50).get('isError');assert not ok(c,h,'view_cart')['items']
def test_confirmation_isolation_stale_replay(client):
    c=client;h=user(c,budget=1000);other=user(c);d=pick(c,h,max_price=300)
    assert tool(c,h,'place_order',confirmation_id='fake').get('isError')
    ok(c,h,'add_to_cart',dish_id=d['id']);p=ok(c,h,'preview_order');assert not ok(c,other,'view_cart')['items'];assert tool(c,other,'place_order',confirmation_id=p['confirmation_id']).get('isError')
    ok(c,h,'add_to_cart',dish_id=d['id'],quantity=2,mode='set');assert tool(c,h,'place_order',confirmation_id=p['confirmation_id']).get('isError')
    p=ok(c,h,'preview_order');o=ok(c,h,'place_order',confirmation_id=p['confirmation_id']);assert o['status']=='PLACED';assert tool(c,h,'place_order',confirmation_id=p['confirmation_id']).get('isError');assert tool(c,other,'track_order',order_id=o['order_id']).get('isError');assert tool(c,other,'cancel_order',order_id=o['order_id']).get('isError');assert ok(c,h,'cancel_order',order_id=o['order_id'])['status']=='CANCELLED'
def test_expiry(client):
    c=client;h=user(c);d=pick(c,h);ok(c,h,'add_to_cart',dish_id=d['id']);p=ok(c,h,'preview_order')
    with core.db(True) as db:db.execute('UPDATE confirmations SET expires=0')
    assert tool(c,h,'place_order',confirmation_id=p['confirmation_id']).get('isError')
def test_double_confirmation(client):
    c=client;h=user(c,budget=6000);d=pick(c,h);q=2000//d['price']+1;ok(c,h,'add_to_cart',dish_id=d['id'],quantity=q);p=ok(c,h,'preview_order');assert p['requires_high_value_confirmation'];a=ok(c,h,'place_order',confirmation_id=p['confirmation_id'],high_value_confirmed=True);assert a['requires_second_confirmation'];assert not c.get('/api/orders',headers=h).json();assert ok(c,h,'place_order',confirmation_id=p['confirmation_id'],high_value_confirmed=True)['order_id']
def test_signup_login_profile(client):
    c=client;p={'city':'Pune','diet':'veg','budget':500,'address':'Test address'};b={'email':'example@test.invalid','password':'StrongPass123','profile':p};assert c.post('/api/auth/signup',json=b).status_code==200;assert c.post('/api/auth/signup',json=b).status_code==400;assert c.post('/api/auth/login',json={'email':b['email'],'password':'wrongpass'}).status_code==400
    t=c.post('/api/auth/login',json={'email':b['email'],'password':b['password']}).json()['token'];h={'Authorization':'Bearer '+t};assert c.get('/api/profile',headers=h).json()['profile']['address']=='Test address';assert c.post('/api/auth/logout',headers=h).status_code==200;assert c.get('/api/cart',headers=h).status_code==401
def test_agent_multiturn(client):
    c=client;h=user(c,budget=1000,allergens=['peanut']);
    def chat(t):return c.post('/api/chat',headers=h,json={'message':t}).json()
    assert chat('something nice')['kind']=='clarification';a=chat('order spicy vegetarian food under 900');assert a['kind']=='preview';assert not c.get('/api/orders',headers=h).json();assert chat('make it two')['kind']=='preview';assert c.get('/api/cart',headers=h).json()['items'][0]['quantity']==2;assert chat('yes')['kind']=='order';assert chat('yes')['kind']=='clarification'
def test_simulator(client):
    c=client;h=user(c);d=pick(c,h);ok(c,h,'add_to_cart',dish_id=d['id']);p=ok(c,h,'preview_order');o=ok(c,h,'place_order',confirmation_id=p['confirmation_id']);
    for step,status in enumerate(core.STAGES):
        with core.db(True) as db:db.execute('UPDATE orders SET created=? WHERE id=?',(time.time()-step-.05,o['order_id']))
        assert ok(c,h,'track_order',order_id=o['order_id'])['status']==status
    assert tool(c,h,'cancel_order',order_id=o['order_id']).get('isError')
def test_session_restrictions_and_reset(client):
    c=client;h=user(c,budget=900)
    a=c.post('/api/chat',headers=h,json={'message':'order something spicy under 300, no peanuts'}).json();assert a['kind']=='preview';p=a['preview'];cart=c.get('/api/cart',headers=h).json();assert cart['budget']==300 and all('peanut' not in x['allergens'] for x in cart['items'])
    with core.db() as db:
        rs={r['id']:json.loads(r['data']) for r in db.execute('SELECT * FROM restaurants')};ds=[json.loads(r['data']) for r in db.execute('SELECT * FROM dishes')]
    d=next(d for d in ds if rs[d['restaurant_id']]['city']=='Bengaluru' and rs[d['restaurant_id']]['is_open'] and d['veg_type']=='veg' and 'peanut' in d['allergens']);assert tool(c,h,'add_to_cart',dish_id=d['id']).get('isError')
    assert c.post('/api/chat/reset',headers=h).status_code==200;assert tool(c,h,'place_order',confirmation_id=p['confirmation_id']).get('isError');assert c.post('/api/chat',headers=h,json={'message':'yes'}).json()['kind']=='clarification'
def test_concurrent_confirmation_single_order(client):
    from concurrent.futures import ThreadPoolExecutor
    c=client;h=user(c);d=pick(c,h);ok(c,h,'add_to_cart',dish_id=d['id']);p=ok(c,h,'preview_order');
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:tool(c,h,'place_order',confirmation_id=p['confirmation_id']),range(2)))
    assert sum(not r.get('isError') for r in results)==1;assert len(c.get('/api/orders',headers=h).json())==1
