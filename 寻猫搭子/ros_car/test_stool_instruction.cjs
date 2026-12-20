// node ros_car/test_stool_instruction.cjs — offline browser, synthetic camera and chassis.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';
const instruction = '先直行，找到一个黑色凳子，找到黑色凳子旁边的水瓶';
const bottle = ['bottle', .96, 265, 90, 110, 285];
const chair = ['chair', .93, 232, 60, 176, 209];
const claimed = /已(?:确认)?找到|找到了|已完成|已到达|已到位|已抵达/;

async function check(browser, name, input, boxes, reject = false) {
  const ctx = await browser.newContext({offline:true, serviceWorkers:'block', viewport:{width:1440,height:940}});
  const errors = [], spoken = [];
  let jpeg, seq = 0, detections = 0;
  try {
    await ctx.routeWebSocket('**/*', s => {errors.push('Native WebSocket'); return s.close()});
    await ctx.route('**/*', route => {
      const req = route.request(), url = req.url();
      if (url === origin + '/drive') return route.fulfill({
        path:require('node:path').join(__dirname, '../drive.html'), contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if (url === origin + '/frame') {
        const detect = req.headers()['x-detect'] === '1';
        if (detect) detections++;
        return route.fulfill({body:jpeg,contentType:'image/jpeg',headers:{
          'X-Frame':String(++seq),
          'X-Result':JSON.stringify([640,480,16,detect ? boxes : [],4,detect ? 'yolo' : 'preview'])
        }});
      }
      if (url === origin + '/api/cam/announce') {
        spoken.push(req.postDataJSON().text);
        return route.fulfill({json:{played:true,model:'mock'}});
      }
      if ([origin+'/agent/forget',origin+'/api/cam/stop'].includes(url)) return route.fulfill({json:{}});
      errors.push('Unexpected request '+url); return route.abort();
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(4500);
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => {
      window.wire = [];
      window.WebSocket = class {
        constructor() {
          this.readyState = 1; this.bufferedAmount = 0;
          setTimeout(() => this.onopen?.(), 0);
          let t = 0;
          setInterval(() => {
            if (this.readyState === 1) this.onmessage?.({data:'t T '+(t+=150)+
              ' STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=0,0,0,0'});
          }, 150);
        }
        send(msg){window.wire.push(msg)}
        close(){this.readyState=3}
      };
    });
    await page.goto(origin+'/drive');
    jpeg = Buffer.from(await page.evaluate(objects => {
      const c=document.createElement('canvas'); c.width=640; c.height=480;
      const g=c.getContext('2d'); g.fillStyle='#f0dfca'; g.fillRect(0,0,640,480);
      // A floor and wall keep the empty scene distinct from a blank camera frame.
      g.fillStyle='#6d6965'; g.fillRect(0,300,640,180);
      for (const [label,,x,y,w,h] of objects) {
        g.fillStyle=label==='chair'?'#222':'#227ca7'; g.fillRect(x,y,w,h);
      }
      return c.toDataURL('image/jpeg').split(',')[1];
    }, boxes), 'base64');
    await page.click('#connect');
    // A healthy drive link is intentional. A disconnected controller could hide unsafe output.
    await page.waitForFunction(() => document.querySelector('#msg').textContent.includes('已就绪'));
    await page.fill('#prompt',input);
    await page.click('#send');
    const card = page.locator('#chat .mission');
    if (reject) {
      await page.locator('#chat .bubble:not(.mine)').last().waitFor();
      await page.waitForTimeout(400);
      assert.equal(await card.count(),0,name);
      assert.equal(detections,0,name);
      assert.match(await page.locator('#chat .bubble:not(.mine)').last().innerText(), /未|不|请|无法|不能/);
    } else {
      await page.locator('#chat .mission, #chat .bubble:not(.mine)').first().waitFor();
      assert.equal(await card.count(),1,await page.locator('#chat').innerText());
      assert.equal(await page.inputValue('#target'),'chair','Start with the landmark, not a generic bottle search');
      const title = await card.locator('[data-field=title]').innerText();
      assert.match(title,/黑色凳子.*水瓶/);
      if (boxes.includes(bottle)) {
        await card.locator('[data-field=photo]').waitFor();
        assert.match(await card.locator('[data-field=badge]').innerText(),/待确认|待核对/);
        assert.match(await card.innerText(),/疑似|候选/);
        assert.match(await card.innerText(),/尚未确认|未核实|需.*核对|无法确认|不能确认/);
      } else {
        await page.waitForFunction(() => document.querySelector('#reading').textContent.includes('帧'))
          .catch(async e => {throw Error(name+' '+await card.innerText()+' '+JSON.stringify(errors),{cause:e})});
        await page.waitForTimeout(950);
        assert(detections >= 3,'Expected repeated observation of the landmark');
        if (boxes.includes(chair)) {
          assert.match(await page.locator('#agent').innerText(),/核对|确认.*黑色|黑色.*确认|颜色.*确认/);
          assert(await page.isVisible('#guideStart'));
        }
      }
      assert(detections>0);
    }
    for (const id of ['#guideStart','#guideSweep']) {
      if (id==='#guideStart' && !reject && boxes.includes(chair)) continue;
      assert(await page.isHidden(id) || await page.isDisabled(id), name+' enabled '+id);
    }
    assert.deepEqual(await page.evaluate(() => wire.filter(m => m!=='s')),[],name+' sent drive commands');
    assert.doesNotMatch(await page.locator('#agent').innerText(),claimed);
    assert.doesNotMatch(spoken.join(' '),claimed);
    assert.deepEqual(errors,[]);
    console.log('PASS', name);
  } finally { await ctx.close() }
}

(async () => {
  const browser = await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try {
    await check(browser,'仅见水瓶，关系待核对',instruction,[bottle]);
    await check(browser,'无地标不能盲走',instruction,[]);
    await check(browser,'稳定检出椅类仍需人工确认',instruction,[chair]);
    await check(browser,'拒绝否定指令','不要'+instruction,[chair],true);
    await check(browser,'拒绝条件指令','如果前方没人，'+instruction,[chair],true);
    await check(browser,'拒绝地标不一致',instruction.replace('黑色凳子旁边','沙发旁边'),[chair],true);
  } finally { await browser.close() }
})().catch(e => {console.error(e); process.exitCode=1});
