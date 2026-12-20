// node ros_car/test_left_forward.cjs — local drive.html, synthetic JPEGs and an offline C30D.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';
const instruction = '左转90度，再前进10厘米';

function fakeChassis(fault) {
  const sim = window.sim = {events:[], wire:[], enc:[0,0,0,0], runs:0, drops:0};
  const delayed=fault==='delayed-run'||fault==='reset-encoder';
  let moving=false, time=0, elapsed=0, awaitingStop=false;
  let wheels=[0,0,0,0];
  window.WebSocket = class {
    constructor() {
      this.readyState=1; this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if (this.readyState!==1) return;
        time+=50;
        elapsed+=50;
        // Encoders integrate at 50 ms. Emit RUN at 200 ms and STOP at 1000 ms.
        sim.enc=sim.enc.map((v,i)=>v+wheels[i]);
        if (elapsed<(moving?200:1000)) return;
        elapsed=0;
        if (fault==='gap' && moving && sim.runs===2) {sim.drops++; return}
        if (delayed && moving && sim.runs===20) {
          // Frame 21 was sampled 200 ms later but reached the browser only
          // after the watchdog braked. Its counters predate the final STOP.
          if (++sim.drops===1) {
            const tick=time,w=wheels.join(','),counts=sim.enc.join(',');
            setTimeout(()=>{
              if(this.readyState!==1)return;
              sim.arrivalGap=performance.now()-sim.lastRunAt;
              sim.boardGap=tick-sim.lastTick;
              this.onmessage?.({data:'t T '+tick+' RUN tgt='+w+' spd='+w+' pwm='+w+' enc='+counts});
            },Math.max(0,1360-(performance.now()-sim.lastRunAt)));
          }
          return;
        }
        if (moving) {
          sim.runs++;
          sim.lastRun=sim.enc.slice();
          sim.lastTick=time;
          sim.lastRunAt=performance.now();
        }
        if (!moving && awaitingStop) {
          if (fault==='missing-stop' && sim.drops===0) {sim.drops++; return}
          if (fault==='reset-encoder') sim.enc.fill(0);
          sim.events.push('STOP');
          sim.stopAt=performance.now();
          awaitingStop=false;
        }
        const w=wheels.join(',');
        this.onmessage?.({data:'t T '+time+(moving?' RUN':' STOP')+
          ' tgt='+w+' spd='+w+' pwm='+w+' enc='+sim.enc.join(',')});
      },50);
    }
    send(msg) {
      sim.wire.push(msg);
      if (msg==='s') {
        if (moving) {
          sim.events.push({brake:sim.enc.slice(),samples:sim.runs});
          sim.brakeAt=performance.now();
          moving=false; awaitingStop=true; elapsed=0; wheels.fill(0);
        }
        return;
      }
      if (!moving) {sim.events.push(msg);elapsed=0;moving=true}
      if (awaitingStop) throw Error('Velocity before fresh STOP: '+msg);
      const [,left,right]=msg.split(' ').map(Number);
      wheels=[right,left,right,left];
    }
    close(){this.readyState=3}
  };
}

