/* Sensor view: newest reading per sensor, with a value breakdown and a demo source. */
function installSensors({api,action,status}) {
  const $=id=>document.getElementById(id);
  const model=globalThis.radioSensorModel;
  const rows=$('sensor-rows'), hint=$('sensor-status');
  let latest=new Map(), timer=null, running=false, start=0;

  function render() {
    const content=document.createDocumentFragment();
    const entries=[...latest.values()].sort((a,b)=>(b.sort_key??0)-(a.sort_key??0));
    for(const entry of entries) {
      const tr=document.createElement('tr');
      const name=document.createElement('td'); name.textContent=`${entry.model}${entry.channel?` · ch ${entry.channel}`:''} · id ${entry.id}`;
      const time=document.createElement('td'); time.className='num'; time.textContent=entry.time;
      const readings=document.createElement('td'); readings.textContent=entry.summary||'—';
      tr.append(name,time,readings); content.append(tr);
    }
    if(!entries.length) {
      const tr=document.createElement('tr'); tr.className='empty';
      const td=document.createElement('td'); td.colSpan=3;
      td.textContent=running?'Listening for telemetry on this frequency…':'No readings yet — start the decoder with a dongle connected.';
      tr.append(td); content.append(tr);
    }
    rows.replaceChildren(content);
    if(running) $('metrics').textContent=`${entries.length} sensor${entries.length===1?'':'s'} tracked`;
    hint.textContent=running?`${entries.length} sensor${entries.length===1?'':'s'} heard on ${(Number($('sensor-frequency').value)*1e6/1e6).toFixed(2)} MHz`:
      'Decodes 433/868 MHz weather, door, and utility telemetry with rtl_433.';
  }
  function apply(event) {
    if(!event) return;
    if(event.type==='status') {hint.textContent=event.message;}
    if(event.type!=='sensor') return;
    const list=Array.isArray(event.latest)?event.latest:null;
    if(list) {
      latest=new Map();
      list.forEach((item,index)=>{
        const [model,id]=String(item.label??'').split(' · ');
        latest.set(item.label,{model:model||'Sensor',id:id??'—',channel:item.channel??'',time:item.time??'',summary:item.summary??'',sort_key:(list.length-index)});
      });
    } else {
      const key=event.label??'Sensor';
      const [model,id]=String(key).split(' · ');
      latest.set(key,{model:model||'Sensor',id:id??'—',channel:event.reading?.channel??'',time:event.time??new Date().toISOString(),summary:event.summary??model.summary(event.reading),sort_key:Date.now()});
    }
    render();
    return latest.size;
  }
  function demoStart(settings) {
    start=performance.now();
    const tick=()=>{apply({type:'sensor',latest:model.demoReadings((performance.now()-start)/1000).map(entry=>({
      label:entry.label,time:new Date().toLocaleTimeString(),summary:entry.summary}))});render();timer=setTimeout(tick,1000);};
    tick();
  }
  const stop=()=>{clearTimeout(timer);timer=null;running=false;$('sensor-run').disabled=false;};
  $('sensor-run').addEventListener('click',()=>void action(async()=>{
    const settings=model.validate({source:$('sensor-source').value,
      frequency_hz:Math.round($('sensor-frequency').valueAsNumber*1e6),fps:5});
    stop();
    if(settings.source==='demo') {running=true;$('sensor-run').disabled=true;status(`Demo sensors · ${(settings.frequency_hz/1e6).toFixed(2)} MHz`,'running');demoStart(settings);}
    else await api.sensors(settings);
  }));
  $('sensor-stop').addEventListener('click',()=>void action(async()=>{stop();await api.stop();}));
  return {apply,stop,render,get running(){return running;},set running(value){running=value;}};
}
