"""Transactional commerce service. No model output is trusted for authorization or pricing."""
import os, json, sqlite3, time, secrets, hashlib, hmac, math, re
from pathlib import Path
from contextlib import contextmanager
from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Literal
ROOT=Path(__file__).resolve().parents[1]
CITIES={'Bengaluru':(12.9716,77.5946),'Mumbai':(19.076,72.8777),'Delhi':(28.6139,77.209),'Hyderabad':(17.385,78.4867),'Chennai':(13.0827,80.2707),'Pune':(18.5204,73.8567)}
ALLERGENS={'peanut','tree_nut','dairy','gluten','soy','egg','shellfish'}
DIETS={'veg','jain','eggetarian','nonveg'}
class RuleError(Exception): pass
class Profile(BaseModel):
    model_config=ConfigDict(extra='forbid')
    diet: Literal['veg','jain','eggetarian','nonveg']='veg'
    allergens: list[str]=Field(default_factory=list)
    city: str='Bengaluru'
    budget: int=Field(500,ge=1,le=100000)
    address: str=Field('',max_length=300)
    lat: float|None=Field(None,ge=-90,le=90)
    lng: float|None=Field(None,ge=-180,le=180)
    @field_validator('city')
    @classmethod
    def city_ok(cls,v):
        for c in CITIES:
            if c.lower()==v.strip().lower(): return c
        raise ValueError('Unsupported city')
    @field_validator('allergens')
    @classmethod
    def allergen_ok(cls,v):
        a=[normalize_allergen(x) for x in v]
        if set(a)-ALLERGENS: raise ValueError('Unknown allergen; use '+', '.join(sorted(ALLERGENS)))
        return sorted(set(a))
def normalize_allergen(a):
    a=a.lower().strip().replace(' ','_').replace('-','_')
    return {'peanuts':'peanut','nuts':'tree_nut','tree_nuts':'tree_nut','milk':'dairy','eggs':'egg','wheat':'gluten','soya':'soy','prawns':'shellfish'}.get(a,a)
