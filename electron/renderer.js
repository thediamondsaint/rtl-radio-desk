const $ = id => document.getElementById(id);
const hosted = !window.radio && location.protocol !== 'radio-desk:';
const canvases = ['spectrum','waterfall','waveform'].map($);
const store = 'radio-desk.ui.v2';
let worker, monitor, radar, sensors, palette, savedUi, frozen=false, manual=false, manualAudible=false, chartsVisible=true;
let activeTab='monitor', visited=new Set();

function readPrefs() {
  try {return JSON.parse(localStorage.getItem(store)||'{}');} catch {return {};}
}
function writePrefs(extra) {
  // Stored values first so the current view always wins over the previous record.
  try {localStorage.setItem(store,JSON.stringify({...readPrefs(),...extra,tab:activeTab}));} catch {}
}

const show = (message,phase) => {
  const chip=$('status');
  chip.textContent=message;
  chip.dataset.phase=phase;
  if(phase==='idle'||phase==='error') $('metrics').textContent='Not streaming';
  monitor?.state();
};

/* ---- tabs: the shared chart dock moves into whichever view shows charts ---- */
const tabs = {
  monitor:{panel:'tab-monitor',button:'tab-button-monitor',charts:true},
  scanner:{panel:'tab-scanner',button:'tab-button-scanner',charts:true},
  audio:{panel:'tab-audio',button:'tab-button-audio',charts:true},
  radar:{panel:'tab-radar',button:'tab-button-radar',charts:false},
  sensors:{panel:'tab-sensors',button:'tab-button-sensors',charts:false},
  library:{panel:'tab-library',button:'tab-button-library',charts:false},
};
function showTab(name,{remember=true}={}) {
  const def=tabs[name];
  if(!def) return;
  activeTab=name;
  for(const [key,entry] of Object.entries(tabs)) {
    const selected=key===name;
    $(entry.panel).hidden=!selected;
    $(entry.button).setAttribute('aria-selected',String(selected));
    $(entry.button).tabIndex=selected?0:-1;
  }
  const dock=$('chart-dock');
  const slot=def.charts?$(def.panel).querySelector('.chart-slot'):null;
  if(slot && slot!==dock) slot.append(dock);
  dock.hidden=!slot;
  // The worker only rasterises the audio views when they are on screen.
  chartsVisible=Boolean(def.charts);
  worker?.postMessage({type:'audio-visible',value:name==='audio'});
  if(name==='library' && !visited.has('library')) {visited.add('library');savedUi?.show?.();}
  if(name==='audio' && !visited.has('audio')) {visited.add('audio');monitor?.shown?.();}
  if(name==='radar') radar?.resize?.();
  $(def.panel).scrollTop=0;
  if(remember) writePrefs({});
}
function initTabs() {
  const names=Object.keys(tabs);
  for(const [name,def] of Object.entries(tabs)) {
    const button=$(def.button);
    button.addEventListener('click',()=>showTab(name));
    button.addEventListener('keydown',event=>{
      const step=event.key==='ArrowRight'?1:event.key==='ArrowLeft'?-1:event.key==='Home'?-99:event.key==='End'?99:0;
      if(!step) return;
      event.preventDefault();
      const index=step===-99?0:step===99?names.length-1:(names.indexOf(activeTab)+step+names.length)%names.length;
      showTab(names[index]);$(tabs[names[index]].button).focus();
    });
  }
}

