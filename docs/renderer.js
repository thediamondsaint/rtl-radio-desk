const $ = id => document.getElementById(id);
const hosted = !window.radio && location.protocol !== 'radio-desk:';
const canvases = ['spectrum','waterfall','waveform'].map($);
const show = (message,phase) => {
  $('status').textContent=message;
  $('status').dataset.phase=phase;
  if (phase==='idle' || phase==='error') $('metrics').textContent='Not streaming';
  monitor?.state();
};
const presets = {WFM:98.5,NFM:446,AM:121.5};
let worker, monitor, frozen=false, manual=false, manualAudible=false;

// Tabs: the shared chart dock is moved into whichever view needs it, so the
// worker keeps its OffscreenCanvas while the layout stays one tab at a time.
const tabs = {
  monitor: {panel:'tab-monitor', button:'tab-button-monitor', open:[], charts:true},
  scanner: {panel:'tab-scanner', button:'tab-button-scanner', open:['band-scanner'], charts:true},
  audio: {panel:'tab-audio', button:'tab-button-audio', open:['audio-monitor'], charts:true},
  library: {panel:'tab-library', button:'tab-button-library', open:['saved-channels','nearby-fm-panel'], charts:false},
};
let activeTab='monitor';
function showTab(name) {
  const def=tabs[name];
  if(!def) return;
  activeTab=name;
  for(const [key,entry] of Object.entries(tabs)) {
    const selected=key===name;
    $(entry.panel).hidden=!selected;
    $(entry.button).setAttribute('aria-selected',String(selected));
    $(entry.button).tabIndex=selected?0:-1;
    // The details elements keep their existing toggles and JS hooks.
    for(const id of entry.open) $(id).open=selected;
  }
  // Move the shared chart dock into the active view. It stays in the document
  // (hidden) on views without charts so the canvases keep their offscreen
  // contexts and the ResizeObserver can report the new size on return.
  const dock=$('chart-dock');
  const slot=def.charts?$(def.panel).querySelector('.chart-slot'):null;
  if(slot && slot!==dock) slot.append(dock);
  dock.hidden=!slot;
  $(def.panel).scrollTop=0;
}
function initTabs() {
  const names=Object.keys(tabs);
  for(const [name,def] of Object.entries(tabs)) {
    const button=$(def.button);
    button.addEventListener('click',()=>showTab(name));
    button.addEventListener('keydown',event=>{
      const step=event.key==='ArrowRight'?1:event.key==='ArrowLeft'?-1:0;
      if(!step) return;
      event.preventDefault();
      const next=names[(names.indexOf(activeTab)+step+names.length)%names.length];
      showTab(next);$(tabs[next].button).focus();
    });
    // Opening a panel's details directly (keyboard or a script) mirrors the tab.
    for(const id of def.open) $(id).addEventListener('toggle',()=>{
      if($(id).open && activeTab!==name) showTab(name);
    });
  }
  showTab('monitor');
}

function browserDemo() {
  const {port1,port2}=new MessageChannel();
  let timer, run=0, busy=false, pending=null, report=()=>{};
  const dispatch=buffer=>{
    busy=true;
    port1.postMessage({type:'frame',run,sent:Date.now(),buffer},[buffer]);
  };
  const publish=buffer=>{if(busy) pending=buffer;else dispatch(buffer);};
  const axis=event=>{pending=null;port1.postMessage({...event,type:'reset',run:++run,demo:true});};
  port1.onmessage=({data})=>{
    if(data?.type!=='ack') return;
    busy=false;
    if(pending) {const next=pending;pending=null;dispatch(next);}
  };
  worker.postMessage({type:'port',port:port2},[port2]);
  return {
    start({mode,mhz,fps}) {
      clearInterval(timer);
      axis({hz:Math.round(mhz*1e6),span:mode==='WFM'?256:240,mode});
      const tick=()=>{if (!document.hidden) publish(globalThis.radioDemoFrame(performance.now()/1000,mode));};
      tick(); timer=setInterval(tick,Math.round(1000/fps));
      show('Synthetic demo · running','running');
    },
    scanEvents(handler) {report=handler;},
    scan(value) {
      clearInterval(timer);
      const task=globalThis.radioScanModel.demoScanner(value,{publish,axis,report,
        status:message=>show(message,'running'),done:message=>{clearInterval(timer);show(message,'idle');}});
      timer=setInterval(()=>{if(!document.hidden) task(performance.now());},Math.round(1000/value.fps));
    },
    stop() { clearInterval(timer); pending=null; show('Demo stopped','idle'); },
  };
}

function setFreeze(value) {
  frozen=value;
  $('freeze').setAttribute('aria-pressed',String(value));
  $('freeze').setAttribute('aria-label',value?'Resume charts':'Freeze charts');
  $('freeze').title=value?'Resume charts':'Freeze charts, keep receiver running';
  $('freeze').firstElementChild.textContent=value?'↻':'Ⅱ';
  $('metrics').textContent=value?'Charts frozen':'Waiting for frames';
  worker.postMessage({type:'freeze',value});
}

