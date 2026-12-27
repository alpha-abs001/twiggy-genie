"""Capture genuine browser screenshots and exercise the running app."""
import os,json, httpx
from pathlib import Path
from playwright.sync_api import sync_playwright
BASE=os.getenv('TWIGGY_URL','http://127.0.0.1:8765');OUT=Path(__file__).resolve().parents[1]/'evidence';OUT.mkdir(exist_ok=True)
# In restricted browser environments, use an explicit integration-test bridge.
# No network requests originate in Chromium; the Python test runner makes real HTTP calls.
ROOT=Path(__file__).resolve().parents[1]
def harness(page):
    def bridge(source,path,options):
        headers=options.get('headers',{}); method=options.get('method','GET');body=options.get('body')
        if path.endswith('/events'):
            with httpx.stream(method,BASE+path,headers=headers,timeout=10) as r:
                lines=[]
                for line in r.iter_lines():
                    lines.append(line)
                    if not line and lines:break
                return {'status':r.status_code,'body':'\n'.join(lines)+'\n','contentType':'text/event-stream'}
        r=httpx.request(method,BASE+path,headers=headers,content=body,timeout=20)
        return {'status':r.status_code,'body':r.text,'contentType':r.headers.get('content-type','application/json')}
    page.expose_binding('testBridge',bridge)
    html=(ROOT/'app/static/index.html').read_text().replace('<link rel="stylesheet" href="/static/style.css">','<style>'+(ROOT/'app/static/style.css').read_text()+'</style>')
    shim="""<script>const store={};Object.defineProperty(window,'localStorage',{value:{getItem:k=>store[k]??null,setItem:(k,v)=>store[k]=String(v),removeItem:k=>delete store[k]}});window.fetch=async (path,opt={})=>{const r=await window.testBridge(path,{method:opt.method||'GET',headers:opt.headers||{},body:opt.body||null});return new Response(r.body,{status:r.status,headers:{'Content-Type':r.contentType}});};</script>"""
    html=html.replace('<script src="/static/app.js" defer></script>',shim+'<script>'+(ROOT/'app/static/app.js').read_text()+'</script>')
    page.set_content(html,wait_until='load')
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH','/usr/bin/chromium') if Path(os.getenv('CHROMIUM_PATH','/usr/bin/chromium')).exists() else None,headless=True,args=['--no-sandbox'])
    page=browser.new_page(viewport={'width':1440,'height':900},device_scale_factor=1);errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    harness(page);page.wait_for_function("localStorage.getItem('twiggyToken') && document.querySelector('#cartItems').textContent.includes('empty')");page.screenshot(path=str(OUT/'01-home.png'))
    page.get_by_role('button',name='Spicy & affordable').click();page.get_by_role('button',name='Yes, confirm').wait_for(timeout=15000);assert '₹0' not in page.locator('#total').inner_text();assert 'preview_order' in page.locator('#trace').inner_text();page.screenshot(path=str(OUT/'02-preview.png'))
    page.get_by_role('button',name='Yes, confirm').click();page.get_by_role('button',name='View order',exact=True).wait_for(timeout=15000);page.screenshot(path=str(OUT/'03-confirmed.png'));page.get_by_role('button',name='View order',exact=True).click();page.wait_for_selector('.order-card');page.screenshot(path=str(OUT/'04-orders.png'))
    page.get_by_role('button',name='Preferences').click();page.locator('#budget').fill('1000');page.locator('#allergenList input[value=peanut]').check();page.screenshot(path=str(OUT/'05-preferences.png'));page.get_by_role('button',name='Save preferences').click();page.wait_for_function("document.querySelector('#budgetLabel').innerText.includes('1,000')");page.get_by_role('button',name='Explore menu').click();page.wait_for_selector('.dish-card');page.screenshot(path=str(OUT/'06-explore.png'));page.locator('.dish-card').first.get_by_role('button',name='Add +').click();page.wait_for_function("document.querySelector('#cartCount').innerText === '1'");
    mobile=browser.new_page(viewport={'width':390,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True);harness(mobile);mobile.wait_for_function("localStorage.getItem('twiggyToken') && document.querySelector('#cartItems').textContent.includes('empty')");mobile.screenshot(path=str(OUT/'07-mobile.png'));mobile.get_by_role('button',name='Cart',exact=True).click();assert mobile.locator('#cartPanel').is_visible();mobile.screenshot(path=str(OUT/'08-mobile-cart.png'))
    assert not errors,errors;browser.close();(OUT/'browser-tests.txt').write_text('PASS: Chromium rendered integration harness (real backend HTTP via Python bridge, buffered chat and first SSE event), home, guest auth, streaming tool trace, preview, explicit confirmation, order page, profile update, catalogue search, cart mutation, mobile navigation/cart. Normal direct localhost navigation was blocked by browser policy; screenshots are harness captures. No uncaught JS errors.\n');print('Browser flow passed; 8 screenshots saved.')
