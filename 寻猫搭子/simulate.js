// Local kinematics only. No camera, transport, or motor API.
const simDrive=(()=>{
 const by=id=>document.getElementById(id);
 const pad=by('simPad'),speed=by('simSpeed'),status=by('simState');
 const labels={up:'前进',down:'后退',left:'左转',right:'右转'};
 const keys={ArrowUp:'up',ArrowDown:'down',ArrowLeft:'left',ArrowRight:'right',
             KeyW:'up',KeyS:'down',KeyA:'left',KeyD:'right'};
 const active=()=>document.body.dataset.page==='simulate'&&!document.hidden;
 let w,h,x,y,angle,distance,track,command,owner,prior,raf;
 function point(){return x.toFixed(2)+' '+y.toFixed(2)}
 function render(){
  by('simCar').setAttribute('transform','translate('+point()+') rotate('+angle+')');
  by('simDist').textContent=distance.toFixed(2)+' m';
  by('simAngle').textContent=['→','↘','↓','↙','←','↖','↑','↗'][Math.round(angle/45)%8]+' '+Math.round(angle)%360+'°';
  by('simVelocity').textContent=(command==='up'||command==='down'?+speed.value:0).toFixed(1)+' m/s';
 }
 function stop(limit=false){
  cancelAnimationFrame(raf);
  command=owner=null;
  pad.querySelector('.held')?.classList.remove('held');
  status.textContent=limit===true?'已到边界':'已停车';
  status.classList.toggle('limit',limit===true);
  render();
 }
 function reset(){
  [w,h]=by('simArea').value.split(',').map(m=>Number(m)*100);
  x=70;y=h/2;angle=distance=0;
  by('simSvg').setAttribute('viewBox',[-10,-10,w+20,h+20].join(' '));
  by('simField').setAttribute('width',w);
  by('simField').setAttribute('height',h);
  by('simOrigin').setAttribute('cx',x);by('simOrigin').setAttribute('cy',y);
  track=['M'+point()];by('simTrail').setAttribute('d',track[0]);stop();
 }
 function advance(t){
  const dt=Math.max(0,Math.min(.08,(t-prior)/1000));prior=t;
  if(command==='left'||command==='right'){
   angle=(angle+(command==='left'?-90:90)*dt+360)%360;
  }else{
   const a=angle*Math.PI/180,sign=command==='up'?1:-1;
   const dx=sign*Math.cos(a),dy=sign*Math.sin(a);
   // Leave room for the footprint even when turning on the spot.
   const clearance=(p,d,n)=>Math.abs(d)<1e-8?Infinity:((d>0?n-32:32)-p)/d;
   const wanted=Number(speed.value)*100*dt;
   const step=Math.max(0,Math.min(wanted,clearance(x,dx,w),clearance(y,dy,h)));
   x+=dx*step;y+=dy*step;distance+=step/100;
   track[track.length-1]='L'+point();
   by('simTrail').setAttribute('d',track.join(' '));
   if(step<wanted){stop(true);return}
  }
  render();
 }
 function tick(t){
  if(!command||!active()){stop();return}
  advance(t);if(command)raf=requestAnimationFrame(tick);
 }
 function start(move,id){
  if(!active()||command)return;
  command=move;owner=id;prior=performance.now();
  if(move==='up'||move==='down')track.push('L'+point());
  pad.querySelector('[data-move="'+move+'"]').classList.add('held');
  status.classList.remove('limit');status.textContent=labels[move];
  render();raf=requestAnimationFrame(tick);
 }
 function release(id){
  if(owner!==id)return;
  advance(performance.now());if(command)stop();
 }
 for(const b of pad.querySelectorAll('[data-move]')){
  b.onpointerdown=e=>{
   if(e.button!==0||command)return;
   e.preventDefault();b.setPointerCapture(e.pointerId);start(b.dataset.move,e.pointerId);
  };
  b.onpointerup=e=>release(e.pointerId);
  b.onpointercancel=b.onlostpointercapture=e=>{if(owner===e.pointerId)stop()};
  b.oncontextmenu=e=>e.preventDefault();
  // Enter and accessibility-generated clicks produce one short step.
  b.onclick=e=>{
   if(e.detail||command||!active())return;
   start(b.dataset.move,'step');prior-=80;release('step');
  };
 }
 window.addEventListener('keydown',e=>{
  if(!active()||e.metaKey||e.altKey||e.ctrlKey)return;
  if(e.code==='Space'||e.code==='Escape'){e.preventDefault();stop();return}
  if(!keys[e.code]||e.target.matches('textarea,[contenteditable]'))return;
  if(e.code.startsWith('Arrow')&&e.target.matches('input,select'))return;
  e.preventDefault();if(!e.repeat)start(keys[e.code],e.code);
 });
 window.addEventListener('keyup',e=>release(e.code));
 window.addEventListener('blur',()=>stop());
 window.addEventListener('pagehide',()=>stop());
 document.addEventListener('visibilitychange',()=>stop());
 by('simStop').onpointerdown=by('simStop').onclick=()=>stop();
 by('simReset').onclick=by('simArea').onchange=reset;
 speed.onpointerup=()=>speed.blur();
 speed.oninput=()=>{by('simRate').textContent=Number(speed.value).toFixed(1)+' m/s'};
 speed.oninput();reset();
 return {stop};
})();