async function action(fn) {
  const controls=[...document.querySelectorAll('#start,#stop,#scan-tools button')];
  controls.forEach(button=>{button.disabled=true;});
  try { await fn(); } catch(error) { show(error.message,'error'); }
  finally { controls.forEach(button=>{button.disabled=false;}); }
}

function sourceUI() {
  const demo=$('source').value==='demo';
  $('preset-label').hidden=!demo;
  $('audio-label').hidden=demo;
  monitor?.state();
  $('source-note').textContent=hosted?'Browser demo · all signals are synthetic. Use the Electron desktop app for USB reception.':
    demo?'Synthetic source · no tuner or speakers required.':'RTL-SDR source · one app at a time can own the USB tuner.';
}

function init() {
  if (!window.radio && !hosted) throw Error('Electron receiver bridge is unavailable.');
  if (typeof canvases[0].transferControlToOffscreen !== 'function') throw Error('This display needs a current browser with OffscreenCanvas support.');
  worker=new Worker('charts.js');
  const offscreen=canvases.map(canvas=>canvas.transferControlToOffscreen());
  worker.postMessage({type:'canvas',canvases:offscreen},offscreen);
  const resize=()=>{
    const dpr=Math.min(devicePixelRatio,2);
    worker.postMessage({type:'size',sizes:canvases.map(c=>[Math.max(1,Math.round(c.clientWidth*dpr)),Math.max(1,Math.round(c.clientHeight*dpr))]),dpr});
  };
  const observer=new ResizeObserver(resize);
  canvases.forEach(c=>observer.observe(c)); resize();
  worker.onmessage=({data})=>{
    if(data.type==='audio') monitor?.meter(data);
    if(data.type==='stats' && !frozen && $('status').dataset.phase==='running') $('metrics').textContent=`${data.fps.toFixed(1)} fps · ${data.draw.toFixed(2)} ms draw`;
    if(data.type==='tuned') $('details').textContent=`${(data.hz/1e6).toFixed(6)} MHz center · ${data.span} kHz window`;
  };
  worker.onerror=event=>show(`Display worker: ${event.message}`,'error');
  const api=hosted?browserDemo():window.radio;
  monitor=installAudioMonitor(api,worker,{hosted,isFrozen:()=>frozen,source:()=>$('source').value,
    status:()=>manual?$('status').dataset.phase:'idle', audible:()=>manualAudible});
  const settings=()=>({source:$('source').value,mhz:$('frequency').valueAsNumber,
    mode:$('mode').value,fps:Number($('fps').value),audio:$('audio').checked,
    monitor:monitor.settings(Math.round($('frequency').valueAsNumber*1e6),$('mode').value)});
  const start=()=>{setFreeze(false);const value=settings();manual=true;manualAudible=value.audio;return api.start(value);};
  const scanner={scanEvents:api.scanEvents,scan:value=>{manual=false;monitor.state();return api.scan(value);}};
  const tune=(hz,mode)=>{
    $('frequency').value=hz/1e6; $('mode').value=mode; return action(start);
  };
  installBandScanner(scanner,action,setFreeze,settings,tune);
  installSavedChannels(api.savedChannels,tune,()=>({hz:Math.round($('frequency').valueAsNumber*1e6),mode:$('mode').value}));
  installNearbyFM(api,tune);
  initTabs();
  function step(direction) {
    const field=$('frequency'), hz=Math.round(field.valueAsNumber*1e6);
    if(!Number.isFinite(hz)) {field.reportValidity();return;}
    const mode=$('mode').value, selection=$('tuning-step').value;
    const automatic={WFM:200,NFM:12.5,AM:hz<2000000?10:25};
    const stepHz=selection==='auto'?Math.round((automatic[mode]??1)*1000):Math.round(Number(selection)*1000);
    field.value=Math.max(500000,Math.min(1766000000,hz+direction*stepHz))/1e6;
    if(manual && $('status').dataset.phase==='running') void action(start);
  }
  $('tune-down').addEventListener('click',()=>step(-1));$('tune-up').addEventListener('click',()=>step(1));
  $('source').addEventListener('change',sourceUI);
  $('preset').addEventListener('change',()=>{
    const mode=$('preset').value;
    $('mode').value=mode; $('frequency').value=presets[mode];
    if ($('status').dataset.phase==='running' && hosted) void action(start);
  });
  $('controls').addEventListener('submit',event=>{event.preventDefault();void action(start);});
  $('stop').addEventListener('click',()=>void action(()=>{manual=false;monitor.state();return api.stop();}));
  $('freeze').addEventListener('click',()=>setFreeze(!frozen));
  if (hosted) {
    $('source').querySelector('[value=live]').remove();
    $('source').disabled=true;
    $('source-label').hidden=true;
    $('web-links').hidden=false;
    sourceUI();
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) void action(start);
  } else {
    window.addEventListener('message',event=>{
      if (event.source!==window || event.data!=='radio:frames' || event.ports.length!==1) return;
      worker.postMessage({type:'port',port:event.ports[0]},event.ports);
    });
    api.status(({message,phase})=>show(message,phase));
    sourceUI(); void action(()=>api.connect());
  }
}
try {init();} catch(error) {
  show(error.message,'error');
  ['start','stop','freeze'].forEach(id=>$(id).disabled=true);
}
