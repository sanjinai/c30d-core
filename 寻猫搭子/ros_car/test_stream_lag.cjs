// node ros_car/test_stream_lag.cjs — offline regression for YOLO and preview failures.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true,
    args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
  const errors = [];
  let p, jpeg, seq = 0, fault = '', failed = 0;
  try {
    const ctx = await browser.newContext({offline:true, serviceWorkers:'block',viewport:{width:1440,height:940}});
    await ctx.routeWebSocket('**/*', ws => {errors.push('Native socket'); return ws.close()});
    p = await ctx.newPage();
    p.setDefaultTimeout(6500);
    p.on('pageerror', e => errors.push(e.message));
    await p.addInitScript(() => {
      window.wire = [];
      window.WebSocket = class {
        constructor() {
          this.readyState=1; this.bufferedAmount=0;
          let time=0;
          setInterval(() => {
            if (this.readyState===1) this.onmessage?.({data:'t T '+(time+=150)+
              ' STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=0,0,0,0'});
          },150);
        }
        send(s){wire.push(s)}
        close(){this.readyState=3}
      };
      window.drawn = () => {
        const c = document.querySelector('#boxes');
        return !c.hidden && c.width>=640 && c.getContext('2d').getImageData(260,110,1,1).data[3]>0;
      };
    });
    await ctx.route('**/*', async r => {
      const req = r.request(), url = req.url();
      if (url===origin+'/drive') return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'), contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()','Content-Security-Policy':"connect-src 'self'"}
      });
      if (url!==origin+'/frame') {errors.push('Blocked '+url); return r.abort()}
      const detect = req.headers()['x-detect']==='1', failure = detect && fault;
      const frame = ++seq;
      if (failure) failed++;
      if (failure==='503') return r.fulfill({status:503,body:'Detector unavailable'});
      if (failure==='timeout') {
        // Hold the request beyond the browser's frame deadline. No real socket exists.
        await new Promise(resolve => setTimeout(resolve,1800));
        return r.abort('timedout');
      }
      const boxes = detect ? [['chair',.90,260,90,120,180]] : [];
      const meta = [640,480,16,boxes,4,detect?'yolo':'preview'];
      if (failure==='legacy-four') meta.length=4; // no explicit detector provenance
      if (failure==='invalid-box') boxes[0][4]=-100;
      return r.fulfill({body:jpeg, contentType:'image/jpeg', headers:{
        'X-Frame':String(frame),'X-Result':failure==='broken-json'?'[640,':JSON.stringify(meta)
      }});
    });
    await p.goto(origin+'/drive');
    jpeg = Buffer.from(await p.evaluate(() => {
      const c = document.createElement('canvas'); c.width=640; c.height=480;
      const g = c.getContext('2d');
      g.fillStyle='#506b62'; g.fillRect(0,0,640,480);
      g.fillStyle='#f2cb77'; g.fillRect(260,90,120,180);
      return c.toDataURL('image/jpeg').split(',')[1];
    }), 'base64');

    await p.click('#connect');
    await p.waitForFunction(() => document.querySelector('#msg').textContent.includes('已就绪'));
    await p.fill('#prompt','去椅子旁边转一圈找瓶子');
    await p.click('#send');
    const waitReady = () => p.waitForFunction(() => drawn() &&
      document.querySelector('#score').textContent==='0.900' && !document.querySelector('#guideStart').disabled);
    await waitReady();
    await p.click('#reading'); // Move keyboard focus out of the chat composer.
    for (const kind of ['broken-json','legacy-four','invalid-box','503','timeout']) {
      await p.keyboard.down('w');
      const from = await p.evaluate(() => wire.length-1);
      assert.match(await p.evaluate(() => wire.at(-1)),/^v /);
      const before = await p.locator('#video').evaluate(el => el.currentSrc);
      failed=0; fault=kind;
      await p.waitForFunction(() => wire.at(-1)==='s',null,{timeout:2600});
      assert(failed>0,'No faulty YOLO request');
      // While detection is still broken, require a new visible JPEG, no old
      // score/box and no motion permission, even after fresh STOP reports.
      await p.waitForFunction(previous => {
        const v = document.querySelector('#video'), c = document.querySelector('#boxes');
        const unmarked = c.hidden || c.width<=1 || !c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(Boolean);
        return !v.hidden && v.complete && v.naturalWidth===640 && v.currentSrc!==previous &&
          unmarked && !document.querySelector('#score').textContent.includes('0.90') &&
          !document.querySelector('#reading').textContent.includes('0.900') &&
          document.querySelector('#guideStart').disabled &&
          document.querySelector('#leftStick').getAttribute('aria-disabled')==='true';
      },before);
      await p.keyboard.up('w');
      await p.keyboard.down('w');
      await p.waitForTimeout(250);
      fault='';
      await waitReady();
      // The rejected press stays physically held during successful retries.
      await p.waitForTimeout(350);
      const messages = await p.evaluate(i => wire.slice(i),from);
      const stop = messages.indexOf('s');
      assert(stop>0 && messages.slice(stop).every(m=>m==='s'),kind+' resumed motion after stop');
      await p.keyboard.up('w');
      assert.deepEqual(errors,[]);
      console.log('PASS '+kind+': stop, fresh unmarked preview, detection recovery, no automatic driving');
    }
  } catch (e) {
    console.error({fault,failed,seq,errors});
    if (p) console.error(await p.evaluate(() => [window.wire?.slice(-8),
      document.querySelector('#video')?.hidden,document.querySelector('#leftStick')?.getAttribute('aria-disabled'),
      document.querySelector('#guideStart')?.disabled,window.drawn?.(),
      ...['msg','reading','score','vmsg','decision'].map(id=>document.getElementById(id)?.textContent)]));
    throw e;
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
