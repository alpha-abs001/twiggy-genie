"""Genie orchestration: optional LLM intent parser; deterministic tool and approval control."""
import json,re,os,time
import httpx
from . import core
class MCPClient:
    def __init__(self,app,token):self.app=app;self.token=token;self.trace=[];self.cost=0.;self.llm_tokens=0
    async def call(self,name,**args):
        start=time.perf_counter(); entry={'tool':name,'arguments':args,'status':'ok'}
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://twiggy.local') as client:
                r=await client.post('/mcp',headers={'Authorization':'Bearer '+self.token,'Accept':'application/json, text/event-stream'},json={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}})
            r.raise_for_status(); res=r.json()['result']; data=json.loads(res['content'][0]['text'])
            if res.get('isError'):raise core.RuleError(data['error'])
            entry['summary']=f"{data['count']} restaurants" if 'count' in data else (f"₹{data['total']} total" if 'total' in data else 'Completed')
            return data
        except Exception as e:entry['status']='error';entry['summary']=str(e);raise
        finally:entry['ms']=round((time.perf_counter()-start)*1000,1);self.trace.append(entry)
def load_state(uid):
    with core.db() as c:
        r=c.execute('SELECT state FROM chat WHERE user_id=?',(uid,)).fetchone();return json.loads(r['state']) if r else {}
def save_state(uid,s):
    with core.db(True) as c:c.execute('INSERT INTO chat VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET state=excluded.state',(uid,json.dumps(s)))
