// Run with the local ROS gateway already started and idle. No HTTP server needed.
// node ros_car/test_console.cjs   (Node 22+, Playwright, Chrome)
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const execFile = require('node:util').promisify(require('node:child_process').execFile);
const {setTimeout: sleep} = require('node:timers/promises');
const origin = 'http://127.0.0.1:18765';
const bench = 'ws://127.0.0.1:18790/drive/bench';
const intent = 'ws://127.0.0.1:18790/intent';
const request = '/songguo/request';
const stringType = 'std_msgs/msg/String';

// This separate Node client speaks the same restricted rosbridge protocol as MCP.
// One reply per exchange. Do not send a stop or a proposal to an unrelated lease.
function exchange(ws, packet) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => finish(new Error('MCP bridge timeout')), 2500);
    function finish(error, result) {
      clearTimeout(timeout);
      ws.onopen = ws.onerror = ws.onclose = ws.onmessage = null;
      if (error) reject(error);
      else resolve(result);
    }
    ws.onerror = ws.onclose = () => finish(new Error('MCP bridge disconnected'));
    ws.onopen = () => finish();
    ws.onmessage = event => {
      try {
        const reply = JSON.parse(event.data);
        assert.notEqual(reply.level, 'error', reply.msg);
        finish(null, reply);
      } catch (e) { finish(e); }
    };
    if (packet) ws.send(JSON.stringify(packet));
  });
}

