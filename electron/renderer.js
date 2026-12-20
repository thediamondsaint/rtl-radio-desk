const $ = id => document.getElementById(id);
const hosted = !window.radio && location.protocol !== 'radio-desk:';
const canvases = ['spectrum','waterfall','waveform'].map($);
const show = (message,phase) => {
  $('status').textContent=message;
  $('status').dataset.phase=phase;
  if (phase==='idle' || phase==='error') $('metrics').textContent='Not streaming';
};
const presets = {WFM:98.5,NFM:446,AM:121.5};
let worker, frozen=false;

function browserDemo() {
  const {port1,port2}=new MessageChannel();
  let timer, run=0, busy=false;
  port1.onmessage=({data})=>{ if(data?.type==='ack') busy=false; };
  worker.postMessage({type:'port',port:port2},[port2]);
  return {
    start({mode,mhz,fps}) {
      clearInterval(timer);
      const current=++run;
      port1.postMessage({type:'reset',run:current,hz:Math.round(mhz*1e6),span:mode==='WFM'?256:240});
      const tick=()=>{
        if (busy || document.hidden) return;
        busy=true;
        const buffer=globalThis.radioDemoFrame(performance.now()/1000,mode);
        port1.postMessage({type:'frame',run:current,sent:Date.now(),buffer},[buffer]);
      };
      tick(); timer=setInterval(tick,Math.round(1000/fps));
      show('Synthetic demo · running','running');
    },
    stop() { clearInterval(timer); show('Demo stopped','idle'); },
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
  $('start').disabled=$('stop').disabled=true;
  try { await fn(); } catch(error) { show(error.message,'error'); }
  finally { $('start').disabled=$('stop').disabled=false; }
}

function sourceUI() {
  const demo=$('source').value==='demo';
  $('preset-label').hidden=!demo;
  $('audio-label').hidden=demo;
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
    if(data.type==='stats' && !frozen && $('status').dataset.phase==='running') $('metrics').textContent=`${data.fps.toFixed(1)} fps · ${data.draw.toFixed(2)} ms draw`;
    if(data.type==='tuned') $('details').textContent=`${(data.hz/1e6).toFixed(6)} MHz center · ${data.span} kHz window`;
  };
  worker.onerror=event=>show(`Display worker: ${event.message}`,'error');
  const api=hosted?browserDemo():window.radio;
  const settings=()=>({source:$('source').value,mhz:$('frequency').valueAsNumber,
    mode:$('mode').value,fps:Number($('fps').value),audio:$('audio').checked});
  const start=()=>{setFreeze(false);return api.start(settings());};
  $('source').addEventListener('change',sourceUI);
  $('preset').addEventListener('change',()=>{
    const mode=$('preset').value;
    $('mode').value=mode; $('frequency').value=presets[mode];
    if ($('status').dataset.phase==='running' && hosted) void action(start);
  });
  $('controls').addEventListener('submit',event=>{event.preventDefault();void action(start);});
  $('stop').addEventListener('click',()=>void action(()=>api.stop()));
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
