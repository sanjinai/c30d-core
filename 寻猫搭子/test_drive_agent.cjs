// Offline integration test. Mock both transports before loading the page.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 const p=await browser.newPage({viewport:{width:1200,height:940},serviceWorkers:'block',offline:true});
 const errors=[],url='http://127.0.0.1:18765/drive';
 p.on('pageerror',e=>errors.push(e.message));
 p.setDefaultTimeout(4200);
 const bottle=(s,x=270)=>['bottle',s,x,90,100,185];
 let boxes=[],seq=0,fault='',jpeg,spoken=[];
 try{
  await p.route('**/*',async r=>{
   if(r.request().url()===url)return r.fulfill({path:path.join(__dirname,'drive.html'),contentType:'text/html'});
   if(r.request().url().endsWith('/api/cam/announce')){
    spoken.push(r.request().postDataJSON().text);
    return r.fulfill({json:{model:'CAM mock',played:true}});
   }
   if(r.request().url().endsWith('/agent/inspect'))return r.fulfill({json:{match:{score:.75,state:'possible'}}});
   // No classifier proposal: exercise the local parser without opening an intent socket.
   if(r.request().url().endsWith('/agent/intent'))return r.fulfill({json:{}});
   if(r.request().url().endsWith('/agent/forget'))return r.fulfill({json:{}});
   if(r.request().url().endsWith('/agent/plan'))return r.fulfill({json:{target:r.request().postDataJSON().prompt.includes('猫')?'橘白猫':'瓶子',length:10,width:3,step:1,token:'mock',engine:'测试',stops:36}});
   if(r.request().url()!=='http://127.0.0.1:18765/frame'||fault==='offline')return r.abort();
   return r.fulfill({body:jpeg,contentType:'image/jpeg',headers:{
    'X-Frame':String(fault==='frozen'?seq:++seq),
    'X-Result':fault==='invalid'?'{}':JSON.stringify([640,480,24,boxes,4,r.request().headers()['x-detect']==='1'?'yolo':'preview'])
   }});
  });
  await p.addInitScript(()=>{
   window.sent=[];window.motor=[0,0,0,0];window.t=0;window.pos=[0,0,0,0];
   window.WebSocket=class{
    constructor(){window.peer=this;this.readyState=1;this.bufferedAmount=0}
    close(){this.readyState=3}
    send(v){
     window.sent.push(v);const [,l,r]=v.split(' ').map(Number);
     window.motor=v==='s'?[0,0,0,0]:[r,l,r,l];
     this.bufferedAmount=v.length;setTimeout(()=>this.bufferedAmount=0,3);
    }
   };
   window.speechSynthesis.speak=()=>{throw Error('Unexpected desktop speech')};
   setInterval(()=>{
    if(!window.peer||peer.readyState!==1||window.stall)return;
    t+=150;const run=motor.some(Boolean);if(!run&&window.dropStop)return;
    if(!window.slip)window.pos=pos.map((n,i)=>n+motor[i]*3);
    peer.onmessage({data:'t T '+t+' '+(run?'RUN':'STOP')+' tgt='+motor+' spd='+motor+' pwm='+motor+' enc='+pos});
   },150);
  });
  await p.goto(url);
  jpeg=Buffer.from(await p.evaluate(()=>{
   const c=document.createElement('canvas');c.width=640;c.height=480;
   const g=c.getContext('2d');g.fillStyle='#557777';g.fillRect(0,0,640,480);g.fillStyle='#bce070';g.fillRect(270,90,100,185);
   return c.toDataURL('image/jpeg').split(',')[1];
  }),'base64');
  const wait=async (fragment,id='decision')=>p.waitForFunction(([id,s])=>document.getElementById(id).textContent.includes(s),[id,fragment]);
  const step=p.locator('#step');
  const press=async (label)=>{
   await wait(label,'step');await p.waitForFunction(()=>!document.getElementById('step').disabled);
   await step.scrollIntoViewIfNeeded();const b=await step.boundingBox();
   await p.mouse.move(b.x+20,b.y+18);await p.mouse.down();
  };
  async function execute(label,expected,next){
   const n=await p.evaluate(()=>window.sent.length);
   await press(label);
   await p.waitForFunction(n=>window.sent.length>n&&window.sent.at(-1)==='s',n);
   boxes=next;await p.mouse.up();
   const messages=await p.evaluate(n=>window.sent.slice(n),n);
   assert(messages.length>=3,JSON.stringify(messages));assert(messages.slice(0,-1).every(m=>m===expected));assert.equal(messages.at(-1),'s');
  }
  if(!process.env.EXTENDED_ONLY){
  await p.fill('#prompt','帮我在桌子上找一瓶水');await p.click('#send');await p.waitForTimeout(600);
  assert(await step.isDisabled());await p.click('#connect');await wait('向前搜寻','step');
  assert.deepEqual(await p.evaluate(()=>window.sent),[]);
  await execute('向前搜寻','v 10 10',[bottle(.60)]);
  await wait('未超过');assert(await step.isDisabled());
  boxes=[bottle(.68)];await execute('前进复看','v 10 10',[bottle(.82)]);
  await wait('0.680 → 0.820');assert(await step.isDisabled());assert(await p.isVisible('#evidence'));
  await wait('CAM 已播报','audioText');assert.deepEqual(spoken,['(年轻女声，温柔清晰，语速适中)发现疑似瓶子，请确认。']);
  console.log('PASS no auto-start, seek, strict threshold, encoder + STOP, verified improvement and announcement');
  for(const score of [.68,.54]){
   boxes=[bottle(.68)];await p.click('#again');
   await execute('前进复看','v 10 10',[bottle(score)]);await wait('未提高','pathNote');
   assert(await step.isDisabled());await p.selectOption('#side','left');
   await execute('向左微转','v -10 10',[]);await execute('沿侧路','v 10 10',[]);await execute('向右微转','v 10 -10',[]);
   await wait('向前搜寻','step');assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  }
  console.log('PASS no increase and decrease, attended three-step detour and resume');
  boxes=[bottle(.78,55),bottle(.76)];await wait('多个同类');assert(await step.isDisabled());
  boxes=[bottle(.81)];await p.click('#again');await execute('前进复看','v 10 10',[bottle(.88,35)]);
  await wait('无法对应');assert(await step.isDisabled());
  boxes=[['chair',.78,160,155,260,270]];await p.click('#again');await wait('近处可能受阻');assert(await step.isDisabled());
  // The previous candidate is awaiting review. Start a new search so
  // the risk warning cannot overwrite that candidate's confirmation card.
  await p.click('#newTask');await p.fill('#prompt','帮我找一瓶水');await p.click('#send');await wait('近处可能受阻');
  const beforeRisk=await p.evaluate(()=>window.sent.length);
  boxes=[['person',.26,12,25,34,55]];await wait('疑似人 · 画面左侧 · 中下部以外 · 置信度 0.26');
  assert(await step.isDisabled());await wait('停车观察','chat');
  await p.fill('#prompt','为什么停车了？');await p.click('#send');await wait('当前已停稳。疑似人','chat');
  await p.fill('#prompt','现在还可以用agent做什么');await p.click('#send');await wait('暂时不能自主绕障','chat');
  const border=()=>p.evaluate(()=>Array.from(document.getElementById('boxes').getContext('2d').getImageData(12,65,1,1).data));
  assert.deepEqual(await border(),[255,84,101,255]);
  boxes=[['dog',.66,275,230,90,180]];await wait('疑似狗 · 画面中央 · 覆盖中下部 · 置信度 0.66');
  assert(await step.isDisabled());assert.equal((await border())[3],0);
  boxes=[];await wait('向前搜寻','step');assert.equal(await p.evaluate(()=>window.sent.length),beforeRisk);
  boxes=[['cat',.83,260,120,120,175]];await wait('疑似猫 · 画面中央 · 中下部以外 · 置信度 0.83');assert(await step.isDisabled());
  await p.selectOption('#target','cat',{force:true});await wait('保持距离');assert(await step.isDisabled());
  console.log('PASS multiple targets, wrong match, near foreground, animals');
  boxes=[];await p.selectOption('#target','bottle',{force:true});await p.evaluate(()=>window.slip=true);
  await execute('向前搜寻','v 10 10',[]);await wait('计数未按预期');assert(await step.isDisabled());
  await p.evaluate(()=>window.slip=false);
  for(const problem of ['invalid','frozen','stall','release','offline']){
   await p.click('#again');await press('向前搜寻');
   if(problem==='stall')await p.evaluate(()=>window.stall=true);
   else if(problem==='release')await p.mouse.up();
   else fault=problem;
   await p.waitForFunction(()=>window.sent.at(-1)==='s');await p.mouse.up();
   fault='';await p.evaluate(()=>window.stall=false);await p.waitForTimeout(900);
   assert(await step.isDisabled(),problem);assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  }
  console.log('PASS missing wheel movement, invalid metadata, frozen frame, stale telemetry, early release, frame outage');
  await p.setViewportSize({width:390,height:844});
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth),390);
  assert.deepEqual(errors,[]);console.log('PASS mobile width and JS runtime');
  await p.click('#connect');await p.click('#newTask');boxes=[bottle(.88)];
  const before=spoken.length;
  await p.fill('#prompt','帮我在桌子上找一瓶水');await p.click('#send');await wait('CAM 已播报','audioText');
  await p.waitForTimeout(700);assert.equal(spoken.length,before+1);assert(await step.isDisabled());
  await p.click('#newTask');await p.click('#device');await p.uncheck('#voiceToggle');await p.click('#deviceModal .close');
  await p.fill('#prompt','帮我在桌子上找一瓶水');await p.click('#send');await wait('发现疑似');await p.waitForTimeout(450);assert.equal(spoken.length,before+1);
  console.log('PASS camera-only candidate speaks once on CAM, muted mode stays quiet');
  }
  const say=async phrase=>{await p.fill('#prompt',phrase);await p.press('#prompt','Enter')};
  await p.setViewportSize({width:1360,height:820});await p.click('#newTask');boxes=[];
  if(!await p.isChecked('#notify'))await p.click('#notify');
  await say('我现在着急要找一个走失的小猫');await wait('小猫的近照','chat');
  assert(await p.isVisible('#clues'));assert(await p.isHidden('#taskArea'));
  await say('没有照片');await wait('毛色','chat');
  await say('一只橘白猫，蓝色项圈');await wait('找猫任务','chat');await wait('待确认','chat');
  await p.click('[data-field=accept]');await wait('已完成','chat');
  await say('我现在要找一个走丢的小孩');await wait('孩子的衣服','chat');
  assert(await p.isVisible('#clues'));await p.click('#newTask');
  await say('我要找一个物品');await wait('找物','clueKind');
  await p.setInputFiles('#file',{name:'bottle.jpg',mimeType:'image/jpeg',buffer:jpeg});await p.waitForSelector('#attached');
  await p.click('#send');await wait('找物任务','chat');await wait('待确认','chat');
  assert(await p.isVisible('[data-field=reference]'));
  console.log('PASS follow-up questions, photo and text tasks, score, confirm and history');
  await p.click('#newTask');await p.click('#connect');await wait('已就绪','msg');await p.press('#speed','End');
  const n=await p.evaluate(()=>window.sent.length);
  await say('前进 1 米');await wait('1–20','chat');assert.equal(await p.evaluate(()=>window.sent.length),n);
  await say('前进 1 厘米');await wait('已完成','chat');
  const msgs=await p.evaluate(n=>window.sent.slice(n),n);
  assert(msgs.length>1&&msgs.slice(0,-1).every(m=>m==='v 10 10'));assert.equal(msgs.at(-1),'s');
  await say('左转 30 度');await p.waitForFunction(()=>window.sent.at(-1)==='v -20 20');
  await p.keyboard.press('Escape');assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');await wait('已中止','chat');
  console.log('PASS bounded direct commands, rejection of out-of-range distance, independent speed, cancel');
  for(const [phrase,proposal,velocity] of [
   ['往前走一点','前进 3 厘米','v 10 10'],
   ['向右转一点','右转 15°','v 10 -10']
  ]){
   await p.click('#newTask');await wait('已就绪','msg');
   const start=await p.evaluate(()=>window.sent.length);
   for(const accept of [false,true]){
    await say(phrase);await p.waitForSelector('#confirmMotion[open]');
    assert.equal(await p.textContent('#proposed'),proposal);
    await p.waitForTimeout(300);
    assert.equal(await p.evaluate(()=>window.sent.length),start);
    await p.click(accept?'#executeMotion':'#confirmMotion .close');
    await p.waitForSelector('#confirmMotion',{state:'hidden'});
    if(!accept)assert.equal(await p.evaluate(()=>window.sent.length),start);
   }
   await wait('已完成','chat');
   const sequence=await p.evaluate(n=>window.sent.slice(n),start);
   assert(sequence.length>1&&sequence.slice(0,-1).every(m=>m===velocity));
   assert.equal(sequence.at(-1),'s');
   console.log('PASS',phrase,proposal,'cancel stays idle, confirmation moves then stops');
  }
  for(const [phrase,turn] of [
   ['前进10cm，再右转30度',['v 20 -20','v 10 -10']],
   ['前进10厘米，再左转30度',['v -20 20','v -10 10']]
  ]){
   await p.click('#newTask');await wait('已就绪','msg');
   const pairStart=await p.evaluate(()=>window.sent.length);
   await say(phrase);
   await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
   await p.waitForFunction(()=>document.querySelector('.mission[data-stage=done]'),null,{timeout:12500});
   const pair=await p.evaluate(n=>window.sent.slice(n),pairStart);
   const brake=pair.indexOf('s');
   assert(brake>0&&brake<pair.length-2&&pair.slice(0,brake).every(m=>m==='v 10 10'));
   assert(pair.slice(brake+1,-1).every(m=>turn.includes(m)));assert.equal(pair.at(-1),'s');
   console.log('PASS',phrase,'confirmed stop after each action');
  }
  const beforeDraft=await p.evaluate(()=>window.sent.length);
  await say('向前走一点，然后向右侧转');await wait('前进 3 厘米 → 右转 15°','proposed');
  assert(await p.isVisible('#confirmMotion'));assert.equal(await p.evaluate(()=>window.sent.length),beforeDraft);
  await p.click('#confirmMotion .close');
  await say('前进10cm再右转300度');await say('前进 1 厘米，再随便走');await say('前进10cm再前进20cm');
  assert.equal(await p.evaluate(()=>window.sent.length),beforeDraft);
  await say('向前走一点，然后向右侧转');await p.click('#executeMotion');
  await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
  await p.keyboard.press('Escape');await p.waitForTimeout(600);
  assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  assert(await p.evaluate(n=>window.sent.slice(n).every(m=>m==='s'||m==='v 10 10'),beforeDraft));
  await say('先前进1厘米然后左转30度');
  await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
  await p.evaluate(()=>window.dropStop=true);await p.waitForFunction(()=>window.sent.at(-1)==='s');
  const blocked=await p.evaluate(()=>window.sent.length);await p.waitForTimeout(2000);await p.evaluate(()=>window.dropStop=false);
  await p.waitForTimeout(550);assert(await p.evaluate(n=>window.sent.slice(n).every(m=>m==='s'),blocked));
  console.log('PASS vague command confirmation/cancellation, invalid second step and missing STOP never advance');
  if(process.env.SEQUENCE_ONLY)return;
  await p.click('#newTask');await say('帮我在桌子上找一瓶水');await wait('搜寻中','chat');
  const initial=spoken.length;
  await p.click('#auto');await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
  boxes=[bottle(.839)];await wait('0.839','chat');await wait('CAM 已播报','audioText');
  await p.waitForTimeout(700);assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  assert.equal(spoken.length,initial+1);assert(await p.isVisible('[data-field=accept]'));
  console.log('PASS moving search stops on candidate, capture and CAM speech at 0.839 once');
  boxes=[];await p.click('[data-field=retry]');await wait('搜寻中','chat');
  await p.click('#auto');await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
  boxes=[['person',.75,10,40,130,380]];await p.waitForFunction(()=>window.sent.at(-1)==='s');await p.waitForTimeout(800);
  assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  boxes=[];await p.click('#auto');await p.waitForFunction(()=>window.sent.at(-1)==='v 10 10');
  await p.evaluate(()=>window.dispatchEvent(new Event('blur')));assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');
  await p.waitForTimeout(800);const old=await p.evaluate(()=>window.sent.length);await p.click('#auto');
  await p.waitForFunction(()=>document.getElementById('chat').textContent.includes('已行驶 5 段'),null,{timeout:19000});
  const run=await p.evaluate(old=>window.sent.slice(old),old);
  assert.equal(run.filter(m=>m==='s').length,5);assert(run.every(m=>m==='s'||m==='v 10 10'));
  await p.waitForTimeout(1200);assert.equal(await p.evaluate(()=>window.sent.at(-1)),'s');assert.deepEqual(errors,[]);
  console.log('PASS human obstruction, blur, finite five-leg scan, no restart');
 }catch(err){
  console.error(await p.evaluate(()=>[document.getElementById('decision').textContent,document.getElementById('msg').textContent,document.getElementById('chat').textContent.slice(-240),window.sent?.slice(-8)]),errors);
  throw err;
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
