// Offline end-to-end check of the original workbench; no real camera, vehicle or MAP.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin='http://127.0.0.1:18765';
const phrase='帮我前进半米，看看前面有没有红色的袋子';
const answer='前方有一个红色的袋子。';

function chassis(){
  const sim=window.sim={
    wire:[],moving:false,braking:false,enc:0,starts:[],stops:[],
    detections:0,postStop:0
  };
  let tick=0;
  window.WebSocket=class {
    constructor(){
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if(this.readyState!==1)return;
        // Accelerated feedback. Twelve RUN samples advance 1,080 counts (~10 cm).
        tick+=200;
        if(sim.moving)sim.enc+=90;
        else if(sim.braking){
          sim.stops.push(sim.enc);
          sim.braking=false;sim.postStop=0;
        }
        const w=sim.moving?'10,10,10,10':'0,0,0,0';
        this.onmessage?.({data:'t T '+tick+(sim.moving?' RUN':' STOP')+' tgt='+w+' spd='+w+
          ' pwm='+w+' enc='+Array(4).fill(sim.enc).join(',')});
      },80);
    }
    send(m){
      sim.wire.push(m);
      if(m==='s'&&sim.moving){sim.braking=true;sim.moving=false}
      if(m.startsWith('v ')&&!sim.moving){
        sim.starts.push({detections:sim.detections,stops:sim.stops.length,braking:sim.braking});
        sim.moving=true;
      }
    }
    close(){this.readyState=3}
  };
}

async function scenario(browser,interrupt,preview=true){
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
  const p=await ctx.newPage();
  const errors=[],requests=[];
  p.on('pageerror',e=>errors.push(e.message));
  p.setDefaultTimeout(4800);
  let seq=0,before,after;
  try{
    await ctx.routeWebSocket('**/*',s=>{errors.push('Unexpected socket');return s.close()});
    await ctx.route('**/*',async r=>{
      const req=r.request(), url=req.url();
      if(url===origin+'/drive')return r.fulfill({path:require('node:path').join(__dirname,'../drive.html'),
        contentType:'text/html',headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}});
      if(url===origin+'/frame'){
        if(!preview&&!(await p.evaluate(()=>sim.stops.length===5&&!sim.moving&&!sim.braking).catch(()=>true)))
          errors.push('Deferred preview started before the last stationary feedback');
        const detect=req.headers()['x-detect']==='1';
        if(detect)errors.push('Unexpected YOLO request during distance command');
        const frame=await p.evaluate(detect=>{
          if(detect)sim.detections++;
          if(!sim.braking&&!sim.moving)sim.postStop++;
          return {fresh:sim.stops.length===5&&sim.postStop>=2};
        },detect).catch(()=>null);
        if(!frame)return r.abort();
        const boxes=[];
        return r.fulfill({body:frame.fresh?after:before,contentType:'image/jpeg',headers:{
          'X-Frame':String(++seq),
          'X-Result':JSON.stringify([640,480,detect?22:0,boxes,4,detect?'yolo':'preview'])
        }});
      }
      if(url===origin+'/api/cam/vision'){
        requests.push({...req.postDataJSON(),sim:await p.evaluate(()=>window.sim)});
        return r.fulfill({json:{model:'offline-vl',answer}});
      }
      if(['/agent/forget','/api/cam/announce','/api/cam/stop'].includes(url.slice(origin.length)))
        return r.fulfill({json:{played:true}});
      errors.push(url);return r.abort();
    });
    await p.addInitScript(chassis);
    await p.goto(origin+'/drive');
    const jpeg=async last=>Buffer.from(await p.evaluate(last=>{
      const c=document.createElement('canvas');c.width=640;c.height=480;
      const g=c.getContext('2d');
      for(let y=0;y<480;y+=60)for(let x=0;x<640;x+=80){
        g.fillStyle=(x/80+y/60)%2?'#557777':'#bce070';g.fillRect(x,y,80,60);
      }
      // Only the second image following the final STOP has a red central marker.
      g.fillStyle=last?'#ff0000':'#0000ff';g.fillRect(270,180,100,120);
      return c.toDataURL('image/jpeg').split(',')[1];
    },last),'base64');
    before=await jpeg(false);after=await jpeg(true);
    await p.click('#connect');if(preview)await p.click('#vision');
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    await p.fill('#prompt',phrase);await p.click('#send');
    const modal=p.locator('#confirmMotion');
    await modal.waitFor({timeout:2000});
    assert.match(await modal.innerText(),/半米|0\.5\s*米|50\s*(厘米|cm)|5\s*段/i);
    assert.match(await modal.innerText(),/MAP/);
    if(!preview)assert.match(await modal.innerText(),/图传已关闭/);
    assert.deepEqual(await p.evaluate(()=>sim.starts),[]);
    assert.equal(requests.length,0);
    await p.click('#executeMotion');
    if(interrupt){
      await p.waitForFunction(()=>sim.moving&&sim.starts.length===2,{},{timeout:8000});
      await p.keyboard.press('Escape');
      await p.locator('#chat .mission[data-stage=ended]').waitFor({timeout:9000});
      await p.waitForFunction(()=>sim.stops.length===2);
      await p.waitForTimeout(1400);
      const sim=await p.evaluate(()=>window.sim);
      assert.equal(sim.detections,0);
      assert.equal(sim.starts.length,2);
      assert.equal(sim.stops[0],1080);
      assert(sim.stops[1]<2160);
      assert(!sim.moving&&!sim.braking);
      assert.equal(sim.wire.at(-1),'s');
      assert.equal(requests.length,0);
      console.log('PASS Escape during leg 2 caused STOP, no restart and no MAP');
    }else{
      await p.locator('#chat').getByText(answer,{exact:false}).first().waitFor({timeout:18000});
      assert.equal(requests.length,1);
      const {sim,prompt,jpeg:photo}=requests[0];
      assert.match(prompt,/红色.*袋子/);
      assert(sim.postStop>=2&&!sim.moving&&!sim.braking);
      assert.deepEqual(sim.stops,[1080,2160,3240,4320,5400]);
      assert.equal(sim.starts.length,5);
      sim.starts.forEach((leg,i)=>{
        assert.equal(leg.stops,i);
        assert(!leg.braking&&leg.detections===0,JSON.stringify(leg));
      });
      assert(sim.wire.every(v=>v==='v 10 10'||v==='s'));
      const red=await p.evaluate(async data=>{
        const img=new Image();img.src='data:image/jpeg;base64,'+data;await img.decode();
        const g=document.createElement('canvas').getContext('2d');
        g.drawImage(img,0,0,100,100);return g.getImageData(50,50,1,1).data[0];
      },photo);
      assert(red>240,'Wrong image supplied to MAP');
      console.log('PASS 5×10 cm, no YOLO, 5 STOPs, one new JPEG and MAP answer, preview '+(preview?'on':'deferred'));
    }
    assert.deepEqual(errors,[]);
  }catch(e){
    console.error(await p.evaluate(()=>[document.querySelector('#chat').innerText.slice(-400),sim.starts,sim.stops]),errors);
    throw e;
  }finally{await ctx.close()}
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const runs=await Promise.allSettled([scenario(browser,false),scenario(browser,true),scenario(browser,false,false)]);
    for(const run of runs)if(run.status==='rejected')throw run.reason;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
