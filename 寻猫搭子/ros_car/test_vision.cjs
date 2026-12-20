// node ros_car/test_vision.cjs — fully offline, no camera, vehicle or ROS server.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const origin = 'http://127.0.0.1:18765';
const question = '描述一下你眼前的画面';
const answer = '前方有一个花盆。';
const staleAnswer = '上一轮的回答，不能进入新任务。';
const vision = '/api/cam/vision';

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const context = await browser.newContext({viewport: {width: 1360, height: 880}, serviceWorkers: 'block'});
  const page = await context.newPage();
  const errors = [], requests = [];
  const firstFrame = Promise.withResolvers(), delayed = Promise.withResolvers();
  const settled = Promise.withResolvers();
  let camera, frame = 0, offline = false, holdReply = false;
  page.setDefaultTimeout(7000);
  page.on('pageerror', e => errors.push(e.message));
  const chat = page.locator('#chat');
  const ask = async () => {
    await page.fill('#prompt', question);
    await page.click('#send');
  };
  // Use different solid colours for the live camera and the uploaded reference.
  // Re-encoding a JPEG can change its bytes, so check decoded pixels.
  const image = colour => page.evaluate(colour => {
    const c = document.createElement('canvas');
    c.width = 640;
    c.height = 480;
    const g = c.getContext('2d');
    g.fillStyle = colour;
    g.fillRect(0, 0, c.width, c.height);
    return c.toDataURL('image/jpeg').split(',')[1];
  }, colour);
  async function checkCamera(req) {
    assert.equal(req.method(), 'POST');
    const {prompt, jpeg} = req.postDataJSON();
    assert(prompt?.trim(), 'A nonempty prompt is required');
    assert.match(jpeg, /^\/9j\/[A-Za-z0-9+/]+=*$/, 'Expected a bare base64 JPEG');
    const pixel = await page.evaluate(async data => {
      const img = new Image();
      img.src = 'data:image/jpeg;base64,' + data;
      await img.decode();
      const g = document.createElement('canvas').getContext('2d');
      g.drawImage(img, 0, 0, 1, 1);
      return [...g.getImageData(0, 0, 1, 1).data];
    }, jpeg);
    assert([22, 130, 112].every((component, i) => Math.abs(component - pixel[i]) < 8),
           'Expected camera pixels, got ' + pixel);
  }
  try {
    await context.routeWebSocket('**/*', socket => {
      errors.push('Unexpected socket ' + socket.url());
      return socket.close();
    });
    await page.addInitScript(() => {
      window.WebSocket = class {
        constructor() { throw new Error('WebSocket disabled in offline test'); }
      };
    });
    await context.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === '/drive') return route.fulfill({
        path: path.join(__dirname, '..', 'drive.html'), contentType: 'text/html',
        headers: {'Content-Security-Policy': 'connect-src ' + origin}
      });
      if (url.pathname === '/frame') {
        if (req.headers()['x-detect'] === '1') errors.push('Unexpected YOLO request');
        if (offline) return route.fulfill({status: 503, body: 'Camera unavailable'});
        await firstFrame.promise;
        return route.fulfill({body: camera, contentType: 'image/jpeg', headers: {
          'X-Frame': String(++frame), 'X-Result': '[640,480,5,[],0,"preview"]'
        }});
      }
      if (url.pathname === vision) {
        requests.push(req);
        if (holdReply) {
          await delayed.promise;
          try {
            await route.fulfill({json: {answer: staleAnswer, model: 'old-model'}});
          } finally { settled.resolve(); }
          return;
        }
        return route.fulfill({json: {answer, model: 'mock-vl'}});
      }
      if (['/api/cam/announce', '/api/cam/stop', '/agent/forget'].includes(url.pathname))
        return route.fulfill({json: {played: true}});
      if (url.pathname.startsWith('/agent/')) errors.push('Unexpected task ' + url.pathname);
      return route.abort();
    });
    await page.goto(origin + '/drive');
    camera = Buffer.from(await image('#168270'), 'base64');
    const reference = Buffer.from(await image('#da2a49'), 'base64');
    assert(await page.isHidden('#video'));
    const opening = page.waitForRequest(origin + '/frame');
    await ask();
    await opening;
    await page.waitForTimeout(150);
    assert.equal(requests.length, 0, 'Standby cover must never reach the model');
    firstFrame.resolve();
    await chat.getByText(answer, {exact: false}).first().waitFor();
    await chat.getByText('mock-vl', {exact: false}).first().waitFor();
    assert(await page.isVisible('#video'));
    assert.equal(requests.length, 1);
    await checkCamera(requests[0]);
    console.log('PASS auto-open, fresh camera JPEG, visible answer and model');

    holdReply = true;
    const pending = page.waitForRequest(origin + vision);
    await ask();
    await pending;
    await page.click('#newTask');
    delayed.resolve();
    await Promise.race([
      settled.promise,
      new Promise((_, reject) => setTimeout(() => reject(new Error('Late reply was never released')), 3000).unref())
    ]);
    holdReply = false;
    await page.waitForTimeout(200);
    assert.doesNotMatch(await chat.innerText(), /上一轮的回答|old-model/);
    assert.equal(requests.length, 2);
    console.log('PASS resetting the conversation discards the old reply');

    await page.setInputFiles('#file', {name: 'reference.jpg', mimeType: 'image/jpeg', buffer: reference});
    await page.locator('#attached').waitFor();
    assert.equal(requests.length, 2, 'Attaching a file should not call vision');
    await ask();
    await page.waitForTimeout(800);
    assert.deepEqual(errors, []);
    assert(await page.isHidden('#taskArea'), 'An attached photo started a search');
    if (requests.length > 2) await checkCamera(requests[2]);
    console.log('PASS reference image does not start search or replace the camera');

    await page.click('#newTask');
    if (await page.isVisible('#camOff')) await page.click('#camOff');
    assert(await page.isHidden('#video'));
    const count = requests.length;
    offline = true;
    const failure = page.waitForResponse(r => r.url() === origin + '/frame' && r.status() === 503);
    await ask();
    await failure;
    await page.waitForTimeout(3000);
    assert.equal(requests.length, count, 'A failed stream submitted stale pixels or the cover');
    assert(await page.isHidden('#video'));
    assert.deepEqual(errors, []);
    console.log('PASS failed camera does not send an image, no search or socket activity');
  } catch (error) {
    console.error({frame, visionRequests: requests.length, errors,
      chat: await chat.innerText({timeout: 500}).catch(() => '')});
    throw error;
  } finally {
    firstFrame.resolve();
    delayed.resolve();
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
