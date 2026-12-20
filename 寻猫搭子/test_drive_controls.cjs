const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
const browser=await chromium.launch({channel:'chrome',headless:true});
const p=await browser.newPage({viewport:{width:1360,height:820},hasTouch:true});
const errors=[],pageURL='http://127.0.0.1:18765/drive';
p.on('pageerror',e=>{errors.push(e.message);console.log(e.message)});
try{
 p.setDefaultTimeout(3300);
 await p.route('**/*',r=>r.request().url()===pageURL?r.fulfill({path:require('node:path').join(__dirname,'drive.html'),contentType:'text/html'}):r.abort());
 await p.addInitScript(()=>{
  window.log=[];window.WebSocket=class{constructor(url){window.peer=this;this.url=url;this.readyState=1;this.bufferedAmount=0}send(m){log.push(m)}close(){this.readyState=3}};
  window.t=0;window.report=(dt=1000)=>{window.t+=dt;peer.onmessage({data:'t T '+window.t+' STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=-200,67,0,10'})};
 });
 await p.goto(pageURL);
 await p.click('#connect');
 await p.evaluate(()=>peer.onmessage({data:'t '}));
 assert.match(await p.textContent('#msg'),/C30D 回传为空/);
 assert.equal(await p.textContent('#frames'),'0');
 await p.keyboard.press('w');
 assert.deepEqual(await p.evaluate(()=>log),[]);
 await p.evaluate(()=>report());
 assert((await p.textContent('#msg')).includes('1/2'));
 await p.waitForTimeout(1810);assert((await p.textContent('#msg')).includes('暂停控车'));
 await p.evaluate(()=>report());assert((await p.textContent('#msg')).includes('已就绪'));
 const stick=async s=>{const b=await p.locator(s).boundingBox();return {x:b.x+b.width/2,y:b.y+b.height/2}};
 const l=await stick('#leftStick'),r=await stick('#rightStick');
 const last=()=>p.evaluate(()=>window.log.at(-1));await p.mouse.move(l.x,l.y);await p.mouse.down();assert.equal(await last(),undefined);
 await p.mouse.move(l.x,l.y-40);await p.waitForTimeout(150);assert.equal(await last(),'v 10 10');await p.mouse.up();assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await p.mouse.move(r.x,r.y);await p.mouse.down();await p.mouse.move(r.x+40,r.y);
 assert.equal(await last(),'v 10 -10');await p.mouse.move(r.x,r.y);assert.equal(await last(),'s');await p.mouse.up();
 await p.evaluate(()=>report(200));const session=await p.context().newCDPSession(p);
 const touch=(type,pts)=>session.send('Input.dispatchTouchEvent',{type,touchPoints:pts});
 const A={...l,id:1},B={...r,id:2};await touch('touchStart',[A]);A.y-=40;await touch('touchMove',[A]);await touch('touchStart',[A,B]);B.x+=40;
 await touch('touchMove',[A,B]);await p.waitForTimeout(165);assert.equal(await last(),'v 10 0');await touch('touchEnd',[]);assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await p.selectOption('#layout','reverse');await p.mouse.move(l.x,l.y);await p.mouse.down();await p.mouse.move(l.x-40,l.y);
 assert.equal(await last(),'v -10 10');await p.evaluate(()=>window.dispatchEvent(new Event('blur')));assert.equal(await last(),'s');await p.mouse.up();

 const press=async k=>p.keyboard.down(k),release=async k=>p.keyboard.up(k);
 await p.evaluate(()=>report(200));await press('w');assert.equal(await last(),'v 10 10');
 await p.waitForTimeout(40);await press('a');assert.equal(await last(),'v 3 10');await release('a');await release('w');assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await press('s');assert.equal(await last(),'v -10 -10');
 await p.keyboard.press('Space');assert.equal(await last(),'s');await release('s');
 await p.evaluate(()=>report(200));await press('d');assert.equal(await last(),'v 10 -10');await release('d');
 await p.keyboard.press('Equal');assert.equal(await p.textContent('#level'),'15');await p.keyboard.press('Minus');
 assert.equal(await p.textContent('#estimate'),'约 0.019 m/s');
 await p.evaluate(()=>report(200));await p.press('#speed','End');
 assert.equal(await p.textContent('#level'),'80');assert.equal(await p.textContent('#estimate'),'约 0.149 m/s');
 await press('w');assert.equal(await last(),'v 80 80');
 await p.evaluate(()=>{window.t+=200;peer.onmessage({data:'t T '+window.t+' RUN tgt=80,80,80,80 spd=79,80,81,80 pwm=510,515,510,519 enc=-25,242,175,185'})});
 assert.match(await p.textContent('#actual'),/0\.149 m\/s/);
 await release('w');assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await p.keyboard.press('t');assert.equal(await last(),'v 20 -20');
 await p.keyboard.press('Escape');assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await p.press('#speed','Home');assert.equal(await p.textContent('#level'),'10');
 console.log('PASS manual 10–80, speed units and estimates, key release, one-tap turn capped at 20');
 await p.evaluate(()=>report(200));await p.focus('#prompt');const n=await p.evaluate(()=>log.length);
 await p.keyboard.type('wasd t');assert.equal(await p.evaluate(()=>log.length),n);await p.keyboard.press('Escape');
 await p.evaluate(()=>report(200));await p.keyboard.press('t');assert.equal(await last(),'v 10 -10');
 assert.equal(await p.textContent('#turnLabel'),'中止');
 for(let i=1;i<=74;i++){
  await p.evaluate(i=>{window.t+=200;peer.onmessage({data:'t T '+window.t+' RUN tgt=-10,10,-10,10 spd=-10,10,-10,10 pwm=-200,200,-200,200 enc='+[-200-40*i,67+40*i,-40*i,10+40*i]})},i);
  if(i<74)assert.notEqual(await last(),'s');
 }
 assert.equal(await last(),'s');assert.equal(await p.textContent('#turnLabel'),'转身');
 assert(await p.isDisabled('#turn'));await p.evaluate(()=>report(200));
 await press('t');await press('t');await release('t');assert.equal(await last(),'v 10 -10');
 await p.waitForTimeout(710);assert.equal(await last(),'s');
 await p.evaluate(()=>report(200));await p.click('#turn');await p.waitForTimeout(170);
 assert.equal(await last(),'v 10 -10');await p.click('#turn');assert.equal(await last(),'s');
 for(const key of ['Space','Escape','t','w']){
  await p.evaluate(()=>report(200));await p.keyboard.press('t');assert.equal(await last(),'v 10 -10');
  await p.keyboard.press(key);assert.equal(await last(),'s');
 }
 await p.evaluate(()=>report(200));await p.tap('#turn');assert.equal(await last(),'v 10 -10');
 await p.evaluate(()=>window.dispatchEvent(new Event('blur')));assert.equal(await last(),'s');
 console.log('PASS WASD, chords, speed, chat typing, one-tap turn, automatic stop, interrupt, loss and blur');
 await p.evaluate(()=>report(200));await p.mouse.move(r.x,r.y);await p.mouse.down();await p.mouse.move(r.x,r.y+40);assert.equal(await last(),'v -10 -10');
 await p.evaluate(()=>peer.onclose());assert.equal(await last(),'s');await p.mouse.up();
 await p.setViewportSize({width:390,height:844});
 assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth),390);assert.deepEqual(errors,[]);
 console.log('PASS jitter, two sticks, centre, two fingers, left-hand swap, blur, disconnect and mobile width');
}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
