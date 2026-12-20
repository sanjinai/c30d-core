// node ros_car/test_motion_stall.cjs — original console with an offline camera and fake C30D.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';

function fakeChassis() {
  const sim = window.sim = {wire:[], runs:[], stops:0, mode:'stall', moving:false, enc:0};
  window.WebSocket = class {
    constructor() {
      this.readyState=1; this.bufferedAmount=0;
      setTimeout(() => this.onopen?.(),0);
      let time=0;
      setInterval(() => {
        time+=200;
        if (this.readyState!==1 || sim.mode==='silent') return;
        const moving=sim.moving;
        if (moving) {
          // Reproduce the reported last reading. The normal run uses 40 counts per 200 ms.
          sim.enc+=sim.mode==='stall'?124:40;
          sim.runs.push({at:performance.now(), enc:sim.enc});
          if (sim.mode==='stall' && sim.runs.length===2) sim.mode='silent';
        } else sim.stops++;
        const wheel=moving?'10,10,10,10':'0,0,0,0';
        this.onmessage?.({data:'t T '+time+(moving?' RUN':' STOP')+' tgt='+wheel+
          ' spd='+wheel+' pwm='+wheel+' enc='+Array(4).fill(sim.enc).join(',')});
      },200);
    }
    send(msg) {
      sim.wire.push({msg,at:performance.now(),enc:sim.enc});
      sim.moving=msg.startsWith('v ');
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
    let jpeg, seq=0;
    await ctx.routeWebSocket('**/*', s => {errors.push('Native socket'); return s.close()});
    await ctx.route('**/*', route => {
      const req=route.request(), url=req.url();
      if (url===origin+'/drive') return route.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if (url===origin+'/frame') {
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
    await p.addInitScript(fakeChassis);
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
    const send=async ()=>{
      await p.fill('#prompt','前进10厘米');
      await p.click('#send');
      await p.locator('#chat .mission[data-stage=running]').waitFor();
    };
    await send();
    const first=p.locator('#chat .mission').first();
    await p.waitForFunction(()=>sim.mode==='silent');
    const lastFrame=seq;
    assert.match(await first.innerText(),/执行中[\s\S]*2\.3\s*厘米/);
    // No user stop, hazard, camera outage or malformed telemetry during the gap.
    await p.waitForFunction(()=>sim.wire.some(x=>x.msg==='s'),null,{timeout:1400});
    const stalled=await p.evaluate(()=>sim);
    assert.equal(stalled.runs.length,2);
    const idx=stalled.wire.findIndex(x=>x.msg==='s'), stop=stalled.wire[idx];
    assert(idx>0 && stalled.wire.slice(0,idx).every(x=>x.msg==='v 10 10'));
    const gap=stop.at-stalled.runs[1].at;
    assert(gap>=600 && gap<950,'Unexpected stop after '+gap+' ms');
    assert.equal(stop.enc,248);
    assert(seq>lastFrame && await p.isVisible('#video'),'Preview stalled');
    const reason=await first.locator('[data-field=detail]').innerText();
    assert.match(reason,/600\s*毫秒.*回传/);
    assert.match(reason,/已请求停车/);
    assert.match(reason,/2\.3\s*厘米/);
    assert.doesNotMatch(reason,/手动|避障|障碍|遮挡|画面|已完成/);
    assert.equal(await first.locator('[data-field=badge]').innerText(),'已中止');
    const receipt=first.locator('[data-field=receipt]');
    assert.match(await receipt.innerText(),/收到 2 帧行驶回传.*停车待确认/);
    await p.evaluate(()=>{sim.mode='normal'});
    await p.waitForFunction(n=>sim.stops>=n+5,stalled.stops);
    assert.deepEqual(await p.evaluate(i=>sim.wire.slice(i).filter(x=>x.msg!=='s'),idx),[]);
    assert.equal(await first.locator('[data-field=detail]').innerText(),reason);
    assert.match(await receipt.innerText(),/网页收帧间隔.*底盘时间差.*已收到四轮停稳回传，未续行/);
    assert.equal(await first.getAttribute('data-stage'),'ended');
    console.log('PASS two RUN samples, stop after '+Math.round(gap)+' ms, no automatic restart:',reason);

    // Only this second explicit command authorizes motion, with nonzero starting counts.
    const from=await p.evaluate(()=>sim.wire.length);
    await send();
    await p.locator('#chat .mission[data-stage=done]').waitFor();
    const normal=p.locator('#chat .mission').last();
    assert.match(await normal.innerText(),/已完成[\s\S]*四轮已停稳.*前进\s*10\.0\s*厘米/);
    const wire=await p.evaluate(start=>sim.wire.slice(start),from);
    assert(wire.length>1 && wire.slice(0,-1).every(x=>x.msg==='v 10 10'));
    assert.equal(wire.at(-1).msg,'s');
    assert.equal(wire.at(-1).enc-248,1080);
    assert.equal(await first.locator('[data-field=detail]').innerText(),reason);
    assert.deepEqual(errors,[]);
    console.log('PASS fresh command advanced 1080 counts and completed 10.0 cm with four-wheel STOP');
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