/* ---- browser demo source (GitHub Pages) ---------------------------------- */
function browserDemo() {
  const {port1,port2}=new MessageChannel();
  let timer, run=0, busy=false, pending=null, report=()=>{}, radarHandler=()=>{}, sensorHandler=()=>{};
  const dispatch=buffer=>{busy=true;port1.postMessage({type:'frame',run,sent:Date.now(),buffer},[buffer]);};
  const publish=buffer=>{if(busy) pending=buffer;else dispatch(buffer);};
  const axis=event=>{pending=null;port1.postMessage({...event,type:'reset',run:++run});};
  port1.onmessage=({data})=>{
    if(data?.type!=='ack') return;
    busy=false;
    if(pending) {const next=pending;pending=null;dispatch(next);}
  };
  worker.postMessage({type:'port',port:port2},[port2]);
  const clear=()=>{clearInterval(timer);timer=null;};
  return {
    start({mode,mhz,fps}) {
      clear();
      axis({hz:Math.round(mhz*1e6),span:mode==='WFM'?256:240,mode});
      const tick=()=>publish(globalThis.radioDemoFrame(performance.now()/1000,mode));
      tick(); timer=setInterval(tick,Math.round(1000/fps));
      show('Synthetic demo · running','running');
    },
    scanEvents(handler) {report=handler;},
    scan(value) {
      clear();
      const task=globalThis.radioScanModel.demoScanner(value,{publish,axis,report,
        status:message=>show(message,'running'),done:message=>{clear();show(message,'idle');}});
      timer=setInterval(()=>task(performance.now()),Math.round(1000/value.fps));
    },
    radarEvents(handler) {radarHandler=handler;},
    radar(settings) {show(`Demo radar · ${settings.radius_miles} mi`,'running');void radarHandler;},
    sensorEvents(handler) {sensorHandler=handler;},
    sensors(settings) {show(`Demo sensors on ${(settings.frequency_hz/1e6).toFixed(2)} MHz`,'running');void sensorHandler;},
    stop() {clear();pending=null;show('Stopped','idle');},
  };
}

function setFreeze(value) {
  frozen=value;
  const button=$('freeze');
  button.setAttribute('aria-pressed',String(value));
  button.setAttribute('aria-label',value?'Resume charts':'Freeze charts');
  button.title=value?'Resume charts':'Freeze charts, keep receiving (F)';
  button.firstElementChild.textContent=value?'↻':'Ⅱ';
  $('metrics').textContent=value?'Charts frozen':'Waiting for frames';
  worker.postMessage({type:'freeze',value});
}

const runnable = () => [...document.querySelectorAll('#start,#stop,#scan-tools button,#radar-run,#radar-stop,#sensor-run,#sensor-stop')];
async function action(fn) {
  const controls=runnable();
  controls.forEach(button=>{button.disabled=true;});
  try { await fn(); } catch(error) { show(error.message??String(error),'error'); }
  finally { controls.forEach(button=>{button.disabled=false;}); }
}

function sourceUI() {
  const demo=$('source').value==='demo';
  $('preset-label').hidden=!demo;
  $('audio-label').hidden=demo;
  monitor?.state();
}