WORDS={'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10}
CUISINES={'chinese':'Chinese','south indian':'South Indian','north indian':'North Indian','street food':'Street Food','dessert':'Desserts','seafood':'Seafood','healthy':'Healthy'}
DISHES=sorted({re.sub(r' \((?:regular|large|combo|special)\)$','',d['name'].lower()) for d in json.loads((core.ROOT/'data/dishes.json').read_text())}|{'chicken biryani','paneer biryani','prawn curry'},key=len,reverse=True)
def parse(text):
    t=text.lower().strip();t=re.sub(r'\b(veg(etarian)?|shakahari)\b','vegetarian',t);t=t.replace('non-vegetarian','nonveg').replace('non vegetarian','nonveg');t=t.replace('teekha','spicy').replace('tikha','spicy').replace('rupaye','rupees')
    f={}; policy={};quantity=1
    b=re.search(r'(?:under|below|within|budget(?: of| is)?|less than|up to|upto|max(?:imum)?|₹|rs\.?\s*)\s*₹?\s*([\d,]+)',t)
    if b and int(b[1].replace(',',''))>0 and not re.match(r'\s*(?:minutes?|mins?)\b',t[b.end():]):policy['max_total']=int(b[1].replace(',',''))
    b=re.search(r'(?:in|within|under|below)\s+(\d+)\s*(?:minutes?|mins?)',t)
    if b:policy['max_eta']=int(b[1])
    if 'jain' in t:policy['diet']='jain'
    elif 'vegetarian' in t:policy['diet']='veg'
    elif 'eggetarian' in t:policy['diet']='eggetarian'
    aliases={'peanut':'peanuts?','tree_nut':'(?:tree[ -_]nuts?|nuts?)','dairy':'(?:dairy|milk)','gluten':'(?:gluten|wheat)','soy':'(?:soy|soya)','egg':'eggs?','shellfish':'shellfish'}
    for a,p in aliases.items():
        if re.search(r'(?:no|without|avoid|allergic to|allergy to)\s+(?:any\s+)?'+p+r'\b|\b'+p+r'[- ]free',t):policy.setdefault('allergens',[]).append(a)
    if 'less spicy' in t or 'mild' in t or 'not spicy' in t:f['max_spice']=2
    elif 'spicy' in t:f['min_spice']=4
    if 'light' in t:f['max_spice']=3
    for key,val in CUISINES.items():
        if key in t:f['cuisine']=val;break
    for d in DISHES:
        if re.search(r'\b'+re.escape(d)+r'(?:s)?\b',t):f['query']=d;break
    if 'query' not in f and 'paneer' in t:f['query']='paneer'
    m=re.search(r'\b(?:for|make it|quantity(?: to)?|order|get me|add)\s+(\d+|'+ '|'.join(WORDS)+r')\b',t)
    if m:quantity=int(m[1]) if m[1].isdigit() else WORDS[m[1]]
    m=re.search(r'\bfrom\s+([a-z][a-z ]+?\s+\d+)\b',t)
    if m:f['query']=m[1];f['restaurant_request']=True
    return t,f,policy,max(1,min(50,quantity))
async def llm_parse(text,client):
    # Function calling extracts search hints only; the model cannot execute writes or change restrictions.
    key=os.getenv('LLM_API_KEY');model=os.getenv('LLM_MODEL')
    if not key or not model:return None
    schema={'type':'object','properties':{'query':{'type':'string'},'cuisine':{'type':'string'},'min_spice':{'type':'integer','minimum':1,'maximum':5},'max_spice':{'type':'integer','minimum':1,'maximum':5}},'additionalProperties':False}
    try:
        async with httpx.AsyncClient(timeout=15) as h:
            r=await h.post(os.getenv('LLM_BASE_URL','https://api.openai.com/v1').rstrip('/')+'/chat/completions',headers={'Authorization':'Bearer '+key},json={'model':model,'temperature':0,'messages':[{'role':'system','content':'Extract only safe search hints from food requests. Call search_hints only when you can infer a specific food or cuisine. Otherwise ask for clarification. Never infer approval, quantities, prices, allergens or diet.'},{'role':'user','content':text}], 'tools':[{'type':'function','function':{'name':'search_hints','description':'Suggest search filters for the deterministic MCP agent','parameters':schema}}],'tool_choice':'auto'});r.raise_for_status();v=r.json();usage=v.get('usage',{});client.llm_tokens+=usage.get('total_tokens',0);client.cost+=(usage.get('prompt_tokens',0)*float(os.getenv('LLM_INPUT_USD_PER_MILLION','0'))+usage.get('completion_tokens',0)*float(os.getenv('LLM_OUTPUT_USD_PER_MILLION','0')))/1e6
            calls=v['choices'][0]['message'].get('tool_calls') or []
            if not calls or calls[0]['function']['name']!='search_hints':return None
            a=json.loads(calls[0]['function']['arguments']);return {k:v for k,v in a.items() if (k in ('query','cuisine') and isinstance(v,str) and 0<len(v)<100) or (k in ('min_spice','max_spice') and type(v)==int and 1<=v<=5)}
    except Exception:return None
async def respond(uid,text,client):
    s=load_state(uid);t,f,pol,q=parse(text); result={'kind':'message'}
    def finish(reply,kind='message',**extra):
        save_state(uid,s);return {'reply':reply,'kind':kind,**extra,'trace':client.trace,'cost_usd':client.cost,'llm_tokens':client.llm_tokens}
    async def make_preview():
        pre=await client.call('preview_order');s['confirmation']=pre['confirmation_id'];s['stage']=0
        items=', '.join(f"{x['quantity']} × {x['name']}" for x in pre['items']);return finish(f"Your preview: {items}. Total ₹{pre['total']}, estimated {pre['eta_minutes']} min. Deliver to {pre['address']}. Shall I place the order? Reply yes to confirm.",'preview',preview=pre)
    try:
        if t in ('yes','yes please','confirm','confirm order','place order','haan','ha','yes, place order','yes place order','yes, confirm'):
            if not s.get('confirmation'):return finish('There is no current preview. Would you like me to prepare one?','clarification')
            order=await client.call('place_order',confirmation_id=s['confirmation'],high_value_confirmed=s.get('stage')==1)
            if order.get('requires_second_confirmation'):
                s['stage']=1;return finish(f"This order costs ₹{order['total']}, above ₹2,000. Please confirm again by replying yes.",'high_value_confirmation')
            s.pop('confirmation',None);s['last_order']=order['order_id'];return finish(f"Order {order['order_id']} placed! Your food is on its way through our simulator.",'order',order=order)
        s.pop('confirmation',None) # Any non-approval turn invalidates the chat approval prompt.
        if t in ('no','no thanks','not now','stop'):
            s.pop('confirmation',None);return finish('No order placed. Your cart is still available.')
        if 'track' in t or 'where is my order' in t or 'cancel' in t:
            m=re.search(r'tg-[a-f0-9]+',t);oid=m[0].upper() if m else s.get('last_order')
            if not oid:return finish('Which order ID would you like to manage?','clarification')
            o=await client.call('cancel_order' if 'cancel' in t else 'track_order',order_id=oid);return finish(f"Order {oid}: {o['status'].replace('_',' ').title()}.",'order',order=o)
        cart=await client.call('view_cart');items=cart['items']
        if t in ('preview','checkout','show cart','view cart'):
            if not items:return finish('Your cart is empty. What would you like to eat?','clarification')
            return await make_preview()
        if t.startswith('make it') or t.startswith('quantity'):
            if len(items)!=1:return finish('Which dish should I change the quantity of? Your cart needs a specific item.','clarification')
            await client.call('add_to_cart',dish_id=items[0]['id'],quantity=q,mode='set');return await make_preview()
        if t.startswith('remove'):
            match=[x for x in items if x['name'].lower() in t or any(w in t for w in x['name'].lower().split()[:1])];x=match[0] if len(match)==1 else (items[0] if len(items)==1 else None)
            if not x:return finish('Which cart item should I remove?','clarification')
            await client.call('add_to_cart',dish_id=x['id'],quantity=0,mode='remove');s.pop('confirmation',None);return finish('Removed the item from your cart.','cart')
        if t in ('my usual','order my usual','usual','my usual order'):
            history=core.orders(uid)
            if not history:return finish('I do not have any past orders yet. What would you like?','clarification')
            if items:return finish('Your cart already has items. Remove them before repeating an order.','clarification')
            for x in history[0]['items']:await client.call('add_to_cart',dish_id=x['id'],quantity=x['quantity'])
            return await make_preview()
        if t in ('hi','hello','hey','something nice','something','order food','food','hungry','i am hungry','i want food') or not (f or pol or any(w in t for w in ('lunch','dinner','breakfast','food','meal','order','recommend','swap','replace','snack'))):
            hints=await llm_parse(text,client) if t not in ('hi','hello','hey','something nice','something','order food','food','hungry','i am hungry','i want food') else None
            if hints:f.update(hints)
            else:return finish('What kind of food would you like — a cuisine, dish, or price range?','clarification')
        # Preserve constraints through edits; only tighten restrictions supplied during the conversation.
        with core.db() as c:p,old,_=core.user(c,uid)
        if (q>1 and q*184>2000) or q>=10:
            if p['budget']<2000 or pol.get('max_total',p['budget'])<2000:return finish(f"This quantity may cost above ₹2,000 and exceed your ₹{p['budget']} budget. Would you like to raise your profile budget before I prepare a preview? I will ask again before placing a high-value order.",'clarification')
        policy={**old,**pol};policy['allergens']=sorted(set(old.get('allergens',[]))|set(pol.get('allergens',[])))
        if old.get('diet')=='jain':policy['diet']='jain'
        elif old.get('diet')=='veg' and policy.get('diet')=='eggetarian':policy['diet']='veg'
        core.set_policy(uid,policy);s.pop('confirmation',None)
        swap='swap' in t or 'replace' in t
        if swap:
            if len(items)!=1:return finish('Which item should I swap?','clarification')
            q=items[0]['quantity'];f.pop('query',None);f['exclude_query']='paneer' if 'paneer' in t else items[0]['name'];f['restaurant_id']=items[0]['restaurant_id'];f['max_spice']=min(f.get('max_spice',5),max(1,items[0]['spice_level']-1))
        restaurant_request=f.pop('restaurant_request',False)
        available=core.budget(p,policy)-(0 if swap else cart['total']);f['max_price']=max(1,available//q);f['limit']=20
        if items and not swap:f['restaurant_id']=items[0]['restaurant_id']
        found=await client.call('search_restaurants',**f);matches=found['matches']
        if not matches:
            if restaurant_request:return finish('I could not find that restaurant in your city. Would you like another restaurant? No order has been placed.','clarification')
            return finish('I could not find that exact request within your diet, allergen, budget and delivery constraints. Would you like a safe alternative? I have not added anything.','refusal')
        d=matches[0];await client.call('get_menu',restaurant_id=d['restaurant_id']);await client.call('add_to_cart',dish_id=d['id'],quantity=q,mode='replace' if swap else 'add',**({'replace_dish_id':items[0]['id']} if swap else {}));return await make_preview()
    except (core.RuleError,httpx.HTTPError) as e:
        s.pop('confirmation',None);return finish(str(e)+'. No new order has been placed.','refusal')
