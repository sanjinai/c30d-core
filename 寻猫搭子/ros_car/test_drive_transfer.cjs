// One isolated origin per scenario. Real Web Locks and tab messaging, synthetic sockets only.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const url='http://127.0.0.1:18765/drive';

function mockTab(id){
  const sim=window.sim={hidden:false,opens:0,closes:0,finished:0,overlap:false,commands:[]};
  // Headless Chrome may report all tabs visible at once.
  Object.defineProperty(document,'hidden',{get:()=>sim.hidden});
  Object.defineProperty(document,'visibilityState',{get:()=>sim.hidden?'hidden':'visible'});
  let socket,tick=0;
  sim.report=(state='STOP',dt=200)=>{
    tick+=dt;
    const wheel=state==='RUN'?'10,10,10,10':'0,0,0,0';
    socket.onmessage({data:'t T '+tick+' '+state+' tgt='+wheel+' spd='+wheel+
      ' pwm='+wheel+' enc=0,0,0,0'});
  };
  window.WebSocket=class extends EventTarget{
    constructor(){
      super();
      if(localStorage.getItem('test-open-socket'))sim.overlap=true;
      localStorage.setItem('test-open-socket',id);
      sim.opens++;
      socket=this;
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
    }
    send(m){sim.commands.push(m)}
    close(){
      if(this.readyState>=2)return;
      this.readyState=2;
      sim.closes++;
      // A close request is not a disconnected socket. Let the test control
      // the close event and check that another tab cannot slip in first.
      sim.finish=()=>{
        localStorage.removeItem('test-open-socket');
        this.readyState=3;sim.finished++;
        const event=new CloseEvent('close');
        this.onclose?.(event);
        this.dispatchEvent(event);
      };
    }
  };
}

async function scenario(browser,mode){
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
  const errors=[];
  ctx.setDefaultTimeout(3600);
  const [old,next]=await Promise.all([ctx.newPage(),ctx.newPage()]);
  const counts=p=>p.evaluate(()=>[sim.opens,sim.closes,sim.finished]);
  const unchanged=async()=>{
    assert.deepEqual(await counts(old),[1,0,0],mode+' owner released early');
    assert.deepEqual(await counts(next),[0,0,0],mode+' unexpected second socket');
  };
  try{
    await ctx.routeWebSocket('**/*',s=>{errors.push('Unexpected native socket');return s.close()});
    await ctx.route('**/*',r=>{
      if(r.request().url()===url)return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      errors.push(r.request().url());return r.abort();
    });
    await Promise.all([old,next].map(async (p,i)=>{
      p.on('pageerror',e=>errors.push(e.message));
      await p.addInitScript(mockTab,String(i));
      await p.goto(url);
    }));
    await old.click('#connect');
    await old.waitForFunction(()=>sim.opens===1);
    await old.evaluate(()=>{sim.report();sim.report()});
    await old.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    if(mode!=='visible')await old.evaluate(()=>{
      sim.hidden=true;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    if(mode==='running')await old.evaluate(()=>sim.report('RUN'));
    await next.click('#connect');
    const takeover=next.locator('#takeControl');
    await takeover.waitFor();
    assert.match(await takeover.innerText(),/切换到本页/);
    await unchanged();
    await takeover.click();
    await next.waitForTimeout(100);
    await unchanged();
    if(mode==='stationary'){
      // Repeating the last timestamp must not authorize a handoff.
      await old.evaluate(()=>sim.report('STOP',0));
      await next.waitForTimeout(80);
      await unchanged();
      await old.evaluate(()=>sim.report());
      await old.waitForFunction(()=>sim.closes===1);
      await next.waitForTimeout(100);
      assert.deepEqual(await counts(next),[0,0,0],'Second socket opened while first was CLOSING');
      await old.evaluate(()=>sim.finish());
      await next.waitForFunction(()=>sim.opens===1);
      assert.deepEqual(await counts(old),[1,1,1]);
      assert.deepEqual(await counts(next),[1,0,0]);
    }else{
      // A new RUN while waiting for stationary feedback must invalidate
      // that request even if a subsequent STOP arrives normally.
      await old.evaluate(state=>sim.report(state),mode==='visible'?'STOP':'RUN');
      if(mode==='run-in-flight'){
        await next.waitForTimeout(60);
        await old.evaluate(()=>sim.report('STOP'));
      }
      await next.waitForTimeout(250);
      await unchanged();
    }
    for(const p of [old,next]){
      assert(await p.evaluate(()=>!sim.overlap),'Overlapping connections');
      assert(await p.evaluate(()=>sim.commands.every(m=>m==='s')),'Unexpected motion command');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS',mode,mode==='stationary'?'fresh STOP then close event then takeover':'original owner retained');
  }catch(e){
    console.error(mode,await Promise.all([old,next].map(p=>p.evaluate(()=>[document.querySelector('#msg')?.textContent,sim.opens,sim.closes,sim.finished]))),errors);
    throw e;
  }finally{await ctx.close()}
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const results=await Promise.allSettled(['stationary','visible','running','run-in-flight'].map(m=>scenario(browser,m)));
    for(const r of results)if(r.status==='rejected')throw r.reason;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