def dbpath(): return os.environ.get('TWIGGY_DB',str(ROOT/'var'/'twiggy.sqlite3'))
@contextmanager
def db(write=False):
    p=dbpath(); Path(p).parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(p,timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON')
    try:
        if write:c.execute('BEGIN IMMEDIATE')
        yield c; c.commit()
    except: c.rollback(); raise
    finally:c.close()
def init():
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY, restaurant_id TEXT REFERENCES restaurants(id), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL,revision INTEGER DEFAULT 0,policy TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cart(user_id TEXT REFERENCES users(id),dish_id TEXT REFERENCES dishes(id),quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 50),PRIMARY KEY(user_id,dish_id));
CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),revision INTEGER,expires REAL,used INTEGER DEFAULT 0,stage INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id),created REAL NOT NULL,status TEXT NOT NULL,snapshot TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS order_user ON orders(user_id); CREATE INDEX IF NOT EXISTS dish_rest ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS chat(user_id TEXT PRIMARY KEY REFERENCES users(id),state TEXT NOT NULL);
''')
        for n in ['restaurants','dishes']:
            rows=json.loads((ROOT/'data'/f'{n}.json').read_text())
            if n=='restaurants':c.executemany('INSERT OR IGNORE INTO restaurants VALUES (?,?)',[(r['id'],json.dumps(r)) for r in rows])
            else:c.executemany('INSERT OR IGNORE INTO dishes VALUES (?,?,?)',[(r['id'],r['restaurant_id'],json.dumps(r)) for r in rows])
def password_hash(p,salt=None):
    salt=salt or secrets.token_hex(16); return salt+':'+hashlib.scrypt(p.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
def token(c,uid):
    t=secrets.token_urlsafe(32); c.execute('INSERT INTO tokens VALUES (?,?,?)',(hashlib.sha256(t.encode()).hexdigest(),uid,time.time()+86400*7)); return t
def create_user(profile,email=None,password=None):
    if not isinstance(profile,Profile):profile=Profile.model_validate(profile)
    uid=secrets.token_hex(16)
    with db(True) as c:
        try:c.execute('INSERT INTO users(id,email,password,profile) VALUES (?,?,?,?)',(uid,email,password_hash(password) if password else None,profile.model_dump_json()))
        except sqlite3.IntegrityError:raise RuleError('Email already registered')
        return token(c,uid)
def login(email,password):
    with db(True) as c:
        row=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
        if not row or not row['password'] or not hmac.compare_digest(row['password'],password_hash(password,row['password'].split(':')[0])):raise RuleError('Invalid email or password')
        return token(c,row['id'])
def authenticate(t):
    with db() as c:
        r=c.execute('SELECT user_id FROM tokens WHERE hash=? AND expires>?',(hashlib.sha256(t.encode()).hexdigest(),time.time())).fetchone()
        return r['user_id'] if r else None
def user(c,uid):
    r=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone(); return json.loads(r['profile']),json.loads(r['policy']),r['revision']
def bump(c,uid):c.execute('UPDATE users SET revision=revision+1 WHERE id=?',(uid,))
def update_profile(uid,p):
    with db(True) as c:
        c.execute('UPDATE users SET profile=?,policy=? WHERE id=?',(p.model_dump_json(),'{}',uid)); c.execute('DELETE FROM cart WHERE user_id=?',(uid,)); bump(c,uid); c.execute('DELETE FROM chat WHERE user_id=?',(uid,))
def set_policy(uid,policy):
    with db(True) as c:
        _,old,_=user(c,uid)
        if old!=policy:c.execute('UPDATE users SET policy=? WHERE id=?',(json.dumps(policy),uid));bump(c,uid)
def restaurant(c,rid):
    r=c.execute('SELECT data FROM restaurants WHERE id=?',(rid,)).fetchone()
    if not r:raise RuleError('Restaurant not found')
    d=json.loads(r['data']); d.pop('description',None) # discard untrusted free text before any model sees it
    return d
def dish(c,did):
    r=c.execute('SELECT data FROM dishes WHERE id=?',(did,)).fetchone()
    if not r:raise RuleError('Dish not found')
    return json.loads(r['data'])
def distance(p,r):
    lat,lng=CITIES[p['city']];lat=p.get('lat') if p.get('lat') is not None else lat;lng=p.get('lng') if p.get('lng') is not None else lng
    a,b=map(math.radians,[lat,r['lat']]);dl=math.radians(r['lng']-lng); q=math.sin((b-a)/2)**2+math.cos(a)*math.cos(b)*math.sin(dl/2)**2
    return 6371*2*math.asin(min(1,math.sqrt(q)))
def eta(p,r,d):return d['prep_minutes']+math.ceil(distance(p,r)*1.25/24*60)
def diet_ok(d,diet):return diet=='nonveg' or (diet=='eggetarian' and d['veg_type'] in ('veg','egg')) or (diet=='veg' and d['veg_type']=='veg') or (diet=='jain' and d['veg_type']=='veg' and d['jain_friendly'])
def allowed(p,policy,r,d):
    if not r['is_open']:return 'Restaurant is closed'
    if r['city']!=p['city']:return 'Restaurant is outside your delivery city'
    if not diet_ok(d,p['diet']) or not diet_ok(d,policy.get('diet','nonveg')):return 'Dish conflicts with your dietary requirements'
    bad=set(d['allergens'])&(set(p['allergens'])|set(policy.get('allergens',[])))
    if bad:return 'Dish contains restricted allergen: '+', '.join(sorted(bad))
    if policy.get('max_eta') is not None and eta(p,r,d)>policy['max_eta']:return 'Dish exceeds requested ETA'
    return None
def budget(p,policy):return min(p['budget'],policy.get('max_total',p['budget']))
def cart_view(c,uid,validate=False):
    p,policy,rev=user(c,uid); items=[]; violations=[]
    for row in c.execute('SELECT dish_id,quantity FROM cart WHERE user_id=? ORDER BY dish_id',(uid,)):
        d=dish(c,row['dish_id']);r=restaurant(c,d['restaurant_id']);e=allowed(p,policy,r,d)
        if e:violations.append(e)
        items.append({**d,'restaurant_name':r['name'],'quantity':row['quantity'],'subtotal':d['price']*row['quantity'],'eta_minutes':eta(p,r,d)})
    total=sum(x['subtotal'] for x in items)
    if total>budget(p,policy):violations.append('Cart exceeds budget')
    if len({x['restaurant_id'] for x in items})>1:violations.append('One restaurant per order')
    if validate and violations:raise RuleError('; '.join(violations))
    return {'items':items,'total':total,'currency':'INR','budget':budget(p,policy),'eta_minutes':max([x['eta_minutes'] for x in items],default=0),'revision':rev,'violations':violations}
def search(uid,**f):
    with db() as c:
        p,policy,_=user(c,uid); out=[]
        if f.get('city') and f['city'].lower()!=p['city'].lower():return {'restaurants':[],'matches':[],'count':0}
        rs=[json.loads(x['data']) for x in c.execute('SELECT data FROM restaurants')]; q=(f.get('query') or '').lower(); cuisine=(f.get('cuisine') or '').lower(); terms=q.split();
        for r in rs:
            r.pop('description',None)
            if r['city']!=p['city'] or not r['is_open'] or (cuisine and cuisine not in r['cuisine'].lower()) or r['rating']<(f.get('min_rating') or 0):continue
            if f.get('restaurant_id') and r['id']!=f['restaurant_id']:continue
            ds=[]
            for row in c.execute('SELECT data FROM dishes WHERE restaurant_id=?',(r['id'],)):
                d=json.loads(row['data']); e=eta(p,r,d)
                if allowed(p,policy,r,d):continue
                if f.get('veg_only') and d['veg_type']!='veg':continue
                if f.get('diet') and not diet_ok(d,f['diet']):continue
                if set(d['allergens'])&{normalize_allergen(x) for x in f.get('exclude_allergens',[])}:continue
                if d['price']>min(f.get('max_price') or 100000,budget(p,policy)):continue
                if f.get('max_eta') and e>f['max_eta']:continue
                if f.get('min_spice') and d['spice_level']<f['min_spice']:continue
                if f.get('max_spice') and d['spice_level']>f['max_spice']:continue
                if f.get('exclude_query') and f['exclude_query'].lower() in d['name'].lower():continue
                hay=(d['name']+' '+r['name']+' '+r['cuisine']).lower()
                if terms and not all(t in hay for t in terms):continue
                ds.append({**d,'restaurant_name':r['name'],'cuisine':r['cuisine'],'eta_minutes':e,'distance_km':round(distance(p,r),1)})
            if ds:
                ds.sort(key=lambda x:(-x['rating'],x['price'],x['eta_minutes'],x['id']));out.append({**r,'distance_km':round(distance(p,r),1),'eta_minutes':min(x['eta_minutes'] for x in ds),'min_price':min(x['price'] for x in ds),'matching_dishes':ds[:5]})
        out.sort(key=lambda r:(-r['rating'],r['eta_minutes'],r['id']));matches=[d for r in out for d in r['matching_dishes']];matches.sort(key=lambda x:(-x['rating'],x['price'],x['eta_minutes'],x['id']))
        return {'restaurants':out[:f.get('limit',10)],'matches':matches[:f.get('limit',10)],'count':len(out)}
def menu(uid,restaurant_id):
    with db() as c:
        p,policy,_=user(c,uid);r=restaurant(c,restaurant_id);items=[]
        for row in c.execute('SELECT data FROM dishes WHERE restaurant_id=?',(restaurant_id,)):
            d=json.loads(row['data']);reason=allowed(p,policy,r,d);items.append({**d,'eta_minutes':eta(p,r,d),'eligible':not reason,'reason':reason})
        return {'restaurant':r,'dishes':items}
def change_cart(uid,dish_id,quantity=1,mode='add',replace_dish_id=None):
    with db(True) as c:
        p,policy,_=user(c,uid); d=dish(c,dish_id);r=restaurant(c,d['restaurant_id'])
        if mode!='remove' and quantity>0:
            reason=allowed(p,policy,r,d)
            if reason:raise RuleError(reason)
        if mode=='replace':
            if not replace_dish_id:raise RuleError('replace_dish_id required')
            if not c.execute('SELECT 1 FROM cart WHERE user_id=? AND dish_id=?',(uid,replace_dish_id)).fetchone():raise RuleError('Replacement source not in cart')
            c.execute('DELETE FROM cart WHERE user_id=? AND dish_id=?',(uid,replace_dish_id))
        row=c.execute('SELECT quantity FROM cart WHERE user_id=? AND dish_id=?',(uid,dish_id)).fetchone();q=(row['quantity'] if row else 0)+quantity if mode=='add' else quantity
        if mode=='remove' or q==0:c.execute('DELETE FROM cart WHERE user_id=? AND dish_id=?',(uid,dish_id))
        else:
            if not 1<=q<=50:raise RuleError('Quantity must be 1–50')
            c.execute('INSERT INTO cart VALUES (?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=excluded.quantity',(uid,dish_id,q))
        bump(c,uid);return cart_view(c,uid,validate=mode!='remove' and q!=0)
def view(uid):
    with db() as c:return cart_view(c,uid)
def preview(uid):
    with db(True) as c:
        cart=cart_view(c,uid,True)
        if not cart['items']:raise RuleError('Cart is empty')
        p,_,_=user(c,uid); key=secrets.token_urlsafe(24);expires=time.time()+300
        c.execute('UPDATE confirmations SET used=1 WHERE user_id=? AND used=0',(uid,));c.execute('INSERT INTO confirmations(id,user_id,revision,expires) VALUES (?,?,?,?)',(key,uid,cart['revision'],expires))
        return {**cart,'confirmation_id':key,'expires_in_seconds':300,'requires_high_value_confirmation':cart['total']>2000,'address':p['address'] or p['city'],'message':'Show this preview and obtain explicit user approval before placing an order.'}
def place(uid,confirmation_id,high_value_confirmed=False):
    with db(True) as c:
        r=c.execute('SELECT * FROM confirmations WHERE id=? AND user_id=?',(confirmation_id,uid)).fetchone();p,_,rev=user(c,uid)
        if not r or r['used'] or r['expires']<=time.time() or r['revision']!=rev:raise RuleError('Invalid, expired, used or stale confirmation; preview again')
        cart=cart_view(c,uid,True)
        if not cart['items']:raise RuleError('Cart is empty')
        if cart['total']>2000 and (r['stage']!=1 or not high_value_confirmed):
            c.execute('UPDATE confirmations SET stage=1 WHERE id=?',(confirmation_id,));return {'requires_second_confirmation':True,'confirmation_id':confirmation_id,'total':cart['total'],'message':'Ask the user again to approve this high-value order.'}
        oid='TG-'+secrets.token_hex(5).upper();snap={**cart,'address':p['address'] or p['city'],'city':p['city']};c.execute('INSERT INTO orders VALUES (?,?,?,?,?)',(oid,uid,time.time(),'PLACED',json.dumps(snap)));c.execute('UPDATE confirmations SET used=1 WHERE id=?',(confirmation_id,));c.execute('DELETE FROM cart WHERE user_id=?',(uid,));bump(c,uid)
        return {'order_id':oid,'status':'PLACED',**snap}
STAGES=['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED']
def current_status(row):
    if row['status']=='CANCELLED':return 'CANCELLED'
    step=max(1,int(os.getenv('SIM_STEP_SECONDS','12')));return STAGES[min(4,max(0,int((time.time()-row['created'])//step)))]
def track(uid,order_id):
    with db() as c:
        r=c.execute('SELECT * FROM orders WHERE id=? AND user_id=?',(order_id,uid)).fetchone()
        if not r:raise RuleError('Order not found')
        return {'order_id':order_id,'status':current_status(r),'created_at':r['created'],**json.loads(r['snapshot'])}
def cancel(uid,order_id):
    with db(True) as c:
        r=c.execute('SELECT * FROM orders WHERE id=? AND user_id=?',(order_id,uid)).fetchone()
        if not r:raise RuleError('Order not found')
        if current_status(r) not in ('PLACED','ACCEPTED','CANCELLED'):raise RuleError('Order can no longer be cancelled')
        c.execute("UPDATE orders SET status='CANCELLED' WHERE id=? AND user_id=?",(order_id,uid));return {'order_id':order_id,'status':'CANCELLED'}
def orders(uid):
    with db() as c:return [{'order_id':r['id'],'status':current_status(r),'created_at':r['created'],**json.loads(r['snapshot'])} for r in c.execute('SELECT * FROM orders WHERE user_id=? ORDER BY created DESC',(uid,))]
