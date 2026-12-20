// node ros_car/test_guide.cjs — offline chair approach and attended bottle sweep.
// All HTTP requests are intercepted. The simulated ESP never opens a socket.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'http://127.0.0.1:18765';
const chair = ['chair', .9, 260, 90, 120, 180];
const near = ['chair', .92, 246, 90, 148, 260]; // bottom = 350 / 480
const person = ['person', .93, 95, 40, 120, 350];
const bottle = ['bottle', .91, 276, 90, 88, 178];

function simulateESP() {
  const sim = window.sim = {
    motor: [0, 0, 0, 0], enc: [0, 0, 0, 0], time: 0, legs: [], wire: [],
    errors: [], dropStop: false, ack: true, accelerated: false
  };
  let socket, leg;
  window.WebSocket = class {
    constructor(url) {
      if (!url.endsWith('/ws')) throw Error('Unexpected simulated endpoint ' + url);
      socket = this;
      this.readyState = 1;
      this.bufferedAmount = 0;
    }
    close() { this.readyState = 3; }
    send(value) {
      sim.wire.push(value);
      if (value === 's') {
        if (leg) {
          leg.brake = performance.now();
          leg.travel = sim.enc.map((n, i) => n - leg.from[i]);
          leg = null;
          sim.ack = false;
        }
        sim.motor.fill(0);
        return;
      }
      if (!/^v -?\d+ -?\d+$/.test(value)) throw Error('Unknown vehicle message ' + value);
      if (!sim.ack) sim.errors.push('Movement before a fresh STOP report');
      const [, left, right] = value.split(' ').map(Number);
      if (!leg) {
        leg = {from: sim.enc.slice(), commands: [], start: performance.now()};
        sim.legs.push(leg);
      }
      leg.commands.push(value);
      sim.motor = [right, left, right, left];
      this.bufferedAmount = value.length;
      setTimeout(() => { this.bufferedAmount = 0; }, 3);
    }
  };
  window.speechSynthesis.speak = () => { throw Error('Unexpected desktop speech'); };
  (function report() {
    // One firmware report covers three 50 ms encoder intervals. Accelerate
    // the board clock only during the long eight-turn scan.
    setTimeout(report, sim.accelerated ? 65 : 150);
    if (socket?.readyState !== 1 || !socket.onmessage) return;
    sim.time += 150;
    const moving = sim.motor.some(Boolean);
    if (!moving && sim.dropStop) return;
    if (!moving && !sim.ack) {
      sim.ack = true;
      sim.legs.at(-1).stop = performance.now();
    }
    sim.enc = sim.enc.map((n, i) => n + 3 * sim.motor[i]);
    const wheels = sim.motor.join(',');
    socket.onmessage({data: 't T ' + sim.time + (moving ? ' RUN' : ' STOP') +
      ' tgt=' + wheels + ' spd=' + wheels + ' pwm=' + wheels + ' enc=' + sim.enc});
  })();
}

