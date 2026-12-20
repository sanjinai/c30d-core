const liveImage=document.createElement('canvas');
liveImage.width=640;liveImage.height=480;
const liveCtx=liveImage.getContext('2d');
let voiceOn=false,voiceEpoch=0,lastVideo=0,voiceTimer;
function voiceScreen(img){
 if(!local){lastVideo=performance.now();if(voiceOn)liveCtx.drawImage(img,0,0,640,480)}
}
function voiceStatus(msg,on,phase='idle'){
 $('talkStart').dataset.phase=phase;
 $('voiceState').textContent=msg;
 $('voiceBtn').textContent=on?'结束对话':'开始对话';
 $('voiceBtn').classList.toggle('active',on);
 $('listening').hidden=!on;
 $('micLight').classList.toggle('running',phase==='listening');
}
async function liveRequest(action,body){
 const r=await fetch('/api/live/'+action,{method:'POST',body,headers:{'X-CAM':'1','X-Scene':'daily'},signal:AbortSignal.timeout(5500)});
 if(!r.ok)throw Error('实时通道暂不可用，请检查松果 CAM 连接');
 const info=await r.json();if(info.error)throw Error(info.error);return info
}
function voiceOff(why='未开启'){
 const active=voiceOn;voiceOn=false;voiceEpoch++;clearTimeout(voiceTimer);
 liveCtx.clearRect(0,0,640,480);
 voiceStatus(why,false);
 $('micLevel').value=0;
 if(active)fetch('/api/live/stop',{method:'POST',headers:{'X-CAM':'1'},keepalive:true}).catch(()=>{});
}
function showTurn(info){
 const listening=info.phase==='listening'&&info.mic;
 const msg=listening?'正在听 · 请说话':info.speaking?'正在播报 · 请听完再说':info.state;
 voiceStatus(msg,true,info.phase);
 const text=Array.from(info.caption||'').slice(0,20);
 if($('caption').textContent!==text.join(''))$('caption').textContent=text.join('');
 $('replyLength').textContent=text.length+' / 20 字';
 $('micLevel').value=listening?Math.min(100,Math.sqrt(info.level||0)*340):0;
 $('micLevel').hidden=!listening;
 $('micFlag').textContent=listening?'正在听':info.ready?'已暂停聆听':info.state;
 $('micFlag').classList.toggle('paused',!listening);
 $('liveCount').textContent=String(info.units||0);
 $('voiceNote').textContent=info.note||'';
}
async function voiceBeat(id,first){
 if(id!==voiceEpoch||!voiceOn)return;
 if(local||!playing||document.hidden||performance.now()-lastVideo>1600){voiceOff('画面暂停 · 已关闭');return}
 try{
 const blob=await new Promise(resolve=>liveImage.toBlob(resolve,'image/jpeg',.77));
 if(id!==voiceEpoch)return;
 if(!blob)throw Error('无法获取当前画面');
 const info=await liveRequest(first?'start':'beat',blob);
 if(id!==voiceEpoch)return;
 if(!info.active){voiceOff(info.state||'连接已结束');return}
 showTurn(info);
 voiceTimer=setTimeout(()=>voiceBeat(id,false),info.ready?220:450);
 }catch(e){if(id===voiceEpoch)voiceOff(e.message)}
}
$('voiceBtn').onclick=()=>{
 if(voiceOn){voiceOff('对话已结束');return}
 if(local||!playing||document.hidden||!lastVideo||performance.now()-lastVideo>1500){voiceStatus('请先打开松果 CAM 实时画面',false);return}
 voiceOn=true;const id=++voiceEpoch;
 showTurn({phase:'connecting',state:'正在连接 MiniCPM-o…'});
 liveCtx.drawImage(c,0,0,640,480);
 voiceBeat(id,true);
};
// A focused button would otherwise turn a former space-bar shortcut into "end".
$('voiceBtn').addEventListener('keydown',e=>{if(voiceOn&&e.code==='Space')e.preventDefault()});
window.addEventListener('pagehide',()=>voiceOff());
document.addEventListener('visibilitychange',()=>{if(document.hidden)voiceOff()});
