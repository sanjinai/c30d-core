// node ros_car/test_motion_wait.cjs — offline, no camera or hardware access.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';

function fakeChassis() {
  const sim = window.sim = {wire:[], stops:0, runs:0, enc:0, dropStop:true, dropRun:false};
  let moving=false, time=0, elapsed=0;
  window.WebSocket = class {
    constructor() {
      this.readyState=1; this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if (this.readyState!==1) return;
        time+=50; elapsed+=50;
        if (moving) sim.enc+=9;
        if (elapsed<(moving?200:1000)) return;
        elapsed=0;
        // First cached STOP, then withhold packets without freezing the C30D clock.
        if (moving ? sim.dropRun : sim.stops && sim.dropStop) return;
        if (moving) sim.runs++;
        else sim.stops++;
        const w=moving?'10,10,10,10':'0,0,0,0';
        this.onmessage?.({data:'t T '+time+(moving?' RUN':' STOP')+
          ' tgt='+w+' spd='+w+' pwm='+w+' enc='+Array(4).fill(sim.enc).join(',')});
      },50);
    }
    send(msg) {
      sim.wire.push({msg,stops:sim.stops,at:performance.now()});
      if (msg==='s' || msg.startsWith('v ')) {
        if (moving!==(msg!=='s')) elapsed=0;
        moving=msg!=='s';
      }
    }
    close(){this.readyState=3}
  };
}

(async () => {
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try {
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
    const errors=[];
    await ctx.routeWebSocket('**/*', s=>{errors.push('Native socket');return s.close()});
    await ctx.route('**/*', route=>{
      const url=route.request().url();
      if (url===origin+'/drive') return route.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if (url===origin+'/agent/forget') return route.fulfill({json:{}});
      errors.push('Blocked '+url); return route.abort();
    });
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(6500);
    await p.addInitScript(fakeChassis);
    await p.goto(origin+'/drive');
    await p.click('#connect');
    const send=async text=>{
      await p.fill('#prompt',text);
      await p.click('#send');
    };
    const dialog=p.locator('#confirmMotion'), confirm=p.locator('#executeMotion');
    const nonzero=()=>p.evaluate(()=>sim.wire.filter(e=>e.msg.startsWith('v ')));
    const waiting=async()=>{
      await dialog.waitFor({state:'visible',timeout:1500});
      assert.equal(await p.textContent('#proposed'),'前进 3 厘米');
      assert(await confirm.isDisabled());
      assert.match(await p.innerText('#motionStatus'),/等|回传|核对|停稳|状态|数据/);
      assert.deepEqual(await nonzero(),[]);
    };
    const recover=async()=>{
      const before=await p.evaluate(()=>{sim.dropStop=false;return sim.stops});
      await p.waitForFunction(n=>sim.stops>=n+2,before);
      await p.waitForFunction(()=>!document.querySelector('#executeMotion').disabled);
      assert(await dialog.isVisible());
      assert.deepEqual(await nonzero(),[]);
    };
    const lose=async()=>{
      await p.evaluate(()=>{sim.dropStop=true});
      await p.waitForFunction(()=>document.querySelector('#state').textContent==='回传超时');
    };
    const cancel=async()=>{
      await dialog.locator('.close').click();
      await dialog.waitFor({state:'hidden'});
      assert.deepEqual(await nonzero(),[]);
    };
    await p.waitForFunction(()=>sim.stops===1);
    await send('往前走一点');
    await waiting();
    await recover();
    await cancel();
    console.log('PASS cold start: STOP 1/2 shows the proposal without enabling motion');

    await lose();
    await send('往前走一点');
    await waiting();
    await recover();
    await lose();
    await waiting();
    await recover();
    await cancel();
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    console.log('PASS two STOP outages, same proposal, recovery and cancel do not move');

    await send('往前走一点');
    await dialog.waitFor({state:'visible'});
    assert.deepEqual(await nonzero(),[]);
    const before=await p.evaluate(()=>sim.stops);
    await confirm.click();
    const done=p.locator('#chat .mission[data-stage=done]');
    await done.waitFor();
    assert.match(await done.innerText(),/四轮已停稳.*前进\s*3\.0\s*厘米/);
    const sent=await nonzero();
    assert(sent.length && sent[0].stops>before && sent.every(e=>e.msg==='v 10 10'));
    console.log('PASS confirmed 3 cm waits for new STOP, moves and confirms braking');

    const baseline=await p.evaluate(()=>{sim.dropRun=true;return {start:sim.wire.length,runs:sim.runs}});
    await send('前进5厘米');
    const ended=p.locator('#chat .mission[data-stage=ended]').last();
    await ended.waitFor();
    assert.match(await ended.innerText(),/超过 600 毫秒未收到行驶回传/);
    const receipt=ended.locator('[data-field=receipt]');
    await p.waitForFunction(()=>document.querySelector('.mission[data-stage=ended] [data-field=receipt]')
      .textContent.includes('已收到四轮停稳回传，未续行'));
    assert.match(await receipt.innerText(),/收到 0 帧行驶回传/);
    const sim=await p.evaluate(()=>window.sim);
    const wire=sim.wire.slice(baseline.start);
    const start=wire.findIndex(e=>e.msg==='v 10 10');
    const stop=wire.findIndex((e,i)=>i>start&&e.msg==='s');
    assert(start>=0 && stop>start);
    const gap=wire[stop].at-wire[start].at;
    assert(gap>=600 && gap<950,'Unexpected stop after '+gap+' ms');
    assert.equal(sim.runs,baseline.runs);
    assert(wire.slice(stop).every(e=>!e.msg.startsWith('v ')));
    assert.equal(await ended.getAttribute('data-stage'),'ended');
    assert.deepEqual(errors,[]);
    console.log('PASS zero RUN frames: brake after '+Math.round(gap)+' ms, STOP confirms no restart');
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