async function scenario(browser,fault) {
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
  try {
    const errors=[];
    let jpeg, seq=0, lightFrames=0;
    await ctx.routeWebSocket('**/*', s => {errors.push('Native socket'); return s.close()});
    await ctx.route('**/*', route => {
      const req=route.request(), url=req.url();
      if (url===origin+'/drive') return route.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if (url===origin+'/frame') {
        if (req.headers()['x-motion']==='1') lightFrames++;
        if (req.headers()['x-detect']!=='0') errors.push('Unexpected detector request');
        return route.fulfill({body:jpeg,contentType:'image/jpeg',headers:{
          'X-Frame':String(++seq),'X-Result':JSON.stringify([640,480,16,[],4,'preview'])
        }});
      }
      if (url===origin+'/agent/forget') return route.fulfill({json:{}});
      errors.push('Blocked '+url); return route.abort();
    });
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(8000);
    await p.addInitScript(fakeChassis,fault);
    await p.goto(origin+'/drive');
    jpeg=Buffer.from(await p.evaluate(()=>{
      const c=document.createElement('canvas'); c.width=640; c.height=480;
      const g=c.getContext('2d');
      g.fillStyle='#e1d6bf'; g.fillRect(0,0,640,300);
      g.fillStyle='#786e63'; g.fillRect(0,300,640,180);
      return c.toDataURL('image/jpeg').split(',')[1];
    }),'base64');
    await p.click('#connect');
    await p.click('#vision');
    await p.waitForFunction(()=>!document.querySelector('#video').hidden &&
      document.querySelector('#msg').textContent.includes('已就绪'));
    assert.equal(await p.inputValue('#speed'),'10');
    assert.equal(await p.inputValue('#track'),'175');
    await p.fill('#prompt',instruction);
    await p.click('#send');
    const card=p.locator('#chat .mission');
    await card.waitFor();
    assert.match(await card.locator('[data-field=title]').innerText(),/左转 90° → 前进 10 厘米/);
    await p.waitForFunction(()=>document.querySelector('#chat .mission').dataset.stage!=='running',null,{timeout:21500});
    let report=await card.innerText();
    assert(lightFrames>0,'Expected a request to reduce preview traffic while moving');
    const left='v -10 10', forward='v 10 10';
    const turn={brake:[1480,-1480,1480,-1480],samples:37};
    if (fault==='normal') {
      assert.match(report,/已完成[\s\S]*四轮已停稳.*左转 90° → 前进 10\.0 厘米/);
      const sim=await p.evaluate(()=>window.sim);
      assert.deepEqual(sim.events,[left,turn,'STOP',forward,
        {brake:[2560,-400,2560,-400],samples:64},'STOP']);
      assert.deepEqual(sim.wire.filter((m,i,a)=>m!==a[i-1]),[left,'s',forward,'s']);
      assert.equal(sim.drops,0);
      assert(seq>50 && await p.isVisible('#video'));
    } else {
      assert.match(report,/已中止[\s\S]*第 1 步「左转 90°」中止[\s\S]*已取消后续动作。未启动「前进 10 厘米」/);
      const delayed=fault==='delayed-run'||fault==='reset-encoder';
      if (fault==='gap'||delayed) {
        assert.match(report,/600 毫秒.*回传/);
        assert.match(report,delayed?/收到 20 帧行驶回传/:/收到 2 帧行驶回传/);
        assert.doesNotMatch(report,/停稳后估算/);
      }
      // A delayed first STOP after cancellation must not revive the forward leg.
      await p.waitForFunction(()=>sim.events.includes('STOP'));
      await p.waitForTimeout(1200);
      const sim=await p.evaluate(()=>window.sim);
      assert(sim.drops>0);
      assert.deepEqual(sim.wire.filter((m,i,a)=>m!==a[i-1]),[left,'s']);
      assert.equal(sim.events.length,3);
      assert.equal(sim.events[2],'STOP');
      if (fault==='missing-stop') assert.deepEqual(sim.events[1],turn);
      else {
        assert.equal(sim.events[1].samples,delayed?20:2);
        assert(sim.brakeAt-sim.lastRunAt>=600,'Expected 600 ms without RUN before braking');
        assert(sim.stopAt-sim.brakeAt>=900,'Expected delayed STOP after braking');
        // Direction-normalized four-wheel mean, using the default 175 mm track.
        const degrees=enc=>Math.round((enc[0]-enc[1]+enc[2]-enc[3])/4*.093*360/(175*Math.PI));
        report=await card.innerText();
        assert.match(report,/已收到(?:四轮)?停稳回传/);
        if (delayed) {
          assert.equal(sim.boardGap,200);
          assert(Math.abs(sim.arrivalGap-1360)<100,'Delayed RUN not reproduced: '+sim.arrivalGap);
          assert.deepEqual(sim.lastRun,[800,-800,800,-800]);
          assert.match(report,/回传延迟/);
          await p.click('#details');
          const history=await p.locator('#linkHistory').innerText();
          assert.match(history,/回传有明显延迟.*网页 1\d{3} ms、底板 200 ms/);
          assert.deepEqual(await p.evaluate(()=>sim.wire.filter((m,i,a)=>m!==a[i-1])),[left,'s']);
        }
        if (fault==='reset-encoder') {
          assert.deepEqual(sim.enc,[0,0,0,0]);
          assert.doesNotMatch(report,/停稳后估算左转\s*[-+\d.]+°/);
        } else {
          const angle=degrees(sim.enc);
          assert(angle>degrees(sim.lastRun),'Final count must exceed last RUN sample');
          assert(report.includes('停稳后估算左转 '+angle+'°'),report);
        }
        assert.match(report,/已中止[\s\S]*未启动「前进 10 厘米」/);
      }
      assert.equal(await card.getAttribute('data-stage'),'ended');
    }
    assert.deepEqual(errors,[]);
    console.log('PASS',fault,report.replaceAll('\n',' '));
  } finally {await ctx.close()}
}

(async () => {
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try {
    const cases=['normal','gap','missing-stop','delayed-run','reset-encoder'];
    const results=await Promise.allSettled(cases.map(f=>scenario(browser,f)));
    for (const r of results) if (r.status==='rejected') throw r.reason;
  } finally {await browser.close()}
})().catch(e=>{console.error(e); process.exitCode=1});