async function scenario(browser, label, exercise) {
  const context = await browser.newContext({viewport: {width: 1440, height: 940}, serviceWorkers: 'block'});
  const p = await context.newPage();
  const scene = {boxes: [chair], spoken: [], seq: 0, detected: 0};
  const errors = [];
  let jpeg;
  p.setDefaultTimeout(7000);
  p.on('pageerror', e => errors.push(e.message));
  const state = () => p.evaluate(() => window.sim);
  const waitLeg = (i, field = 'start', timeout = 7000) =>
    p.waitForFunction(([i, field]) => window.sim.legs[i]?.[field] > 0, [i, field], {timeout});
  const controls = {p, state, waitLeg, scene};
  try {
    await context.routeWebSocket('**/*', ws => {
      errors.push('Blocked real socket ' + ws.url());
      return ws.close();
    });
    await p.addInitScript(simulateESP);
    await context.route('**/*', route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === '/drive') return route.fulfill({
        path: path.join(__dirname, '..', 'drive.html'), contentType: 'text/html',
        headers: {'Content-Security-Policy': 'connect-src ' + origin,
                  'Permissions-Policy': 'camera=(), microphone=()'}
      });
      if (url.pathname === '/frame') {
        const detect = req.headers()['x-detect'] === '1';
        if (detect) scene.detected++;
        return route.fulfill({body: jpeg, contentType: 'image/jpeg', headers: {
          'X-Frame': String(++scene.seq),
          'X-Result': JSON.stringify([640, 480, 20, detect ? scene.boxes : [], 4, detect ? 'yolo' : 'preview'])
        }});
      }
      if (url.pathname === '/api/cam/announce') {
        scene.spoken.push(req.postDataJSON().text);
        return route.fulfill({json: {played: true, model: 'mock-cam'}});
      }
      if (url.pathname === '/agent/plan')
        return route.fulfill({json: {target: '瓶子', length: 10, width: 3, step: 1, token: 'mock', engine: '测试', stops: 36}});
      if (['/agent/forget', '/api/cam/stop'].includes(url.pathname)) return route.fulfill({json: {}});
      return route.abort();
    });
    await p.goto(origin + '/drive');
    jpeg = Buffer.from(await p.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 640; canvas.height = 480;
      const g = canvas.getContext('2d');
      g.fillStyle = '#506b62'; g.fillRect(0, 0, 640, 480);
      g.fillStyle = '#f2cb77'; g.fillRect(260, 90, 120, 180);
      return canvas.toDataURL('image/jpeg').split(',')[1];
    }), 'base64');
    assert.equal(await p.inputValue('#transport'), 'direct');
    await p.click('#connect');
    await p.waitForFunction(() => document.querySelector('#msg').textContent.includes('已就绪'));
    await p.click('#vision');
    await p.locator('#video').waitFor();
    await p.fill('#prompt', '去椅子旁边转一圈找瓶子');
    await p.click('#send');
    await p.locator('#guideStart').waitFor();
    await p.waitForTimeout(900);
    assert.equal((await state()).legs.length, 0, 'Moved before guideStart');
    await p.fill('#prompt', '继续');
    await p.click('#send');
    await p.waitForFunction(()=>document.querySelector('#chat').textContent.includes('确认空旷'));
    assert.equal((await state()).legs.length,0);
    await p.click('#guideStart');
    await waitLeg(0);
    assert(scene.detected >= 3, 'Movement without three observation frames');
    assert.equal((await state()).legs[0].commands[0], 'v 10 10');
    await exercise(controls);
    const sim = await state();
    assert.deepEqual(errors.concat(sim.errors), []);
    assert(sim.motor.every(n => n === 0));
    assert(sim.legs[0].commands.every(v => v === 'v 10 10'));
    assert(sim.legs.slice(1).every(leg => leg.commands.every(v => /^v (10|20) -\1$/.test(v))),
           'Sweep may only turn right in place');
    console.log('PASS', label);
  } catch (err) {
    console.error(label, errors, scene, await p.evaluate(() => ({
      chat: document.querySelector('#chat')?.innerText.slice(-300),
      msg: document.querySelector('#msg')?.textContent,
      commands: window.sim?.wire.slice(-8), legs: window.sim?.legs.length
    })).catch(() => null));
    throw err;
  } finally { await context.close(); }
}

function checkDistance(leg) {
  assert(leg.travel.every(ticks => Math.abs(ticks * .093 - 30) < 5),
         'Expected approximately 3 cm from each wheel: ' + leg.travel);
}