async function mockHttp(context) {
  let frame = 0, checks = 0;
  const mocks = {
    '/agent/plan': {target: '插头', length: 10, width: 3, step: 1, token: 'mock', engine: '测试', stops: 36},
    '/agent/forget': {}, '/api/cam/announce': {played: true, model: 'mock'}, '/api/cam/stop': {}
  };
  await context.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/drive' && process.env.TEST_DESK) return route.continue();
    if (url.pathname === '/drive') return route.fulfill({
      path: path.join(__dirname, '..', 'drive.html'), contentType: 'text/html',
      headers: {'Content-Security-Policy': 'connect-src ' + [origin, bench, intent].join(' ')}
    });
    // Simulate the older preview server so the page exercises the ROS intent channel.
    if (url.pathname === '/agent/intent') return route.fulfill({status: 404, json: {}});
    if (url.pathname === '/frame') return route.fulfill({
      body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64'),
      contentType: 'image/png', headers: {'X-Frame': String(++frame),
        'X-Result': JSON.stringify([1, 1, 1, [], 0, route.request().headers()['x-detect'] === '1' ? 'yolo' : 'preview'])}
    });
    if (url.pathname === '/agent/inspect') return route.fulfill({
      json: {match: {state: 'possible', score: ++checks === 1 ? 0.369 : 0.526}}
    });
    if (Object.hasOwn(mocks, url.pathname)) return route.fulfill({json: mocks[url.pathname]});
    return route.abort();
  });
}

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const context = await browser.newContext({viewport: {width: 1360, height: 880}, serviceWorkers: 'block'});
  const page = await context.newPage();
  const errors = [], urls = [], motors = [];
  let ws, lastStatus, intentReply;
  page.setDefaultTimeout(10000);
  page.on('pageerror', e => errors.push(e.message));
  const wait = (selector, text) => page.waitForFunction(([selector, text]) =>
    document.querySelector(selector)?.textContent.includes(text), [selector, text]);
  async function status(expectedMode = 'bench') {
    const packet = await exchange(ws, {op: 'subscribe', topic: '/songguo/status', type: stringType});
    lastStatus = JSON.parse(packet.msg.data);
    assert.equal(lastStatus.mode, expectedMode, 'Only an idle gateway and this simulated session are allowed');
    return lastStatus;
  }
  async function until(predicate, mode = 'bench', timeout = 8000) {
    const deadline = Date.now() + timeout;
    do {
      const s = await status(mode);
      if (predicate(s)) return s;
      await sleep(70);
    } while (Date.now() < deadline);
    assert.fail('Unexpected gateway state: ' + JSON.stringify(lastStatus));
  }
  async function propose(cm) {
    const id = randomUUID();
    const data = JSON.stringify({id, steps: [{forward_cm: cm}]});
    const before = motors.length;
    const s = await status();
    assert(s.controller && s.ready && s.stopped);
    if (process.env.TEST_MCP) {
      const {stdout} = await execFile(path.join(__dirname, '..', '.ros-mcp/bin/python'),
        ['-I', path.join(__dirname, 'mcp_smoke.py'), '--request', data], {timeout: 15000});
      assert(stdout.includes('gateway_ack') && stdout.includes(id));
    } else {
      await exchange(ws, {op: 'advertise', topic: request, type: stringType});
      await exchange(ws, {op: 'publish', topic: request, msg: {data}});
    }
    await wait('#proposed', '前进 ' + cm + ' 厘米');
    await page.locator('#confirmMotion').waitFor({state: 'visible'});
    const pending = await status();
    assert.equal(pending.requestId, id);
    assert.equal(pending.stage, 'pending');
    assert(pending.stopped);
    assert.equal(motors.length, before, 'The proposal moved the bench before confirmation');
    await page.click('#executeMotion');
    return id;
  }
  try {
    if (!process.env.TEST_DESK) await context.grantPermissions(['local-network-access'], {origin});
    await mockHttp(context);
    // Block by default, including the direct ESP32 URL and all real gateway modes.
    // Keep Chrome's real Origin header. Reject every non-test URL before opening.
    await page.exposeFunction('recordBench', (event, value) => {
      if(event === 'url') urls.push(value);
      if(event === 'motor') motors.push(value);
      if(event === 'intent') intentReply = JSON.parse(value);
      if(event === 'blocked') errors.push(value);
    });
    await page.addInitScript(({bench, intent}) => {
      window.WebSocket=class extends WebSocket {
        constructor(url) {
          if(url!==bench && url!==intent){
            window.recordBench('blocked',url);
            throw Error('Bench only');
          }
          super(url);
          window.recordBench('url',url);
          if(url===intent)this.addEventListener('message', e=>window.recordBench('intent',e.data));
          this.addEventListener('close', e=>console.debug('loopback',url,e.code,e.reason));
        }
        send(data) {
          if(/^v /.test(data))window.recordBench('motor',data);
          return super.send(data);
        }
      };
    }, {bench,intent});
    page.on('console',m=>{if(m.text().includes('loopback')||m.text().includes('WebSocket'))console.log(m.text())});
    ws = new WebSocket('ws://127.0.0.1:18791/');
    await exchange(ws);
    await until(s => s.controller, 'waiting', 90000);
    await page.goto(origin + '/drive#bench');
    assert.equal(await page.inputValue('#transport'), 'bench');
    await page.click('#connect');
    await wait('#msg', '已就绪');
    const start = await until(s => s.ready && s.stopped && s.pose);
    await page.fill('#prompt', '需要走近一点');
    await page.click('#send');
    await wait('#proposed', '前进 3 厘米');
    assert(urls.includes(intent) && urls.includes(bench));
    assert.equal(intentReply?.action, 'forward_cm');
    assert.equal(intentReply.value, 3);
    assert.equal(motors.length, 0);
    assert((await status()).stopped);
    await page.click('#executeMotion');
    await wait('#chat', '已完成');
    const first = await until(s => s.stopped && s.pose);
    const dx = first.pose.x - start.pose.x;
    assert(motors.length > 0 && Math.abs(dx - .03) < .006, 'Unexpected bench travel: ' + dx);
    console.log('PASS text intent, confirm, simulated encoder + STOP, travel', dx, 'm');

    const doneId = await propose(1);
    const done = await until(s => s.requestId === doneId && s.stage === 'completed' && s.stopped && s.pose);
    assert(Math.abs(done.pose.x - first.pose.x - .01) < .006);
    await page.locator('#chat .mission[data-stage=done]').nth(1).waitFor();
    console.log('PASS MCP proposal, explicit confirmation, completed');

    const cancelId = await propose(10);
    await until(s => s.requestId === cancelId && s.stage === 'running' && s.pose?.x > done.pose.x);
    await page.keyboard.press('Escape');
    await wait('#chat', '已中止');
    await until(s => s.requestId === cancelId && s.stage === 'cancelled' && s.stopped);
    const stoppedCount = motors.length;
    await sleep(500);
    assert.equal(motors.length, stoppedCount);
    assert((await status()).stopped);
    assert.deepEqual(errors, []);
    console.log('PASS MCP motion interrupted, cancelled, no restart');
    await page.click('#newTask');
    await page.fill('#prompt', '帮我找插头');
    await page.click('#send');
    await wait('#chat', '0.369');
    const count = motors.length;
    await page.fill('#prompt', '再靠近它一点');
    await page.click('#send');
    await wait('#motionSource', '插头');
    assert.equal(motors.length, count);
    await page.click('#executeMotion');
    await wait('#chat', '0.369 → 0.526');
    assert.equal(await page.locator('#chat [data-field=match]').count(), 1);
    assert((await status()).stopped);
    assert.deepEqual(errors, []);
    console.log('PASS retained candidate, moved after confirmation, compared a new frame after STOP');
  } catch (e) {
    console.error({lastStatus, errors, urls, motors: motors.slice(-3)}, await page.evaluate(() =>
      ['msg', 'chat', 'proposed'].map(id => document.getElementById(id)?.textContent.slice(-240))).catch(() => []));
    throw e;
  } finally {
    ws?.close();
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
