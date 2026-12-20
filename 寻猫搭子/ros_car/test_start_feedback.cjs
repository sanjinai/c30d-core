// Offline original console + synthetic C30D feedback only. No physical I/O.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const origin='http://127.0.0.1:18765';

function fakeChassis(mode){
  const sim=window.sim={wire:[],enc:0,runs:0,stops:0,afterStart:0};
  const crossing=mode.startsWith('crossing');
  const silent=mode==='silent'||mode==='crossing-silent';
  let tick=0,active=false;
  window.WebSocket=class {
    constructor(){
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if(this.readyState!==1||(silent&&sim.afterStart))return;
        if(!active)return this.report(false,200);
        if(crossing)return; // Reproduce the observed timing independently of the idle timer.
        if(mode==='delayed'&&!sim.runs)return;
        if(mode==='stuck'||(mode==='interrupted'&&sim.runs))return this.report(false,100);
        sim.enc+=90;
        this.report(true,200);
      },100);
    }
    report(run,dt){
      tick+=dt;
      if(run){if(!sim.runs)sim.firstRun=performance.now();sim.runs++}
      else if(active){if(!sim.afterStart)sim.firstStop=performance.now();sim.afterStart++}
      else sim.stops++;
      const w=!run?'0,0,0,0':mode==='crossing-wrong'?'-10,-10,-10,-10':
        mode==='crossing-ramp'&&sim.runs===1?'8,8,8,8':'10,10,10,10';
      this.onmessage?.({data:'t T '+tick+(run?' RUN':' STOP')+' tgt='+w+' spd='+w+
        ' pwm='+w+' enc='+Array(4).fill(sim.enc).join(',')});
    }
    send(msg){
      sim.wire.push({msg,at:performance.now(),runs:sim.runs,stops:sim.stops});
      if(msg==='s')active=false;
      if(!active&&msg.startsWith('v ')){
        active=true;
        // Fresh, advancing board time, but sampled before the first v took effect.
        if(mode!=='interrupted')setTimeout(()=>{
          if(!active)return;
          if(mode==='drift')sim.enc+=10;
          this.report(false,crossing?228:20);
          if(crossing&&!silent)for(let i=0;i<3;i++)setTimeout(()=>{
            if(!active)return;
            sim.enc+=36;
            this.report(true,i===0?150:200);
          },150+i*200);
          if(mode==='delayed')setTimeout(()=>{
            if(!active)return;
            sim.enc+=90;
            this.report(true,150);
          },150);
        },crossing?44:15);
      }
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
    const crossing=mode.startsWith('crossing');
    await p.fill('#prompt',crossing?'往前走一厘米':'前进5cm');
    await p.click('#send');
    const card=p.locator('#chat .mission');
    await p.waitForFunction(()=>['done','ended'].includes(document.querySelector('#chat .mission')?.dataset.stage));
    await p.waitForTimeout(800);
    const state=await p.evaluate(()=>window.sim);
    const first=state.wire.findIndex(x=>x.msg==='v 10 10');
    const stop=state.wire.findIndex((x,i)=>i>first&&x.msg==='s');
    assert(first>=0&&stop>first,JSON.stringify(state));
    assert(state.wire.slice(stop).every(x=>x.msg==='s'),'Unexpected restart');
    if(mode==='silent'||mode==='crossing-silent')assert.equal(state.stops,state.wire[stop].stops);
    else assert(state.stops>state.wire[stop].stops);
    const elapsed=state.wire[stop].at-state.wire[first].at;
    const done=['early','delayed','crossing','crossing-ramp'].includes(mode);
    assert.equal(await card.getAttribute('data-stage'),done?'done':'ended',await card.innerText());
    if(crossing)assert(state.firstStop-state.wire[first].at>=42);
    if(mode==='delayed'||mode==='silent'||crossing){
      const commands=state.wire.slice(first,stop);
      assert.equal(commands.filter(x=>x.msg.startsWith('v ')&&!x.runs).length,1,
        'No second velocity until RUN: '+JSON.stringify(commands));
      if(done){
        assert(state.firstRun-state.firstStop>=145);
        assert(commands.some(x=>x.msg==='v 10 10'&&x.runs>0),'No velocity after first RUN');
      }else if(mode==='crossing-wrong'){
        assert.match(await card.innerText(),/四轮目标与起步指令不符/);
        assert.equal(commands.length,1);
      }else{
        assert(elapsed>=245&&elapsed<450,'Expected start watchdog at ~250 ms, got '+elapsed);
      }
    }
    if(done){
      assert.equal(state.afterStart,1);
      assert.equal(state.runs,crossing?3:6);
      assert.equal(state.enc,crossing?108:540);
      assert.match(await card.innerText(),crossing?/四轮已停稳.*前进\s*1\.0\s*厘米/:/四轮已停稳.*前进\s*5\.0\s*厘米/);
    }else{
      assert.equal(state.runs,mode==='interrupted'||mode==='crossing-wrong'?1:0);
      assert(elapsed<900,'Late stop at '+elapsed+' ms');
      if(mode!=='stuck')assert.equal(state.afterStart,1);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS '+mode+' STOP, '+state.runs+' RUN, brake at '+Math.round(elapsed)+' ms, no restart');
  }finally{await ctx.close()}
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const cases=['early','interrupted','stuck','drift','silent','delayed','crossing','crossing-silent','crossing-wrong','crossing-ramp'];
    const results=await Promise.allSettled(cases.map(m=>scenario(browser,m)));
    for(const r of results)if(r.status==='rejected')throw r.reason;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
