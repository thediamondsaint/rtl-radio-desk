/* Aircraft radar view: canvas plot + table. Host supplies IPC and demo ticks. */
function installRadar({api,action,isFrozen,status}) {
  const $=id=>document.getElementById(id);
  const model=globalThis.radioRadarModel;
  const canvas=$('radar-canvas'), rows=$('aircraft-rows'), hint=$('radar-status');
  let center=null, radius=60, plan=[], timer=null, running=false, start=0;
  const ctx=canvas.getContext('2d');

  function resize() {
    const dpr=Math.min(devicePixelRatio,2), w=canvas.clientWidth, h=canvas.clientHeight;
    if(!w||!h) return;
    canvas.width=Math.round(w*dpr); canvas.height=Math.round(h*dpr);
    ctx.setTransform(dpr,0,0,dpr,0,0); draw();
  }
  new ResizeObserver(resize).observe(canvas);

  function draw() {
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if(!w||!h) return;
    ctx.clearRect(0,0,w,h);
    const cx=w/2, cy=h/2, scale=Math.min(w,h)/2-26;
    ctx.strokeStyle='rgba(255,255,255,.10)'; ctx.fillStyle='#8b929c';
    ctx.font='11px ui-monospace,monospace'; ctx.lineWidth=1;
    for(const portion of [.25,.5,.75,1]) {
      const r=scale*portion;
      ctx.beginPath(); ctx.arc(cx,cy,r,0,Math.PI*2); ctx.stroke();
      // The outer ring carries no label: the range is already in the toolbar.
      if(portion<1) ctx.fillText(`${(radius*portion).toFixed(0)} mi`,cx+6,cy-r+12);
    }
    ctx.beginPath(); ctx.moveTo(cx-scale,cy); ctx.lineTo(cx+scale,cy); ctx.moveTo(cx,cy-scale); ctx.lineTo(cx,cy+scale); ctx.stroke();
    ctx.fillStyle='#7cb6ff'; ctx.font='600 12px system-ui'; ctx.fillText('N',cx-4,cy-scale-4);
    ctx.beginPath(); ctx.arc(cx,cy,3.5,0,Math.PI*2); ctx.fill();
    const [lat0,lon0]=center??[0,0];
    const project=([lat,lon])=>[cx+((lon-lon0)*69.05*Math.cos(lat0*Math.PI/180))*scale/radius, cy-(lat-lat0)*69.05*scale/radius];
    for(const plane of plan) {
      if(!plane.position||plane.miles===null||plane.miles>radius) continue;
      const [px,py]=project(plane.position);
      const trail=(plane.trail??[]).map(project);
      if(trail.length>1) {
        ctx.strokeStyle='rgba(124,182,255,.42)'; ctx.lineWidth=1.4; ctx.beginPath();
        trail.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y)); ctx.stroke();
      }
      if(Number.isFinite(plane.heading_deg)) {
        const bearing=plane.heading_deg*Math.PI/180;
        ctx.strokeStyle='#6ee7c7'; ctx.lineWidth=1.6; ctx.beginPath(); ctx.moveTo(px,py);
        ctx.lineTo(px+15*Math.sin(bearing),py-15*Math.cos(bearing)); ctx.stroke();
      }
      ctx.beginPath(); ctx.arc(px,py,4,0,Math.PI*2);
      ctx.strokeStyle=plane.position_quality==='Paired'?'#6ee7c7':'#8b929c';
      ctx.fillStyle=plane.position_quality==='Paired'?'#6ee7c7':'transparent';
      ctx.fill(); ctx.stroke();
      ctx.fillStyle='#f4f6f8'; ctx.font='600 11px system-ui';
      ctx.fillText(plane.call||plane.address,px+8,py+3);
    }
  }

  function render() {
    const content=document.createDocumentFragment();
    for(const plane of plan) {
      const tr=document.createElement('tr');
      const name=document.createElement('td');
      const button=document.createElement('button');
      button.type='button'; button.className='frequency'; button.textContent=plane.call||plane.address;
      button.title=plane.call?`Scene ${plane.address}`:plane.address;
      button.addEventListener('click',()=>hint.textContent=`${plane.call||plane.address}: ${plane.altitude_ft?plane.altitude_ft.toLocaleString():'—'} ft, ${plane.speed_kt?`${plane.speed_kt} kt`:'—'}, ${plane.messages} messages from ${plane.address}.`);
      name.append(button); tr.append(name);
      const cells=[plane.altitude_ft===null?'—':`${plane.altitude_ft.toLocaleString()} ft`,
        plane.speed_kt===null?'—':`${plane.speed_kt} kt`,
        plane.miles===null?'—':plane.miles.toFixed(1),
        plane.position_quality??'—', String(plane.messages), `${plane.seconds_since_seen}s`];
      cells.forEach((text,index)=>{const td=document.createElement('td');td.textContent=text;if([0,1,4,5].includes(index))td.className='num';tr.append(td);});
      content.append(tr);
    }
    if(!plan.length) {
      const tr=document.createElement('tr'); tr.className='empty';
      const td=document.createElement('td'); td.colSpan=7;
      td.textContent=running?'Listening for 1090 MHz frames…':'No aircraft yet — start the radar with the antenna connected.';
      tr.append(td); content.append(tr);
    }
    rows.replaceChildren(content);
    const withPosition=plan.filter(plane=>plane.position).length;
    if(running) $('metrics').textContent=`${plan.length} aircraft · ${withPosition} position fixes`;
    else if($('status').dataset.phase!=='running') $('metrics').textContent='Not streaming';
    hint.textContent=running?`${plan.length} aircraft heard · ${withPosition} with a position fix`:
      'Receives 1090 MHz aircraft broadcasts and plots position fixes around your ZIP center.';
    draw();
    return plan.length;
  }

  function apply(event) {
    if(!event) return;
    if(event.type==='center') {center=[event.latitude,event.longitude];radius=event.radius_miles??radius;draw();}
    if(event.type==='aircraft') {plan=Array.isArray(event.planes)?event.planes:[];render();}
  }

  function demoStart(settings) {
    start=performance.now(); radius=settings.radius_miles;
    if(!center) center=[30.2,-85.7];
    const tick=()=>{if(!isFrozen()) apply({type:'aircraft',planes:model.demoSnapshot((performance.now()-start)/1000,center,radius)});
      timer=setTimeout(tick,Math.round(1000/settings.fps));};
    tick();
  }

  $('radar-run').addEventListener('click',()=>void action(async()=>{
    const settings=model.validate({source:$('radar-source').value,
      gain:$('radar-gain').value==='auto'?null:Number($('radar-gain').value),
      radius_miles:$('radar-range').valueAsNumber,fps:2});
    stop();
    if(settings.source==='demo') {running=true;$('radar-run').disabled=true;status('Demo radar · running','running');demoStart(settings);apply({type:'center',latitude:center[0],longitude:center[1],radius_miles:radius});}
    else await api.radar(settings);
  }));
  const stop=()=>{clearTimeout(timer);timer=null;running=false;$('radar-run').disabled=false;};
  $('radar-stop').addEventListener('click',()=>void action(async()=>{stop();await api.stop();}));
  return {apply,stop,resize,get running(){return running;},set running(value){running=value;}};
}
