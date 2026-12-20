// Only local HTML, fake WebSocket, synthetic JPEGs and a stub MAP endpoint.
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const origin='http://127.0.0.1:18765';
const phrase='帮我前进5cm看下前面是不是口红';
const answers=['前方有一支红色口红。','前方有一个红色的袋子。'];

function chassis(){
  const sim=window.sim={wire:[],moving:false,drop:false,stopped:false,braking:false,enc:0};
  let tick=0;
  window.WebSocket=class {
    constructor(){
      this.readyState=1; this.bufferedAmount=0;
      setTimeout(()=>this.onopen?.(),0);
      setInterval(()=>{
        if(this.readyState!==1)return;
        tick+=200;
        if(sim.moving){
          sim.enc+=36;
          if(sim.drop)return;
        }else if(sim.braking){
          sim.stopped=true;sim.braking=false;
        }
        const w=sim.moving?'10,10,10,10':'0,0,0,0';
        this.onmessage?.({data:'t T '+tick+(sim.moving?' RUN':' STOP')+' tgt='+w+' spd='+w+
          ' pwm='+w+' enc='+Array(4).fill(sim.enc).join(',')});
      },200);
    }
    send(m){
      sim.wire.push(m);
      if(m==='s'){sim.braking=sim.moving;sim.moving=false}
      if(m.startsWith('v ')){sim.moving=true;sim.stopped=false}
    }
    close(){this.readyState=3}
  };
}
(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block'});
    const errors=[],requests=[];
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(6500);
    let seq=0,postStop=0,before,after;
    await ctx.routeWebSocket('**/*',s=>{errors.push('Unexpected socket');return s.close()});
    await ctx.route('**/*',async r=>{
      const req=r.request(), url=req.url();
      if(url===origin+'/drive')return r.fulfill({path:require('node:path').join(__dirname,'../drive.html'),
        contentType:'text/html',headers:{'Permissions-Policy':'camera=(), microphone=()', 'Content-Security-Policy':"connect-src 'self'"}});
      if(url===origin+'/frame'){
        if(await p.evaluate(()=>sim.stopped).catch(()=>false))postStop++;else postStop=0;
        return r.fulfill({body:postStop>=2?after:before,contentType:'image/jpeg',
          headers:{'X-Frame':String(++seq),'X-Result':'[640,480,0,[],4,"preview"]'}});
      }
      if(url===origin+'/api/cam/vision'){
        requests.push({...req.postDataJSON(),postStop,sim:await p.evaluate(()=>window.sim)});
        return r.fulfill({json:{model:'offline-vl',answer:answers[requests.length-1]}});
      }
      if(['/agent/forget','/api/cam/announce','/api/cam/stop'].includes(url.slice(origin.length)))
        return r.fulfill({json:{played:true}});
      errors.push(url);return r.abort();
    });
    await p.addInitScript(chassis);
    await p.goto(origin+'/drive');
    const jpeg=async colour=>Buffer.from(await p.evaluate(colour=>{
      const c=document.createElement('canvas');c.width=640;c.height=480;
      const g=c.getContext('2d');g.fillStyle=colour;g.fillRect(0,0,640,480);
      return c.toDataURL('image/jpeg').split(',')[1];
    },colour),'base64');
    before=await jpeg('#0000ff');after=await jpeg('#ff0000');
    await p.click('#connect');await p.click('#vision');
    const submit=async(text=phrase,cm=5)=>{
      const before=requests.length;
      await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
      await p.fill('#prompt',text);await p.click('#send');
      const modal=p.locator('#confirmMotion');
      await modal.waitFor({timeout:2000});
      assert.match(await modal.innerText(),new RegExp('前进\\s*'+cm+'\\s*(厘米|cm)','i'));
      assert.match(await modal.innerText(),/MAP/);
      assert.equal(requests.length,before);
    };
    await submit();
    await p.click('#confirmMotion .close');
    assert.deepEqual(await p.evaluate(()=>sim.wire.filter(x=>x.startsWith('v '))),[]);
    assert.equal(requests.length,0);
    console.log('PASS proposal and cancel without motion or upload');

    await p.evaluate(()=>sim.drop=true);
    await submit();await p.click('#executeMotion');
    await p.locator('#chat .mission[data-stage=ended]').waitFor();
    await p.waitForFunction(()=>sim.stopped);
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    await p.waitForTimeout(650);
    assert.equal(requests.length,0);
    console.log('PASS missing RUN aborts without vision');
    for(const [idx,text,cm,topic] of [
      [0,phrase,5,/口红/],
      [1,'帮我向前走3cm，看下有没有红色的袋子',3,/红色.*袋子/]
    ]){
      await p.evaluate(()=>{sim.drop=false;sim.stopped=false;sim.wire=[]});
      await submit(text,cm);await p.click('#executeMotion');
      await p.locator('#chat').getByText(answers[idx],{exact:false}).first().waitFor();
      assert.equal(requests.length,idx+1);
      const {postStop:count,sim,prompt,jpeg:photo}=requests[idx];
      assert.match(prompt,topic);
      assert(sim.stopped&&!sim.moving&&count>=2);
      assert.deepEqual(sim.wire.filter((v,i,a)=>v!==a[i-1]),['v 10 10','s']);
      const red=await p.evaluate(async data=>{
        const img=new Image();img.src='data:image/jpeg;base64,'+data;await img.decode();
        const ctx=document.createElement('canvas').getContext('2d');
        ctx.drawImage(img,0,0,1,1);return ctx.getImageData(0,0,1,1).data[0];
      },photo);
      assert(red>240,'A stale pre-stop or first cached image reached the service');
      assert.deepEqual(errors,[]);
      console.log('PASS',text,'→ STOP → second new JPEG → exactly one MAP answer');
    }
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
