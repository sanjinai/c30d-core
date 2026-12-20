// Offline browser exercise of the chat entry, parser, task cards and wheel commands.
// The HTML, intent endpoint, and ESP32 are all supplied by the test.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const origin='http://127.0.0.1:18765';

function fakeChassis(){
  const sim=window.sim={wire:[],events:[],enc:[0,0,0,0]};
  let tick=0,active='',braking=false;
  window.WebSocket=class {
    constructor(url){
      if(!url.endsWith('/ws'))throw Error('Unexpected socket');
      this.readyState=1;this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if(this.readyState!==1)return;
        tick+=80;
        // Accelerated counts. STOP must precede the next leg.
        const yaw=active==='v -10 10';
        const wheel=active?(yaw?'10,-10,10,-10':'10,10,10,10'):'0,0,0,0';
        if(active)sim.enc=sim.enc.map((v,i)=>v+(yaw?(i%2?-148:148):108));
        if(braking){sim.events.push('STOP');braking=false}
        this.onmessage?.({data:'t T '+tick+(active?' RUN':' STOP')+' tgt='+wheel+
          ' spd='+wheel+' pwm='+wheel+' enc='+sim.enc.join(',')});
      },80);
    }
    send(m){
      sim.wire.push(m);
      if(m==='s'){
        if(active){sim.events.push(sim.enc.slice());active='';braking=true}
      }else if(m!==active){
        if(active||braking)throw Error('Missing stationary acknowledgment between legs');
        sim.events.push(m);active=m;
      }
    }
    close(){this.readyState=3}
  };
}

async function scenario(browser,[input,title,events]){
  const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
  const errors=[];
  const p=await ctx.newPage();
  try{
    await ctx.routeWebSocket('**/*',s=>{errors.push('Native socket');return s.close()});
    await ctx.route('**/*',r=>{
      const url=r.request().url();
      if(url===origin+'/drive')return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}
      });
      if(url===origin+'/agent/forget'||url===origin+'/agent/intent')return r.fulfill({json:{}});
      errors.push(url);return r.abort();
    });
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(4800);
    await p.addInitScript(fakeChassis);
    await p.goto(origin+'/drive');
    await p.click('#connect');
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    await p.fill('#prompt',input);
    await p.click('#send');
    const card=p.locator('#chat .mission'),dialog=p.locator('#confirmMotion');
    if(events){
      await card.waitFor({timeout:1500});
      assert.equal(await card.locator('[data-field=title]').innerText(),'小车控制 · '+title);
      await p.locator('#chat .mission[data-stage=done]').waitFor();
      assert.match(await card.innerText(),/已完成[\s\S]*四轮已停稳/);
      assert.deepEqual(await p.evaluate(()=>sim.events),events);
      assert.equal(await p.evaluate(()=>sim.wire.at(-1)),'s');
    }else{
      if(title){
        await dialog.waitFor();
        assert.equal(await p.innerText('#proposed'),title);
        assert.deepEqual(await p.evaluate(()=>sim.wire.filter(m=>m.startsWith('v '))),[]);
        await dialog.locator('.close').click();
      }else{
        await p.locator('#chat .bubble:not(.mine)').last().waitFor({timeout:1500});
      }
      await p.waitForTimeout(350);
      assert.equal(await card.count(),0);
      assert.deepEqual(await p.evaluate(()=>sim.wire.filter(m=>m.startsWith('v '))),[]);
    }
    assert.equal(await dialog.isVisible(),false);
    assert.deepEqual(errors,[]);
    console.log('PASS',input,'→',title||'no movement',title&&!events?'(confirmation, cancelled)':'');
  }catch(e){
    console.error(input,await p.innerText('#chat'),errors);
    throw e;
  }finally{await ctx.close()}
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const forward=cm=>['v 10 10',Array(4).fill(108*cm),'STOP'];
    const pair=['v -10 10',[1480,-1480,1480,-1480],'STOP','v 10 10',[2560,-400,2560,-400],'STOP'];
    const cases=[
      ['往前走一厘米','前进 1 厘米',forward(1)],
      ['向前走1厘米','前进 1 厘米',forward(1)],
      ['往前走十厘米','前进 10 厘米',forward(10)],
      ['左转九十度，再前进十厘米','左转 90° → 前进 10 厘米',pair],
      ['不要往前走一厘米'],['前进五十一厘米'],['前进一点','前进 3 厘米']
    ];
    const results=await Promise.allSettled(cases.map(c=>scenario(browser,c)));
    for(const r of results)if(r.status==='rejected')throw r.reason;
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
