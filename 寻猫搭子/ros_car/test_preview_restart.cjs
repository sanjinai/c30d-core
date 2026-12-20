// node ros_car/test_preview_restart.cjs — no server, hardware or network required.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';

(async () => {
  const browser = await chromium.launch({channel:'chrome', headless:true,
    args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
  try {
    const ctx = await browser.newContext({offline:true, serviceWorkers:'block'});
    const errors = [];
    await ctx.routeWebSocket('**/*', ws => {errors.push('Native socket'); return ws.close()});
    const p = await ctx.newPage();
    p.on('pageerror', e => errors.push(e.message));
    p.setDefaultTimeout(5500);
    await p.addInitScript(() => {
      window.wire = [];
      window.WebSocket = class {
        constructor() {
          this.readyState=1; this.bufferedAmount=0;
          let time=0;
          setInterval(() => this.onmessage?.({data:'t T '+(time+=150)+' STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=0,0,0,0'}),150);
        }
        send(s){wire.push(s)}
        close(){this.readyState=3}
      };
    });
    let jpeg, n=0, restart=false;
    const rollback = Promise.withResolvers();
    await ctx.route('**/*', r => {
      const url=r.request().url();
      if(url===origin+'/drive')return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'), contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()','Content-Security-Policy':"connect-src 'self'"}
      });
      if(url!==origin+'/frame'){errors.push('Blocked '+url);return r.abort()}
      const seq=restart?++n:90000;
      if(seq===1)rollback.resolve();
      return r.fulfill({body:jpeg,contentType:'image/jpeg',headers:{
        'X-Frame':String(seq),'X-Result':JSON.stringify([8,8,0,[],0,'preview'])
      }});
    });
    await p.goto(origin+'/drive');
    jpeg=Buffer.from(await p.evaluate(()=>{
      const c=document.createElement('canvas'); c.width=c.height=8;
      return c.toDataURL('image/jpeg').split(',')[1];
    }),'base64');
    await p.click('#connect');
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    await p.click('#vision');
    await p.waitForFunction(()=>document.querySelector('#vmsg').textContent.includes('90000'));
    await p.keyboard.down('w');
    assert.match(await p.evaluate(()=>wire.at(-1)),/^v /);
    restart=true;
    await Promise.race([rollback.promise,p.waitForTimeout(1000)]);
    assert(n>0,'Did not observe a frame after camera restart');
    await p.waitForFunction(()=>wire.at(-1)==='s',null,{timeout:500});
    // Keep W held. Reconnecting the preview alone must not rearm movement.
    await p.waitForFunction(()=>!document.querySelector('#video').hidden &&
      /第 (?:[2-9]|[1-9]\d) 帧/.test(document.querySelector('#vmsg').textContent));
    await p.waitForTimeout(450);
    const messages=await p.evaluate(()=>wire);
    const stop=messages.indexOf('s',messages.findIndex(m=>m.startsWith('v ')));
    assert(stop>=0 && messages.slice(stop).every(m=>m==='s'),'Motion resumed after rollback');
    await p.keyboard.up('w');
    assert.deepEqual(errors,[]);
    console.log('PASS 90000 → 1 stops held input, subsequent frames recover without motion');
  } finally {await browser.close()}
})().catch(e=>{console.error(e); process.exitCode=1});
