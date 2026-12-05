"""Browser-level fixture checks; does not contact the team server or move funds.
Install playwright and Chromium; run python test_ui.py from dashboard/.
"""
from pathlib import Path
import os
from playwright.sync_api import sync_playwright

HTML = Path(__file__).with_name('index.html').read_text()
FIXTURE = r'''<script>
window.__requests=[]; window.__eventStreams=[];
const testStatus={mandate:{limit_usdc:15,budget_usdc:20,allowed_providers:['retrorack.demo']},wanted:{keywords:["levi's 501","carhartt"],sizes:['M','W32']},budget:{budget_usdc:20,committed_usdc:0,remaining_usdc:20},feed_url:'http://localhost:8000/market/'};
window.fetch=async (url,opts={})=>{const path=new URL(url).pathname;window.__requests.push([path,opts.method||'GET']);let body;
if(path==='/health')body={ok:true,verify_url:'http://localhost:8001/verify',tab_base_url:'http://localhost:8000/mock'};
else if(path==='/status')body=testStatus;
else if(path==='/watch')body={watch_id:'w1'};
else if(path==='/watches/w1/stop')body={ok:true};
else if(path==='/market/drop')body={id:1,url:'http://localhost:8000/market/listing/1',title:'Test listing',kind:'malicious'};
else if(path==='/run')body={run_id:'r2'};
else body={events:[],done:false};return {ok:true,status:200,json:async()=>body};};
window.EventSource=class {constructor(url){this.url=url;this.closed=false;window.__eventStreams.push(this)}close(){this.closed=true}send(e){this.onmessage?.({data:JSON.stringify(e)})}};
window.confirm=()=>true;
window.emitFixture=(fragment,seq,step,message,data={})=>{const stream=window.__eventStreams.findLast(s=>s.url.includes(fragment));stream.send({seq,step,message,data,ts:Date.now()/1000})};
</script>'''

def check():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH') or None,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':1440,'height':1000})
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.set_content(HTML.replace("preview:new URLSearchParams(location.search).get('preview')==='1'","preview:true"))
        assert page.locator('.evidence').count()==4
        assert '6.00' in page.locator('#metrics .value').first.inner_text()
        page.locator('#focus-mode').click();assert page.locator('#focus-watch').is_visible()
        page.locator('[data-run="preview-3"]').click();assert 'Payment released' in page.locator('#detail').inner_text()
        page.locator('[data-run="preview-2"]').click();assert 'Full refund confirmed' in page.locator('#detail').inner_text()
        page.locator('#reset-preview').click();assert '20.00' in page.locator('#metrics .value').first.inner_text()
        page.locator('[data-drop="no_ship"]').click();assert 'Full refund confirmed' in page.locator('#detail').inner_text()
        page.locator('[data-drop="clean"]').click();assert '6.00' in page.locator('#metrics .value').first.inner_text()
        page.set_viewport_size({'width':390,'height':844});assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
        assert not errors,errors
        page.close()
        page=browser.new_page(viewport={'width':1440,'height':1000});errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.set_content(HTML.replace('<script>\n\'use strict\';',FIXTURE+'<script>\n\'use strict\';',1))
        page.wait_for_function("document.querySelector('#connection').textContent.includes('Connected')")
        assert 'Simulated payments' in page.locator('#mode').inner_text()
        page.locator('#watch-button').click();page.wait_for_function("window.__eventStreams.length===1")
        page.evaluate("emitFixture('/watches/w1/events',0,'watching','Watcher ready')")
        page.locator('[data-drop="malicious"]').click();page.wait_for_function("window.__requests.some(x=>x[0]==='/market/drop')")
        assert not page.evaluate("window.__requests.some(x=>x[0]==='/run')")
        page.evaluate("emitFixture('/watches/w1/events',1,'listing_matched','Matched',{run_id:'r1',listing:{title:'Test <img src=x onerror=alert(1)>',size:'M',price_usdc:9}})")
        page.wait_for_function("window.__eventStreams.length===2")
        page.evaluate("emitFixture('/runs/r1/events',0,'fetched','Fetched');emitFixture('/runs/r1/events',1,'blocked','Blocked',{stage:'page',hidden_snippets:[{where:'HTML comment',text:'<img src=x onerror=alert(1)>'}]});emitFixture('/runs/r1/events',1,'blocked','Blocked',{stage:'page',hidden_snippets:[]})")
        assert page.locator('.evidence').count()==1
        assert '<img src=x onerror=alert(1)>' in page.locator('.evidence code').inner_text()
        assert page.locator('.evidence img').count()==0
        assert page.locator('#detail .timeline-item').count()==2
        page.locator('#watch-button').click();page.wait_for_function("window.__requests.some(x=>x[0]==='/watches/w1/stop')")
        page.locator('[data-drop="clean"]').click();page.wait_for_function("window.__eventStreams.some(x=>x.url.includes('/runs/r2/events'))")
        page.evaluate("emitFixture('/runs/r2/events',0,'recovery_required','Reconcile',{purchase:{phase:'recovery_required',amount_usdc:14,tab_id:'tab-1',lock_tx:'MOCKexample'},budget:testStatus.budget})")
        assert 'Reconciliation required' in page.locator('#detail').inner_text()
        assert page.locator('[data-drop="clean"]').is_disabled()
        assert page.locator('#detail a[href*="explorer"]').count()==0
        assert not errors,errors
        browser.close()
    print('PASS: offline preview, responsive layout, presentation controls, refund/release, live API fixture, watcher/manual dispatch, SSE deduplication, escaped evidence, recovery lockout, simulated transaction labels.')

if __name__=='__main__':check()
