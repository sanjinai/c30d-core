// Two pages sharing one Chrome profile and one mocked ESP32. All network traffic is blocked.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const url='http://127.0.0.1:18765/drive';
function mockSocket(){
  const sim=window.sim={opens:0,closes:0,commands:[]};
  window.WebSocket=class{
    constructor(){
      sim.opens++;
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
    }
    close(){
      if(this.readyState===3)return;
      this.readyState=3;sim.closes++;
      setTimeout(()=>this.onclose?.({reason:''}),0);
    }
    send(m){sim.commands.push(m)}
  };
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block'});
    const errors=[];
    ctx.setDefaultTimeout(3000);
    await ctx.routeWebSocket('**/*',s=>{errors.push('Native socket');return s.close()});
    await ctx.route('**/*',r=>{
      if(r.request().url()===url)return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      errors.push(r.request().url());return r.abort();
    });
    await ctx.addInitScript(mockSocket);
    const pages=await Promise.all([ctx.newPage(),ctx.newPage()]);
    await Promise.all(pages.map(p=>{
      p.on('pageerror',e=>errors.push(e.message));
      return p.goto(url);
    }));
    // Either tab can win the race. Only the winner may construct a socket.
    await Promise.all(pages.map(p=>p.click('#connect')));
    await Promise.all(pages.map(p=>p.waitForFunction(
      ()=>sim.opens||document.querySelector('#msg').textContent.includes('另一个'))));
    const [first,second]=(await pages[0].evaluate(()=>sim.opens))?pages:[pages[1],pages[0]];
    await second.locator('#msg').filter({hasText:'另一个'}).waitFor();
    const counts=p=>p.evaluate(()=>[sim.opens,sim.closes]);
    assert.deepEqual(await counts(first),[1,0]);
    assert.deepEqual(await counts(second),[0,0]);
    await first.click('#connect');
    await first.waitForFunction(()=>sim.closes===1);
    await second.waitForTimeout(100);
    assert.deepEqual(await counts(second),[0,0],'Second tab must not auto-connect');
    await second.click('#connect');
    await second.waitForFunction(()=>sim.opens===1);
    assert.deepEqual(await counts(first),[1,1]);
    assert.deepEqual(await counts(second),[1,0]);
    for(const p of pages)assert(await p.evaluate(()=>sim.commands.every(m=>m==='s')));
    assert.deepEqual(errors,[]);
    console.log('PASS one WebSocket across two tabs, second owner only after explicit retry');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
