const catAPI='http://127.0.0.1:18770/';
async function service(path,data=null,boxes=[]){
 const headers={'X-Search':'1'};
 if(boxes.length)headers['X-Boxes']=JSON.stringify(boxes);
 const r=await fetch(catAPI+path,{method:'POST',body:data,headers,signal:AbortSignal.timeout(12000)});
 const val=await r.json();if(!r.ok||val.error)throw Error(val.error||'暂时无法比对');return val;
}
const states={
 waiting:['等你上传小猫照片','选一张正面单猫照，上传后自动寻找。'],
 init:['正在读取参考照','正在提取猫脸特征…'],
 pending:['正在比对','MeowID 正在检查最新一帧。'],
 none:['没检测到猫','请让猫脸靠近镜头，减少反光和遮挡。'],
 uncertain:['证据不足','换个角度看看正脸，暂时不能确认。'],
 possible:['疑似匹配','请核对耳朵、眼周花纹及身体特征。'],
 different:['特征差异较大','当前画面与参考照不太像，建议再拍一张。'],
 offline:['等待实时画面','已保留参考照，恢复画面后自动寻找。'],
 error:['暂时无法比对','请检查本机 MeowID 服务。']
};
let token='',lastCheck=0,checking=false,matchVersion=0,latestSeen=0;
let recent=[],lastMatch=null,uploading=false;
const sample=document.createElement('canvas');
const asBlob=canvas=>new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.94));
function report(state,detail,score){
 $('match').dataset.state=state;
 $('answer').textContent=states[state][0];
 $('why').textContent=detail||states[state][1];
 $('sim').textContent=score==null?'':score.toFixed(3);
 $('simlabel').hidden=score==null;
}
function resetCat(){
 ++matchVersion;recent=[];lastMatch=null;lastCheck=0;uploading=false;
 if(token)service('forget/'+token).catch(()=>{});
 token='';if(refURL)URL.revokeObjectURL(refURL);refURL=null;
 $('ref').hidden=true;$('ref').removeAttribute('src');$('file').value='';$('origin').textContent='本机比对 · 照片不上传云端';
 $('review').hidden=true;$('refstate').textContent='';report('waiting');
}
function setMode(k){
 mode=k;previous=lastEvent=0;for(let v of ['cat','person'])$(v).classList.toggle('active',v===k);
 $('kind').textContent=k==='person'?'画面中的人':'画面中的猫';
 $('match').hidden=$('reference').hidden=k!=='cat';lastMatch=null;recent=[];
 if(k==='cat'&&token)report('pending');
}
async function enroll(file,fromClip=false){
 resetCat();setMode('cat');const id=matchVersion;uploading=true;
 $('ref').src=refURL=URL.createObjectURL(file);$('ref').hidden=false;
 $('origin').textContent=fromClip?'取自你录屏右侧的参考照 · 可更换':'你的参考照 · 仅本机使用';
 report('init');
 try{
 const im=await createImageBitmap(file);
 const s=document.createElement('canvas'),scale=Math.min(1,1280/Math.max(im.width,im.height));
 s.width=Math.round(im.width*scale);s.height=Math.round(im.height*scale);
 s.getContext('2d').drawImage(im,0,0,s.width,s.height);im.close();
 const value=await service('ref',await asBlob(s));
 if(id!==matchVersion){service('forget/'+value.key).catch(()=>{});return}
 token=value.key;$('refstate').textContent='猫脸已录入';
 report(playing&&$('notice').hidden?'pending':'offline');
 }catch(e){if(id===matchVersion){$('refstate').textContent='未录入';report('error',e.message)}}
 finally{if(id===matchVersion)uploading=false}
}
function findCat(img,w,h,boxes){
 latestSeen=performance.now();
 if(mode!=='cat'||!token||checking||latestSeen-lastCheck<550)return;
 const id=matchVersion,key=token,run=seq;
 checking=true;lastCheck=latestSeen;$('busy').textContent='正在比对';
 sample.width=w;sample.height=h;sample.getContext('2d').drawImage(img,0,0,w,h);
 asBlob(sample).then(blob=>service('check/'+key,blob,boxes.filter(b=>b[0]==='cat'))).then(r=>{
 if(id!==matchVersion||run!==seq||mode!=='cat'||!playing||!$('notice').hidden)return;
 if(performance.now()-lastCheck>2400){report('pending');lastMatch=null;return}
 lastMatch={...r,at:performance.now()};
 let state=r.state,why='';
 recent.push(state);recent=recent.slice(-3);
 if(state==='possible'&&recent.filter(s=>s==='possible').length<2){state='uncertain';why='这一帧比较像，正在等下一帧复核。'}
 else if(r.route==='body')why='只看到身体，无法确认。请对准猫脸。';
 else if(state==='uncertain'&&r.score>=.45)why='有相似特征，请靠近拍清猫脸再确认。';
 if(r.count>1)why='多只猫中最相似的一只。'+(why||states[state][1]);
 report(state,why,r.score);
 $('simlabel').textContent=r.route==='body'?'身体相似度':'猫脸相似度';
 }).catch(e=>{if(id===matchVersion&&run===seq)report('error',e.message)})
 .finally(()=>{checking=false;$('busy').textContent='自动比对'});
}
function catBox(w,h,boxes){
 if(!token||mode!=='cat'||!lastMatch?.rect||performance.now()-lastMatch.at>1100)return;
 const [x,y,r,b]=lastMatch.rect;
 if(!boxes.some(o=>o[0]==='cat'&&o[1]*100>=$('threshold').value)){
 $('count').textContent=lastMatch.count;$('score').textContent=lastMatch.route==='face'?'MeowID 检出猫脸':'发现猫咪轮廓';
 }
 ctx.strokeStyle=ctx.fillStyle=$('match').dataset.state==='possible'?'#b9f590':'#ffd787';
 ctx.lineWidth=2;ctx.strokeRect(x,y,r-x,b-y);
 const left=Math.max(0,Math.min(x,w-106)),top=Math.max(0,y-22);
 ctx.fillRect(left,top,106,22);ctx.fillStyle='#141916';ctx.font='bold 13px sans-serif';
 ctx.fillText((lastMatch.route==='face'?'猫脸 ':'身体 ')+lastMatch.score.toFixed(3),left+6,top+16);
}
$('file').onchange=e=>{const f=e.target.files[0];if(f)enroll(f)};
$('clear').onclick=resetCat;
for(const k of ['cat','person'])$(k).onclick=()=>setMode(k);
setMode('cat');report('waiting');
async function loadExample(){
 const id=matchVersion;
 try{
 const obj=await service('example');
 if(obj.photo&&id===matchVersion&&!token&&mode==='cat'){
 const bytes=Uint8Array.from(atob(obj.photo),c=>c.charCodeAt(0));
 await enroll(new Blob([bytes],{type:'image/png'}),true);
 if(id+1!==matchVersion)return;
 $('review').textContent='录屏复核 · '+obj.scores.length+' 帧检出猫脸，余弦相似度 '+Math.min(...obj.scores).toFixed(3)+'–'+Math.max(...obj.scores).toFixed(3)+'。有相似特征，仍需确认。';
 $('review').hidden=false;
 }
 }catch{if(!token&&!uploading)report('error','本地模型尚未就绪，请重新启动工作台。')}
}
loadExample();
