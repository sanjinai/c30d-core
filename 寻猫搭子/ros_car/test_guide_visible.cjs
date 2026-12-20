// node ros_car/test_guide_visible.cjs — browser only, all devices and MAP are mocked.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin = 'http://127.0.0.1:18765';
const question = '描述一下你眼前的画面', answer = '桌面中间有一个透明水瓶。';

(async () => {
  const browser = await chromium.launch({channel:'chrome', headless:true,
    args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND']});
  const errors = [], questions = [];
  let p, jpeg, seq = 0, detections = 0;
  let weak = false, weakFrames = 0;
  const scores = [.428, .500, .572];
  try {
    const ctx = await browser.newContext({offline:true, serviceWorkers:'block', viewport:{width:1440,height:940}});
    await ctx.routeWebSocket('**/*', ws => {errors.push('Native socket'); return ws.close()});
    p = await ctx.newPage();
    p.on('pageerror', e => errors.push(e.message));
    p.setDefaultTimeout(5000);
    await p.addInitScript(() => {
      window.wire = []; window.emptyReports = 0; window.reportState = '';
      window.WebSocket = class {
        constructor() {
          this.readyState = 1; this.bufferedAmount = 0;
          setTimeout(() => this.onopen?.(), 0);
          let time = 0;
          setInterval(() => {
            if (this.readyState !== 1) return;
            if (!reportState) {
              this.onmessage?.({data:'t '}); emptyReports++; return;
            }
            const wheels = reportState==='RUN' ? '10,10,10,10' : '0,0,0,0';
            this.onmessage?.({data:'t T '+(time+=150)+' '+reportState+' tgt='+wheels+
              ' spd='+wheels+' pwm='+wheels+' enc=0,0,0,0'});
          }, 150);
        }
        send(s){wire.push(s)}
        close(){this.readyState = 3}
      };
    });
    await ctx.route('**/*', r => {
      const req = r.request(), url = req.url();
      if (url === origin+'/drive') return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'), contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()','Content-Security-Policy':"connect-src 'self'"}
      });
      if (url === origin+'/frame') {
        const detect = req.headers()['x-detect'] === '1';
        if (detect) detections++;
        const score = detect && weak ? scores[Math.min(weakFrames++,scores.length-1)] : .92;
        const boxes = detect ? [['bottle',score,268,92,104,300]] : [];
        return r.fulfill({body:jpeg, contentType:'image/jpeg', headers:{
          'X-Frame':String(++seq),'X-Result':JSON.stringify([640,480,16,boxes,4,detect?'yolo':'preview'])
        }});
      }
      if (url === origin+'/api/cam/vision') {
        questions.push({...req.postDataJSON(), seq});
        return r.fulfill({json:{model:'mock-map',answer}});
      }
      if ([origin+'/agent/forget',origin+'/api/cam/stop'].includes(url)) return r.fulfill({json:{}});
      errors.push('Blocked '+url); return r.abort();
    });
    await p.goto(origin+'/drive');
    jpeg = Buffer.from(await p.evaluate(() => {
      const c = document.createElement('canvas'); c.width=640; c.height=480;
      const g = c.getContext('2d');
      g.fillStyle='#506b62'; g.fillRect(0,0,640,480);
      g.fillStyle='#f2cb77'; g.fillRect(268,92,104,300);
      return c.toDataURL('image/jpeg').split(',')[1];
    }), 'base64');

    await p.click('#connect');
    await p.waitForFunction(() => emptyReports >= 2);
    await p.fill('#prompt','去沙发那里找一个瓶子');
    await p.click('#send');
    const photo = p.locator('#chat [data-field=photo]');
    await photo.waitFor();
    assert(await photo.evaluate(img => img.complete && img.naturalWidth > 0));
    await p.waitForTimeout(650);
    assert(detections > 0);
    const report = await p.locator('#agent').innerText();
    assert.match(await p.locator('#chat [data-field=caption]').innerText(),/瓶子.*正前方/);
    assert.match(await p.locator('#chat [data-field=value]').innerText(),/置信度.*(0\.92|92%)/);
    assert.match(report,/尚未确认与沙发的位置关系/);
    assert.match(report,/C30D 回传为空/);
    assert.match(report,/未启动靠近|不能出发|无法出发/);
    assert.doesNotMatch(report,/已到位|已停稳|已抵达|已到达/);
    for (const id of ['#guideStart','#guideSweep'])
      assert(await p.isHidden(id) || await p.isDisabled(id), id+' enabled with missing wheel feedback');
    assert(await p.locator('#chat [data-field=verify]').isVisible());
    assert.deepEqual(await p.evaluate(() => wire.filter(m => m !== 's')),[]);
    assert.equal(questions.length,0,'MAP called before user request');
    assert.deepEqual(errors,[]);
    console.log('PASS visible bottle at 0.92, no couch, empty telemetry blocks driving without claiming arrival');

    await p.click('#newTask');
    await p.locator('.quickTasks .example').filter({hasText:question}).click();
    assert.equal(await p.inputValue('#prompt'),question);
    const before = seq;
    await p.click('#send');
    await p.locator('.visionReply').filter({hasText:answer}).waitFor();
    assert.equal(questions.length,1);
    assert(questions[0].prompt.startsWith(question));
    assert(questions[0].seq > before && questions[0].jpeg.startsWith('/9j/'),'Expected fresh JPEG for MAP');
    assert.deepEqual(await p.evaluate(() => wire.filter(m => m !== 's')),[]);
    assert.deepEqual(errors,[]);
    console.log('PASS explicit visual question receives mock MAP answer, zero drive commands');

    await p.click('#newTask');
    weak = true;
    await p.fill('#prompt','去沙发那里找一个瓶子');
    await p.click('#send');
    await photo.waitFor();
    assert(weakFrames >= 3);
    assert.equal(await p.locator('#chat [data-field=badge]').innerText(),'待确认');
    assert.match(await p.locator('#chat [data-field=value]').innerText(),/置信度 0\.572/);
    assert.match(await p.locator('#chat [data-field=detail]').innerText(),/3 帧.*0\.60/);
    assert.match(await p.locator('#chat [data-field=caption]').innerText(),/疑似瓶子/);
    assert.doesNotMatch(await p.locator('#agent').innerText(),/已到位|已停稳|已抵达|已到达/);
    await p.click('#chat [data-field=retry]');
    // Even after good STOP reports return, the dismissed bottle is not a landmark.
    const afterRetry = weakFrames;
    await p.evaluate(() => {window.reportState='STOP'});
    await p.waitForFunction(() => document.querySelector('#msg').textContent.includes('已就绪'));
    await p.waitForTimeout(700);
    assert(weakFrames >= afterRetry+3,'Detection did not resume');
    assert(await photo.isHidden());
    assert(await p.isHidden('#guideSweep'));
    assert(await p.isVisible('#guideStart') && await p.isDisabled('#guideStart'));
    assert.equal(questions.length,1);
    assert.deepEqual(await p.evaluate(() => wire.filter(m => m !== 's')),[]);
    assert.deepEqual(errors,[]);
    console.log('PASS 0.428 → 0.500 → 0.572 waits for review, retry cannot start approach or sweep');

    await p.click('#newTask');
    await p.evaluate(() => {window.reportState='RUN'});
    await p.waitForFunction(() => document.querySelector('#msg').textContent.includes('底盘正在运行'));
    await p.locator('.quickTasks .example').filter({hasText:question}).click();
    await p.click('#send');
    await p.locator('#chat').filter({hasText:'请等小车停稳后再问'}).waitFor();
    await p.waitForTimeout(450);
    assert.equal(questions.length,1,'Unexpected MAP request while chassis reports RUN');
    assert.equal(await p.locator('.visionReply').count(),0);
    assert.deepEqual(await p.evaluate(() => wire.filter(m => m !== 's')),[]);
    assert.deepEqual(errors,[]);
    console.log('PASS fresh RUN reports block visual questions');
  } catch (e) {
    console.error({seq,detections,errors,calls:questions.length});
    if (p) console.error(await p.evaluate(() => [document.querySelector('#agent')?.innerText,document.querySelector('#msg')?.innerText,window.wire?.slice(-5)]));
    throw e;
  } finally {await browser.close()}
})().catch(e => {console.error(e); process.exitCode=1});