/* ---- wiring -------------------------------------------------------------- */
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

  const prefs=readPrefs();
  worker.onmessage=({data})=>{
    if(data.type==='stats' && !frozen && chartsVisible && $('status').dataset.phase==='running') $('metrics').textContent=`${data.fps.toFixed(1)} fps · ${data.draw.toFixed(2)} ms draw`;
    if(data.type==='tuned') $('details').textContent=`${(data.hz/1e6).toFixed(4)} MHz · ${data.span} kHz window`;
    if(data.type==='audio') monitor?.meter(data);
    if(data.type==='readout') $('spectrum-meta').textContent=data.label;
    if(data.type==='tune') { $('frequency').value=Number((data.hz/1e6).toFixed(6)); tuneTo(data.hz,$('mode').value); }
  };
  worker.onerror=event=>show(`Display worker: ${event.message}`,'error');

  const api=hosted?browserDemo():window.radio;
  monitor=installAudioMonitor(api,worker,{hosted,isFrozen:()=>frozen,source:()=>$('source').value,
    status:()=>manual?$('status').dataset.phase:'idle',audible:()=>manualAudible});
  const settings=settingsNow;
  const start=()=>{setFreeze(false);const value=settings();manual=true;manualAudible=value.audio;return api.start(value);};
  const scanner={scanEvents:api.scanEvents,scan:value=>{manual=false;monitor.state();return api.scan(value);}};
  function tuneTo(hz,mode) {
    $('frequency').value=Number((hz/1e6).toFixed(6));
    if(mode) $('mode').value=mode;
    return action(start);
  }
  installBandScanner(scanner,action,setFreeze,settings,tuneTo);
  savedUi=installSavedChannels(api.savedChannels,tuneTo,()=>({hz:Math.round($('frequency').valueAsNumber*1e6),mode:$('mode').value}));
  window.savedUi=window.savedUi??null;
  installNearbyFM(api,tuneTo);
  radar=installRadar({api,action,isFrozen:()=>frozen,status:show});
  sensors=installSensors({api,action,status:show});

  if(hosted) {
    $('source').querySelector('[value=live]').remove();
    $('source').disabled=true;
    $('source-label')?.remove();
    $('web-links').hidden=false;
    ['radar-source','sensor-source'].forEach(id=>{$(id).querySelector('[value=live]').remove();$(id).disabled=true;});
  } else {
    window.addEventListener('message',event=>{
      if (event.source!==window || event.data!=='radio:frames' || event.ports.length!==1) return;
      worker.postMessage({type:'port',port:event.ports[0]},event.ports);
    });
    api.status(({message,phase})=>show(message,phase));
    api.radarEvents(event=>radar.apply(event));
    api.sensorEvents(event=>sensors.apply(event));
    void action(()=>api.connect());
  }
  sourceUI();
  $('source').addEventListener('change',()=>{sourceUI();writePrefs({source:$('source').value});});
  $('preset').addEventListener('change',()=>{
    const mode=$('preset').value;
    $('mode').value=mode; $('frequency').value={WFM:98.5,NFM:446,AM:121.5}[mode];
    if ($('status').dataset.phase==='running') void action(start);
  });
  $('controls').addEventListener('submit',event=>{event.preventDefault();void action(start);});
  $('start').addEventListener('click',()=>void action(start));
  $('stop').addEventListener('click',()=>void action(()=>{manual=false;radar.running=false;sensors.running=false;monitor.state();return api.stop();}));
  $('freeze').addEventListener('click',()=>setFreeze(!frozen));
  $('tune-down').addEventListener('click',()=>step(-1));
  $('tune-up').addEventListener('click',()=>step(1));
  $('help-open').addEventListener('click',()=>$('help-dialog').showModal());
  $('help-close').addEventListener('click',()=>$('help-dialog').close());
  $('palette-open').addEventListener('click',event=>palette.open(event.currentTarget));
  $('frequency').addEventListener('change',()=>writePrefs());
  // Charts: hover to read the trace, click to tune straight to a signal.
  const spectrum=$('spectrum');
  let cursorAt=0;
  const fractionOf=event=>{
    const rect=spectrum.getBoundingClientRect();
    return Math.max(0,Math.min(1,(event.clientX-rect.left)/rect.width));
  };
  spectrum.addEventListener('pointermove',event=>{
    const now=performance.now();
    if(now-cursorAt<33) return;           // ~30 Hz is plenty for a readout
    cursorAt=now;
    worker.postMessage({type:'cursor',x:fractionOf(event)});
  });
  spectrum.addEventListener('pointerleave',()=>worker.postMessage({type:'cursor',x:null}));
  spectrum.addEventListener('click',event=>worker.postMessage({type:'pick',x:fractionOf(event)}));

  if(prefs.band) $('band').value=prefs.band;
  if(prefs.radius) $('radar-range').value=prefs.radius;
  if(prefs.source && !hosted) $('source').value=prefs.source;
  sourceUI();
  initTabs();
  showTab(prefs.tab&&tabs[prefs.tab]?prefs.tab:'monitor',{remember:false});
  bindShortcuts(api,start,tuneTo,scanner);
}

function step(direction) {
  const field=$('frequency'), hz=Math.round(field.valueAsNumber*1e6);
  if(!Number.isFinite(hz)) {field.reportValidity();return;}
  const mode=$('mode').value, selection=$('tuning-step').value;
  const automatic={WFM:200,NFM:12.5,AM:hz<2000000?10:25};
  const stepHz=selection==='auto'?Math.round((automatic[mode]??1)*1000):Math.round(Number(selection)*1000);
  const next=Math.max(500000,Math.min(1766000000,hz+direction*stepHz));
  field.value=Number((next/1e6).toFixed(6));
  if(manual && $('status').dataset.phase==='running' && !hosted) void action(()=>window.radio.start(settingsNow()));
}
function settingsNow() {
  return {source:$('source').value,mhz:$('frequency').valueAsNumber,mode:$('mode').value,
    fps:Number($('fps').value),audio:$('audio').checked,
    monitor:monitor.settings(Math.round($('frequency').valueAsNumber*1e6),$('mode').value)};
}


