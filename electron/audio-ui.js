function installAudioMonitor(api,worker,{hosted,isFrozen,source,status,audible}) {
  const $=id=>document.getElementById(id);
  const panel=$('audio-monitor'), record=$('record-audio'), message=$('audio-message');
  const visible=()=>!panel.closest('.tabpanel')?.hidden && !panel.hidden;
  const model=globalThis.radioAudioModel, storage='radio-desk.audio.v1';
  let preferences;
  try {preferences=JSON.parse(localStorage.getItem(storage)||'null');} catch {preferences=null;}
  let mix;
  try {mix=model.validateAudio(preferences?.mix??model.defaults);} catch {mix=model.validateAudio(model.defaults);}
  let auto=preferences?.auto!==false, busy=false, recording=false, loaded=false, debounce, lastReading=0, recordAt=0;
  let selectedPreset='Flat', presets=model.presets;
  const slides=[], labels=[];
  function save() {try{localStorage.setItem(storage,JSON.stringify({mix,auto}));}catch{}}
  const show=text=>{message.textContent=text;};
  function error(err) {show(err?.message||String(err));}
  function selectPresets() {
    selectedPreset=presets.find(item=>item.gains.every((gain,i)=>gain===mix.eq[i]))?.name??'Custom';
    $('eq-preset').replaceChildren(...presets.map(item=>new Option(item.name,item.name)),new Option('Custom','Custom'));
    $('eq-preset').value=selectedPreset;
  }
  function sendMix() {
    worker.postMessage({type:'audio-mix',settings:model.validateMix(mix)});
    save();
    clearTimeout(debounce);
    if(api.audioMix) debounce=setTimeout(()=>{api.audioMix(model.validateMix(mix)).catch(error);},65);
  }
  const signed=n=>`${n>0?'+':''}${n.toFixed(1)} dB`;
  const response=$('eq-response'), line=document.createElementNS('http://www.w3.org/2000/svg','polyline');
  const base=document.createElementNS('http://www.w3.org/2000/svg','line');
  for(const [key,value] of Object.entries({x1:0,x2:320,y1:35,y2:35,class:'eq-grid'}))base.setAttribute(key,value);
  line.setAttribute('class','eq-line');response.append(base,line);
  function syncCurve() {
    labels.forEach((label,i)=>{label.textContent=signed(mix.eq[i]);slides[i].value=mix.eq[i];slides[i].setAttribute('aria-valuetext',signed(mix.eq[i]));});
    line.setAttribute('points',Array.from({length:81},(_,i)=>{
      const level=Math.max(-24,Math.min(24,model.response(50*180**(i/80),mix.eq)));
      return `${i*4},${35-level*1.25}`;
    }).join(' '));
  }
  model.centers.forEach((hz,i)=>{
    const label=document.createElement('label'), title=document.createElement('span'), input=document.createElement('input'), value=document.createElement('small');
    title.textContent=hz>=1000?`${hz/1000} kHz`:`${hz} Hz`;
    input.type='range';input.min=-12;input.max=12;input.step=.5;
    input.setAttribute('aria-label',`${title.textContent} gain`);
    label.append(title,input,value);$('eq-sliders').append(label);slides.push(input);labels.push(value);
    input.addEventListener('input',()=>{mix.eq[i]=input.valueAsNumber;selectedPreset='Custom';$('eq-preset').value=selectedPreset;syncCurve();sendMix();});
  });
  const putLevel=(id,db)=>{$(id).value=Math.round(db);$(`${id}-value`).textContent=`${db.toFixed(1)} dBFS`;};
  function meter(received) {
    if(isFrozen() || !visible())return;
    lastReading=Date.now();
    putLevel('input-meter',received.peak);putLevel('output-meter',received.outputPeak);
    $('rms-value').textContent=`RMS ${received.rms.toFixed(1)} dBFS`;
  }
  function resetMeters() {putLevel('input-meter',-96);putLevel('output-meter',-96);$('rms-value').textContent='—';lastReading=0;}
  function state() {
    const demo=source()==='demo';
    record.disabled=hosted || demo || busy || status()!=='running' || (!recording && !audible());
    record.title=!demo && !audible()?'Enable Play audio before starting live playback.':'Record processed audio to a local WAV';
    $('speaker-test').disabled=hosted;
    $('open-recordings').disabled=hosted;
    record.setAttribute('aria-pressed',String(recording));
    if(recording) {const s=Math.floor((Date.now()-recordAt)/1000);record.textContent=`■ Stop recording · ${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`;}
    else record.textContent='● Record WAV';
    $('capture-note').textContent=hosted?'Synthetic meters and EQ preview. Device selection, speaker test, and WAV recording require Electron.':
      'Output, RF gain, and squelch apply the next time you start listening. Volume and EQ adjust during playback.';
  }
  function showGain() {$('volume-value').textContent=`${Math.round(mix.volume*100)}%`; $('mute-audio').textContent=mix.muted?'Unmute':'Mute';$('mute-audio').setAttribute('aria-pressed',String(mix.muted));}
  async function deviceList() {
    if(!api.audioDevices || loaded)return;
    loaded=true;
    try {
      const data=await api.audioDevices();
      const devices=Array.isArray(data.devices)?data.devices:[];
      for(const {name,id} of devices) if(model.validDevice(id)&&id!==null&&id!==0xffffffff) $('output-device').add(new Option(name,id));
      if(Array.isArray(data.presets) && data.presets.length) {
        presets=data.presets.filter(item=>item && typeof item.name==='string'&&model.validEq(item.gains));
        if(!presets.length)presets=model.presets;
        selectPresets();
      }
      $('output-device').value=mix.device===null||mix.device===0xffffffff?'default':String(mix.device);
      if($('output-device').selectedIndex<0){$('output-device').value='default';mix.device=null;}
    } catch(err) {loaded=false;error(err);}
  }
  $('volume').value=Math.round(mix.volume*100);showGain();resetMeters();
  $('rf-gain').value=mix.gain===null?'auto':String(mix.gain);
  if($('rf-gain').selectedIndex<0)$('rf-gain').value='32.8';
  $('squelch').value=auto?'auto':String(mix.squelch);
  if($('squelch').selectedIndex<0)$('squelch').value='auto';
  $('volume').addEventListener('input',()=>{mix.volume=$('volume').valueAsNumber/100;showGain();sendMix();});
  $('mute-audio').addEventListener('click',()=>{mix.muted=!mix.muted;showGain();sendMix();});
  $('output-device').addEventListener('change',()=>{mix.device=$('output-device').value==='default'?null:Number($('output-device').value);save();});
  $('rf-gain').addEventListener('change',()=>{mix.gain=$('rf-gain').value==='auto'?null:Number($('rf-gain').value);save();});
  $('squelch').addEventListener('change',()=>{auto=$('squelch').value==='auto';mix.squelch=auto?0:Number($('squelch').value);save();});
  $('eq-preset').addEventListener('change',()=>{
    const preset=presets.find(item=>item.name===$('eq-preset').value);if(!preset)return;
    mix.eq=[...preset.gains];syncCurve();sendMix();
  });
  $('reset-eq').addEventListener('click',()=>{mix.eq=[...model.defaults.eq];selectPresets();syncCurve();sendMix();});
  $('speaker-test').addEventListener('click',async()=>{
    const button=$('speaker-test');button.disabled=true;
    try{await api.speakerTest({device:mix.device,volume:mix.volume});show('Test tone sent to the selected output.');}
    catch(err){error(err);}finally{button.disabled=false;}
  });
  record.addEventListener('click',async()=>{
    busy=true;state();
    try{await api.recording(!recording);}catch(err){error(err);}finally{busy=false;state();}
  });
  $('open-recordings').addEventListener('click',()=>{void api.openRecordings().catch(error);});
  api.audioEvents?.(event=>{
    if(event.type==='audio') {
      if(!visible() || isFrozen())return;
      meter(event);worker.postMessage({type:'audio-data',event});
    }
    if(event.type==='recording'){if(event.active && !recording) recordAt=Date.now();recording=event.active;show(event.message);state();}
  });
  const canvases=['audio-spectrum','audio-waterfall'].map($);
  const offscreen=canvases.map(c=>c.transferControlToOffscreen());
  worker.postMessage({type:'audio-canvas',canvases:offscreen},offscreen);
  function resize() {
    if(!visible())return;
    const dpr=Math.min(devicePixelRatio,2);
    worker.postMessage({type:'audio-size',sizes:canvases.map(c=>[Math.max(1,Math.round(c.clientWidth*dpr)),Math.max(1,Math.round(c.clientHeight*dpr))]),dpr});
  }
  const observer=new ResizeObserver(resize);canvases.forEach(c=>observer.observe(c));
  // Tab switching drives audio visibility in renderer.js; the first visit is lazy.
  function shown(){resize();void deviceList();loadReadings();}
  function loadReadings(){void deviceList();}
  setInterval(()=>{if(lastReading && Date.now()-lastReading>900 && !isFrozen())resetMeters();if(recording)state();},350);
  selectPresets();syncCurve();sendMix();state();
  return {meter,state,shown,settings(hz,mode){return model.validateAudio({...mix,squelch:auto?(hz>=30000000&&['AM','NFM'].includes(mode)?24:0):mix.squelch});}};
}
