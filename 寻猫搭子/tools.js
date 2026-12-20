const sourceImage=$('still'), holder=$('preview');
let hold=false,questionId=0,speechId=0,activePlay='',audioData=null,localAudio='',imageURL=null;
function switchPage(page,push=true){
 if(!['talk','search','assistant','simulate'].includes(page))page='search';
 const wasSim=document.body.dataset.page==='simulate';
 if(wasSim)simDrive.stop();
 if(voiceOn&&page!=='talk')voiceOff('已结束');
 if(page!=='assistant'){stopSpeech();questionId++;$('ask').disabled=false;$('ask').textContent='理解画面'}
 document.body.dataset.page=page;
 for(const b of $('pages').querySelectorAll('button[data-view]')){
  b.classList.toggle('active',b.dataset.view===page);
  b.setAttribute('aria-pressed',String(b.dataset.view===page))
 }
 const resetLocal=page!=='search'&&local;
 if(resetLocal){local=false;$('source').textContent='用 Mac 相机预览';$('threshold').disabled=false;$('engine').textContent='当前帧'}
 if(wasSim!==(page==='simulate')||resetLocal)resume();
 if(page==='search')prepareExample();
 if(page==='search'&&token){recent=[];lastMatch=null;report(playing?'pending':'offline')}
 if(push)history.pushState(null,'',page==='search'?'/':'/'+page);
 if(wasSim&&page!=='simulate')checkLink();
}
for(const btn of document.querySelectorAll('[data-view]'))btn.onclick=()=>switchPage(btn.dataset.view);
window.onpopstate=()=>switchPage(location.pathname.slice(1),false);
function setImage(url,name){
 if(imageURL)URL.revokeObjectURL(imageURL);
 imageURL=null;hold=!!url;holder.classList.toggle('hasPhoto',hold);
 if(hold)sourceImage.src=url;else sourceImage.removeAttribute('src');
 $('photoFrom').textContent=name;$('backLive').hidden=!hold;
 questionId++;$('ask').disabled=false;$('ask').textContent='理解画面';
 $('resultText').textContent='';$('readReply').hidden=true;$('resultMeta').textContent='等待提问';
}
$('backLive').onclick=()=>setImage('','松果 CAM');
function selectImage(file,name){
 if(file.size>25000000){$('resultText').textContent='请选一张小于 25 MB 的图片';return}
 const src=URL.createObjectURL(file);setImage(src,name);imageURL=src;
}
$('imageFile').onchange=e=>{const f=e.target.files[0];if(f)selectImage(f,'本地图片');e.target.value=''};
$('useRef').onclick=async()=>{
 if($('ref').hidden||!refURL){$('resultText').textContent='请先在实时搜寻中上传一张猫咪参考照。';return}
 try{selectImage(await (await fetch(refURL)).blob(),'猫咪参考照')}catch{$('resultText').textContent='请重新选择照片。'}
};
$('freeze').onclick=()=>{
 if(!playing||!$('notice').hidden){$('resultText').textContent='请先启动实时预览。';return}
 setImage(c.toDataURL('image/jpeg',.94),'定格 '+now())
};
async function cameraAPI(op,params){
 const r=await fetch('/api/cam/'+op,{method:'POST',headers:{'X-CAM':'1','Content-Type':'application/json'},body:JSON.stringify(params),signal:AbortSignal.timeout(144000)});
 const info=await r.json().catch(()=>({error:'请更新或重启工作台。'}));
 if(info.error||!r.ok)throw Error(info.error||'松果 CAM 未连接');return info
}
const presets={
 scene:'这张图里有什么？请用两句话说明主要物体和位置。',
 cat:'画面中有猫吗？如果有，告诉我位置、毛色和显眼特征。看不清就说明，不要猜身份。',
 read:'请读出画面中看得清的文字，看不清的部分用问号标注。'
};
for(const b of document.querySelectorAll('[data-preset]'))b.onclick=()=>{$('question').value=presets[b.dataset.preset]};
$('ask').onclick=async()=>{
 const prompt=$('question').value.trim();
 if(!prompt){$('question').focus();return}
 if(!hold){
  if(!playing||!$('notice').hidden){$('resultText').textContent='请先启动松果 CAM 预览，或选择一张本地图片。';return}
  $('freeze').click();
 }
 const id=++questionId;
 $('ask').disabled=true;$('ask').textContent='正在看图…';$('readReply').hidden=true;
 $('resultMeta').textContent='MiniCPM-V 正在理解';$('resultText').textContent='';
 try{
 await sourceImage.decode();if(id!==questionId)return;
 const photo=document.createElement('canvas'),s=Math.min(1,1400/Math.max(sourceImage.naturalWidth,sourceImage.naturalHeight));
 photo.width=Math.round(sourceImage.naturalWidth*s);photo.height=Math.round(sourceImage.naturalHeight*s);
 photo.getContext('2d').drawImage(sourceImage,0,0,photo.width,photo.height);
 const res=await cameraAPI('vision',{prompt:prompt+' 请用中文简明回答，尽量不超过100字。',jpeg:photo.toDataURL('image/jpeg',.9).split(',')[1]});
 if(id!==questionId)return;
 $('resultText').textContent=res.answer;$('resultMeta').textContent=res.model+' · '+now();$('readReply').hidden=false;
 if($('autoSpeak').checked&&!document.hidden)$('readReply').click();
 }catch(e){if(id===questionId){$('resultMeta').textContent='未完成';$('resultText').textContent=e.message}}
 finally{if(id===questionId){$('ask').disabled=false;$('ask').textContent='再次提问'}}
};
function speechBusy(on){
 $('cancelSpeech').hidden=!on;
 for(const name of ['speak','renderAudio','againAudio','readReply'])$(name).disabled=on;
}
function stopSpeech(){
 speechId++;$('player').pause();
 if(activePlay){
  fetch('/api/cam/stop',{method:'POST',headers:{'X-CAM':'1','Content-Type':'application/json'},body:JSON.stringify({id:activePlay}),keepalive:true}).catch(()=>{});
  activePlay='';
 }
 if(!$('cancelSpeech').hidden)$('ttsState').textContent='已停止';
 speechBusy(false);
}
async function synthesize(play,replay=false){
 const text=$('scriptText').value.trim();
 if(!text&&!replay){$('scriptText').focus();return}
 if(replay&&!audioData)return;
 const id=++speechId;speechBusy(true);$('player').pause();
 try{
 if(!replay){
  $('ttsState').textContent='VoxCPM 正在合成…';
  const audio=await cameraAPI('speech',{text});
  if(id!==speechId)return;
  audioData=audio;
  if(localAudio)URL.revokeObjectURL(localAudio);
  const bytes=Uint8Array.from(atob(audio.wav),c=>c.charCodeAt(0));
  localAudio=URL.createObjectURL(new Blob([bytes],{type:'audio/wav'}));
  $('player').src=$('download').href=localAudio;$('generated').hidden=false;
  $('ttsState').textContent=audio.model+' · 已合成 '+audio.seconds+' 秒';
 }
 if(play&&!document.hidden){
  activePlay=crypto.randomUUID();$('ttsState').textContent='松果 CAM 正在播报…';
  const result=await cameraAPI('play',{wav:audioData.wav,id:activePlay});
  if(id===speechId)$('ttsState').textContent=result.played?'松果 CAM 播报完成':'已停止';
 }
 }catch(e){if(id===speechId)$('ttsState').textContent=e.message}
 finally{if(id===speechId){activePlay='';speechBusy(false)}}
}
$('readReply').onclick=()=>{$('scriptText').value=$('resultText').textContent.slice(0,180);synthesize(true)};
$('speak').onclick=()=>synthesize(true);$('renderAudio').onclick=()=>synthesize(false);
$('againAudio').onclick=()=>synthesize(true,true);$('cancelSpeech').onclick=stopSpeech;
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopSpeech()});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('cancelSpeech').hidden)stopSpeech()});
window.addEventListener('pagehide',stopSpeech);
switchPage(location.pathname.slice(1),false);
if(document.body.dataset.page!=='simulate')resume();