function commands(api,start,tuneTo,scanner) {
  const bands=globalThis.radioBandCatalogue?.bands??[];
  const list=[
    {id:'tab',title:'Go to Monitor',hint:'View 1',run:()=>showTab('monitor')},
    {id:'tab',title:'Go to Scanner',hint:'View 2',run:()=>showTab('scanner')},
    {id:'tab',title:'Go to Audio',hint:'View 3',run:()=>showTab('audio')},
    {id:'tab',title:'Go to Radar',hint:'View 4',run:()=>showTab('radar')},
    {id:'tab',title:'Go to Sensors',hint:'View 5',run:()=>showTab('sensors')},
    {id:'tab',title:'Go to Library',hint:'View 6',run:()=>showTab('library')},
    {id:'run',title:'Start or restart the receiver',hint:'Space',keywords:'play listen',run:()=>void action(start)},
    {id:'stop',title:'Stop the receiver',hint:'Esc',keywords:'halt',run:()=>void action(()=>api.stop())},
    {id:'freeze',title:frozen?'Resume the charts':'Freeze the charts',hint:'F',keywords:'pause',run:()=>setFreeze(!frozen)},
    {id:'scan',title:'Scan the selected band once',hint:'S',keywords:'find signals',run:()=>$('scan-tools').querySelector('[value=scan]').click()},
    {id:'sweep',title:'Start the live band sweep',keywords:'waterfall',run:()=>$('scan-tools').querySelector('[value=sweep]').click()},
    {id:'hunt',title:'Start Smart hunt',keywords:'activity seek',run:()=>$('scan-tools').querySelector('[value=hunt]').click()},
    {id:'audio',title:'Toggle audio monitoring',keywords:'sound volume',run:()=>{$('audio').checked=!$('audio').checked;$('audio').dispatchEvent(new Event('change'));}},
    {id:'record',title:'Toggle WAV recording',keywords:'capture',run:()=>$('record-audio').click()},
    {id:'radar',title:'Start the aircraft radar',keywords:'adsb 1090 aircraft',run:()=>$('radar-run').click()},
    {id:'sensors',title:'Start the sensor decoder',keywords:'rtl_433 weather',run:()=>$('sensor-run').click()},
    {id:'help',title:'Show keyboard shortcuts',hint:'?',run:()=>$('help-dialog').showModal()},
    {id:'saved',title:'Save the current frequency as a favorite',keywords:'bookmark',run:()=>$('save-favorite').click()},
    {id:'export',title:'Export saved channels as SDR++ JSON',run:()=>$('saved-export').click()},
    {id:'recordings',title:'Open the recordings folder',run:()=>$('open-recordings').click()},
  ];
  const stations=[];
  for(const band of bands) stations.push({title:`Tune ${band.title}`,hint:`${(band.start/1e6).toFixed(3)} MHz`,keywords:band.id,run:()=>{$('category').value=band.category;$('category').dispatchEvent(new Event('change'));$('band').value=band.id;$('band').dispatchEvent(new Event('change'));tuneTo(band.start,band.mode);}});
  return () => [...list,...stations];
}

function bindShortcuts(api,start,tuneTo,scanner) {
  document.addEventListener('keydown',event=>{
    const typing=/^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)||event.target.isContentEditable;
    if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k') {event.preventDefault();palette.toggle();return;}
    if(event.key==='Escape'&&!palette.isOpen&&!$('help-dialog').open&&!$('saved-dialog').open){event.preventDefault();void action(()=>api.stop());return;}
    if(typing||event.ctrlKey||event.metaKey||event.altKey) return;
    if(event.key==='?'||(event.key==='/'&&event.shiftKey)) {event.preventDefault();$('help-dialog').showModal();return;}
    if(event.key==='/') {event.preventDefault();$('frequency').focus();$('frequency').select();return;}
    if(event.key===' ') {event.preventDefault();void action(start);return;}
    if(event.key.toLowerCase()==='f') {event.preventDefault();setFreeze(!frozen);return;}
    if(event.key.toLowerCase()==='s') {event.preventDefault();$('scan-tools').querySelector('[value=scan]').click();return;}
    const index=Number(event.key);
    if(index>=1&&index<=6) {event.preventDefault();showTab(Object.keys(tabs)[index-1]);}
  });
  palette=installPalette({items:commands(api,start,tuneTo,scanner)});
}

try {init();} catch(error) {
  show(error.message,'error');
  runnable().forEach(button=>{button.disabled=true;});
}