async function beginSweep({p, state, waitLeg, scene}) {
  await waitLeg(0, 'brake');
  scene.boxes = [near];
  await waitLeg(0, 'stop');
  checkDistance((await state()).legs[0]);
  await p.locator('#guideSweep:enabled').waitFor();
  await p.waitForTimeout(800);
  assert.equal((await state()).legs.length, 1, 'Moved before arrival confirmation');
  await p.evaluate(() => { window.sim.accelerated = true; });
  await p.click('#guideSweep');
  scene.boxes = [];
  await waitLeg(1);
}

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  try {
    for (const [reason, boxes] of [['chair lost', []], ['person entered view', [chair, person]]]) {
      await scenario(browser, reason + ', immediate stop and no restart', async ({p, scene, state, waitLeg}) => {
        scene.boxes = boxes;
        await waitLeg(0, 'brake', 1250);
        await waitLeg(0, 'stop');
        const first = (await state()).legs[0];
        assert(first.travel.every(n => n * .093 < 25), 'Hazard failed to interrupt the first leg');
        scene.boxes = [chair];
        await p.waitForTimeout(1400);
        assert.equal((await state()).legs.length, 1);
      });
    }
    await scenario(browser, 'missing STOP blocks the next segment', async ({p, state, waitLeg}) => {
      await p.evaluate(() => { window.sim.dropStop = true; });
      await waitLeg(0, 'brake');
      checkDistance((await state()).legs[0]);
      await p.waitForTimeout(2200);
      assert.equal((await state()).legs.length, 1);
      await p.evaluate(() => { window.sim.dropStop = false; });
      await p.waitForTimeout(1400);
      assert.equal((await state()).legs.length, 1, 'Late STOP restarted motion');
    });
    await scenario(browser, 'arrival confirmation, bottle, brake and CAM announcement', async fixture => {
      const {p, scene, state, waitLeg} = fixture;
      await beginSweep(fixture);
      const spokenBefore = scene.spoken.length;
      const voice = p.waitForRequest(req => req.url() === origin + '/api/cam/announce' &&
        /瓶/.test(req.postDataJSON().text));
      scene.boxes = [bottle];
      await Promise.all([voice, waitLeg(1, 'stop')]);
      await p.waitForFunction(() => {
        const chat = document.querySelector('#chat').textContent;
        return /瓶/.test(chat) && /发现|疑似|候选|找到|检测到|检出/.test(chat);
      });
      await p.waitForTimeout(900);
      assert.equal(scene.spoken.slice(spokenBefore).filter(t => /瓶/.test(t)).length, 1);
      assert.equal((await state()).legs.length, 2);
    });
    await scenario(browser, 'do not announce without a fresh STOP', async fixture => {
      const {p, scene, waitLeg} = fixture;
      await beginSweep(fixture);
      await p.evaluate(()=>window.sim.dropStop=true);
      scene.boxes = [bottle];
      await waitLeg(1,'brake');
      await p.waitForFunction(()=>document.querySelector('#chat').textContent.includes('停车未确认'));
      assert.equal(scene.spoken.length,0);
      await p.evaluate(()=>window.sim.dropStop=false);
      await p.waitForTimeout(500);
      assert.equal(scene.spoken.length,0);
    });
    await scenario(browser, 'person takes priority over a bottle', async fixture=>{
      const {p, scene, waitLeg}=fixture;
      await beginSweep(fixture);
      scene.boxes=[bottle,person];
      await waitLeg(1,'stop');
      await p.waitForTimeout(500);
      assert.equal(scene.spoken.length,0);
      assert.match(await p.innerText('#chat'),/人工核查/);
    });
    await scenario(browser, 'moved landmark invalidates pending sweep',async ({p,scene,waitLeg})=>{
      await waitLeg(0,'brake');scene.boxes=[near];
      await p.locator('#guideSweep:enabled').waitFor();
      scene.boxes=[];
      await p.locator('#guideSweep').waitFor({state:'hidden'});
      assert(await p.isDisabled('#guideStart'));
    });
    await scenario(browser, 'empty scan stops after eight confirmed right turns', async fixture => {
      await beginSweep(fixture);
      await fixture.waitLeg(8, 'stop', 45000);
      await fixture.p.waitForTimeout(1400);
      const {legs} = await fixture.state();
      assert.equal(legs.length, 9);
      assert(legs.every(leg => leg.stop >= leg.brake));
      for (const leg of legs.slice(1)) {
        const angle = Math.abs(leg.travel[0]) * .093 * 360 / (Math.PI * 175);
        assert(Math.abs(angle - 45) < 5, 'Unexpected estimated angle ' + angle);
      }
    });
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
