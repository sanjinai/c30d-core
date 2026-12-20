// Offline workbench test. No model credentials, camera, or real sockets.
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const origin='http://127.0.0.1:18765';

function mockChassis(){
  window.wire=[];
  window.WebSocket=class{
    constructor(url){
      if(!url.endsWith('/ws'))throw Error('Unexpected socket');
      this.readyState=1;this.bufferedAmount=0;
      let tick=0;
      setTimeout(()=>this.onopen?.(),0);
      this.timer=setInterval(()=>{
        tick+=100;
        this.onmessage?.({data:'t T '+tick+' STOP tgt=0,0,0,0 spd=0,0,0,0 pwm=0,0,0,0 enc=0,0,0,0'});
      },100);
    }
    send(m){window.wire.push(m)}
    close(){clearInterval(this.timer);this.readyState=3}
  };
}

(async()=>{
  const browser=await chromium.launch({channel:'chrome',headless:true,args:[
    '--disable-background-networking','--disable-component-update','--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND','--proxy-server=http://offline.invalid:1','--proxy-bypass-list=<-loopback>'
  ]});
  try{
    const ctx=await browser.newContext({offline:true,serviceWorkers:'block',viewport:{width:1440,height:940}});
    const calls=[],errors=[];
    const greeting='请写一句物业欢迎语',answer='欢迎回家，祝您生活愉快。';
    const move='让车子顺着车头方向挪一小点';
    const delayed='让车子缓缓向前挪一点';
    let releaseReply;
    const holdReply=new Promise(resolve=>{releaseReply=resolve});
    const replies=new Map([
      [greeting,{answer}],
      [move,{answer:'我建议前进 3 厘米。',motion:'前进3厘米'}],
      [delayed,{answer:'迟到的提案',motion:'前进3厘米'}],
      ['现在不用往前挪动车子',{answer:'不执行任何动作',motion:'前进3厘米'}],
      [move+'吧',{answer:'建议后退',motion:'后退3厘米'}],
      ['举一个行驶指令的例子',{answer:'前进5厘米'}]
    ]);
    await ctx.routeWebSocket('**/*',s=>{errors.push('Unexpected native socket');return s.close()});
    await ctx.route('**/*',r=>{
      const req=r.request(),url=req.url();
      if(url===origin+'/drive')return r.fulfill({
        path:require('node:path').join(__dirname,'../drive.html'),contentType:'text/html',
        headers:{'Permissions-Policy':'camera=(), microphone=()','Content-Security-Policy':"connect-src 'self'"}
      });
      if(url===origin+'/agent/intent'||url===origin+'/agent/forget')return r.fulfill({json:{}});
      if(url===origin+'/agent/chat'){
        const body=req.postDataJSON();
        calls.push(body);
        if(req.method()!=='POST'||req.headers()['x-cam']!=='1')errors.push('Bad chat request');
        if(!replies.has(body.text))errors.push('Unexpected chat turn');
        const reply=()=>r.fulfill({json:{model:'deepseek-chat',...replies.get(body.text)}});
        return body.text===delayed?holdReply.then(reply):reply();
      }
      errors.push('Unexpected request '+url);return r.abort();
    });
    const p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));
    p.setDefaultTimeout(3000);
    await p.addInitScript(mockChassis);
    await p.goto(origin+'/drive');
    await p.click('#connect');
    await p.waitForFunction(()=>document.querySelector('#msg').textContent.includes('已就绪'));
    const ask=async text=>{await p.fill('#prompt',text);await p.click('#send')};
    const noMotion=async()=>{
      assert.deepEqual(await p.evaluate(()=>wire.filter(m=>m!=='s')),[]);
      assert.equal(await p.locator('#chat .mission').count(),0);
    };
    const dialog=p.locator('#confirmMotion');
    await ask(greeting);
    await p.locator('#chat').getByText(answer,{exact:false}).waitFor();
    assert.deepEqual(calls,[{text:greeting,history:[]}]);
    await noMotion();
    console.log('PASS ordinary chat, text only');
    await ask(move);
    await dialog.waitFor();
    assert.deepEqual(calls[1],{text:move,history:[
      {role:'user',content:greeting},{role:'assistant',content:answer}
    ]});
    assert.equal(await p.innerText('#proposed'),'前进 3 厘米');
    await noMotion();
    await dialog.locator('.close').click();
    await dialog.waitFor({state:'hidden'});
    await p.waitForTimeout(350);
    await noMotion();
    console.log('PASS motion proposal requires explicit confirmation, cancelling sends no velocity');
    await p.click('#newTask');
    await ask('举一个行驶指令的例子');
    await p.locator('#chat').getByText('前进5厘米',{exact:false}).waitFor();
    assert.deepEqual(calls[2],{text:'举一个行驶指令的例子',history:[]});
    assert.equal(await dialog.isVisible(),false);
    await noMotion();
    await ask('停车');
    await p.locator('#chat').getByText(/已请求停车/).waitFor();
    assert.equal(calls.length,3);
    assert.equal(await p.evaluate(()=>wire.at(-1)),'s');
    await noMotion();
    console.log('PASS new chat resets history, plain-text answer cannot drive, stop remains local');
    await ask(move+'吧');
    await p.locator('#chat').getByText(/方向.*(?:未执行|没有执行|不执行|未下发)/).waitFor();
    assert.equal(await dialog.isVisible(),false);
    await ask('现在不用往前挪动车子');
    await p.locator('#chat .bubble:not(.mine)').last().filter({hasText:/未执行|不执行|没有执行|未下发/}).waitFor();
    assert.equal(await dialog.isVisible(),false);
    const inFlight=p.waitForRequest(origin+'/agent/chat');
    await ask(delayed);
    await inFlight;
    await ask('停车');
    const delivered=p.waitForResponse(origin+'/agent/chat');
    releaseReply();
    await delivered;
    await p.waitForTimeout(250);
    assert.equal(await dialog.isVisible(),false);
    assert.equal(await p.locator('#chat').getByText('迟到的提案').count(),0);
    assert.equal(calls.length,6);
    await noMotion();
    assert.deepEqual(errors,[]);
    console.log('PASS wrong direction, negative request and late proposal after stop cannot open confirmation');
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
