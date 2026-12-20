// Offline original console + synthetic C30D feedback only. No physical I/O.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const origin='http://127.0.0.1:18765';

function fakeChassis(mode){
  const sim=window.sim={wire:[],runs:0,stops:0,pause:false};
  let tick=0,active=false;
  window.WebSocket=class {
    constructor(){
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if(sim.pause)return;
        if(sim.burst){
          sim.burst=false;
          this.report(200);
          sim.pause=true;
          // The next STOP was already queued in transit before any new v.
          setTimeout(()=>this.report(1384,true),3);
          return;
        }
        if(active&&mode==='single')return;
        this.report(200);
      },200);
    }
    report(ms,queuedStop=false){
      tick+=ms;
      if(this.readyState!==1)return;
      const run=active&&!queuedStop;
      if(run)sim.runs++;else sim.stops++;
      const w=run?'10,10,10,10':'0,0,0,0';
      const pwm=run?'42,43,44,45':'0,0,0,0';
      const enc=mode==='burst'?'0,0,0,0':'121,122,123,124';
      // Requested speed and effort are nonzero, but no encoder has moved.
      this.onmessage?.({data:'t T '+tick+(run?' RUN':' STOP')+' tgt='+w+
        ' spd=0,0,0,0 pwm='+pwm+' enc='+enc});
    }
    send(msg){
      sim.wire.push({msg,at:performance.now(),stops:sim.stops,runs:sim.runs});
      // One delayed RUN falls inside the 600 ms gap limit on both sides of
      // the 950 ms progress check. This sample alone cannot prove a stall.
      if(mode==='single'&&!active&&msg.startsWith('v ')){
        setTimeout(()=>{if(active)this.report(480)},480);
      }
      active=msg.startsWith('v ');
    }
    close(){this.readyState=3}
  };
}

async function scenario(browser,mode){
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block'});
  const errors=[];
  try{
    await ctx.routeWebSocket('**/*',s=>{errors.push('Native socket');return s.close()});
    await ctx.route('**/*',r=>{
      const url=r.request().url();
      if(url===origin+'/drive')return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if(url===origin+'/agent/forget')return r.fulfill({json:{}});
      errors.push(url);return r.abort();
    });
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(4500);
    await p.addInitScript(fakeChassis,mode);
    await p.goto(origin+'/drive');
    await p.click('#connect');
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    await p.fill('#prompt','前进5cm');
    const preflight=mode==='idle'||mode==='burst';
    if(preflight)await p.evaluate(()=>{sim.pause=true});
    await p.click('#send');
    const card=p.locator('#chat .mission');
    if(preflight)await card.getByText('起步检查').waitFor();
    if(mode==='burst'){
      const initial=await p.evaluate(()=>{sim.burst=true;sim.pause=false;return sim.stops});
      await p.waitForFunction(n=>sim.stops===n+2,initial);
      await p.waitForTimeout(1450);
      assert.equal(await p.evaluate(()=>sim.stops),initial+2);
    }
    await p.locator('#chat .mission[data-stage=ended]').waitFor();
    const oldStops=await p.evaluate(()=>{sim.pause=false;return sim.stops});
    // Restoring the stream and receiving another three STOPs cannot restart motion.
    await p.waitForFunction(n=>sim.stops>=n+3,oldStops);
    const {wire,runs}=await p.evaluate(()=>window.sim);
    assert.equal(await card.getAttribute('data-stage'),'ended');
    assert.deepEqual(errors,[]);
    const report=await card.innerText();
    const first=wire.findIndex(x=>x.msg.startsWith('v '));
    if(preflight){
      assert.equal(first,-1,'Timed-out preflight issued a wheel command');
      assert.equal(runs,0);
      if(mode==='burst')assert.match(report,/积压|超时/);
      else assert.match(report,/未发送行驶指令/);
      console.log('PASS '+mode+' preflight, no v before or after STOP recovery:',report);
      return;
    }
    const stop=wire.findIndex((x,i)=>i>first&&x.msg==='s');
    assert(first>=0&&stop>first,JSON.stringify(wire));
    assert(wire.slice(stop).every(x=>x.msg==='s'),'Automatic restart');
    assert.equal(runs,wire[stop].runs);
    const elapsed=wire[stop].at-wire[first].at;
    assert(elapsed>=920&&elapsed<1200,'Unexpected brake at '+elapsed+' ms');
    for(const keyword of ['RUN','计数','PWM'])assert(report.includes(keyword),report);
    assert(report.includes(runs+' 帧 RUN'));
    assert.match(report,/四轮计数增量\s*-?\d+(?:\/-?\d+){3}/);
    assert.match(report,/PWM\s*-?\d+(?:,-?\d+){3}/);
    if(mode==='single'){
      assert.equal(runs,1);
      assert.match(report,/行驶回传不足/);
      assert.doesNotMatch(report,/Motor|检查车轮|底板已输出/);
    }else{
      assert(runs>=3,'Expected continuous RUN feedback');
      assert.match(report,/四轮计数均未变化/);
    }
    console.log('PASS '+mode+', brake after '+Math.round(elapsed)+' ms, no restart:',report);
  }finally{await ctx.close()}
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const results=await Promise.allSettled(['idle','stall','single','burst'].map(m=>scenario(browser,m)));
    for(const r of results)if(r.status==='rejected')throw r.reason;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
