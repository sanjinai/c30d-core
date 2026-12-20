// node ros_car/test_cam_tools.cjs — local HTML only. No device or server needed.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'http://127.0.0.1:18765';
const active = {active: true, ready: true, mic: true, phase: 'listening',
                level: 0.1, caption: '看到了桌子', units: 1};

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const context = await browser.newContext({viewport: {width: 1360, height: 880}, serviceWorkers: 'block'});
  const page = await context.newPage();
  const errors = [], calls = [], frames = [];
  const panel = page.locator('dialog#camPanel');
  let camera;
  page.setDefaultTimeout(6000);
  page.on('pageerror', e => errors.push(e.message));
  const openPanel = async () => {
    if (!await panel.isVisible()) await page.click('#camTools');
    await panel.waitFor();
  };
  const response = action => page.waitForResponse(origin + '/api/live/' + action);
  const moreFrames = async n => {
    for (let i = 0; i < n; i++) await page.waitForResponse(origin + '/frame');
  };
  async function conversation(closeDialog) {
    await openPanel();
    const before = calls.length;
    const [beat] = await Promise.all([response('beat'), page.click('#talkStart')]);
    assert(beat.ok());
    await page.locator('#talkCaption').filter({hasText: active.caption}).waitFor();
    assert.deepEqual(calls.slice(before, before + 3), ['status', 'start', 'beat']);
    await Promise.all([
      response('stop'),
      closeDialog ? page.keyboard.press('Escape') : page.click('#talkEnd')
    ]);
    if (closeDialog) await panel.waitFor({state: 'hidden'});
    await page.waitForTimeout(700);
    assert.match(calls.slice(before).join(' '), /^status start (beat )+stop$/,
                 'Expected a single session and no beats after stop');
    const payloads = await page.evaluate(() => window.livePayloads);
    assert.equal(payloads.length, calls.filter(a => a === 'start' || a === 'beat').length);
    assert(payloads.every(p => p.jpeg), 'start and beat require a raw JPEG, got ' + JSON.stringify(payloads));
    console.log('PASS live JPEG session, caption and stop via', closeDialog ? 'dialog close' : 'end button');
  }
  try {
    await context.routeWebSocket('**/*', ws => {
      errors.push('Unexpected WS ' + ws.url());
      return ws.close();
    });
    await page.addInitScript(() => {
      window.WebSocket = class { constructor() { throw Error('Vehicle disabled'); } };
      if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = () => {
        throw Error('The browser microphone and camera must stay off');
      };
      // CDP can omit binary Blob bodies. Inspect the bytes in the page before routing.
      const nativeFetch = window.fetch.bind(window);
      window.livePayloads = [];
      window.fetch = async (resource, init) => {
        const url = new URL(resource.url || resource, location.href);
        if (/^\/api\/live\/(?:start|beat)$/.test(url.pathname)) {
          const body = resource instanceof Request ? resource.clone() : new Response(init?.body);
          const bytes = new Uint8Array(await body.arrayBuffer());
          window.livePayloads.push({size: bytes.length, jpeg:
            bytes.length > 4 && bytes[0] === 255 && bytes[1] === 216 &&
            bytes.at(-2) === 255 && bytes.at(-1) === 217});
        }
        return nativeFetch(resource, init);
      };
    });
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
        frames.push(detect);
        const boxes = detect ? [['bottle', .91, 250, 110, 76, 180]] : [];
        return route.fulfill({body: camera, contentType: 'image/jpeg', headers: {
          'X-Frame': String(frames.length),
          'X-Result': JSON.stringify([640, 480, 15, boxes, 3, detect ? 'yolo' : 'preview'])
        }});
      }
      if (/^\/api\/live\/(status|start|beat|stop)$/.test(url.pathname)) {
        const action = url.pathname.split('/').at(-1);
        calls.push(action);
        if (req.method() !== 'POST' || req.headers()['x-cam'] !== '1')
          errors.push('Invalid method or X-CAM header on ' + action);
        return route.fulfill({json: ['start', 'beat'].includes(action) ? active : {active: false}});
      }
      if (url.pathname === '/api/cam/stop') return route.fulfill({json: {stopped: true}});
      if (url.pathname !== '/favicon.ico') errors.push('Unexpected HTTP ' + url.pathname);
      return route.abort();
    });
    await page.goto(origin + '/drive');
    camera = Buffer.from(await page.evaluate(() => {
      const c = document.createElement('canvas');
      c.width = 640; c.height = 480;
      const g = c.getContext('2d');
      g.fillStyle = '#316762'; g.fillRect(0, 0, 640, 480);
      g.fillStyle = '#eed091'; g.fillRect(250, 110, 76, 180);
      return c.toDataURL('image/jpeg').split(',')[1];
    }), 'base64');
    await page.click('#vision');
    await page.locator('#video').waitFor();
    await moreFrames(2);
    assert.deepEqual(calls, []);
    await openPanel();
    await moreFrames(3);
    assert.deepEqual(calls, []);
    assert(!frames.some(Boolean));
    console.log('PASS preview and opening camera panel do not trigger live or YOLO');

    await conversation(false);
    await conversation(true);
    assert(!frames.some(Boolean));

    const before = calls.length;
    await openPanel();
    await page.click('#detectOnce');
    await page.locator('#chat').filter({hasText: '瓶子'}).waitFor();
    await moreFrames(4);
    assert.equal(frames.filter(Boolean).length, 1);
    assert.deepEqual(frames.slice(-4), [false, false, false, false]);
    assert.equal(calls.length, before);
    assert.deepEqual(errors, []);
    console.log('PASS single bottle detection, returns to preview only');
  } catch (e) {
    console.error({calls, frames: frames.slice(-12), errors,
      panel: await panel.innerText({timeout: 400}).catch(() => '')});
    throw e;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
