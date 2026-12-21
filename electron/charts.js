/* Dedicated draw thread. Never builds a queue of frames or reads pixels back. */
importScripts('audio-model.js','audio-viz.js');
const audioViz=makeAudioViz();
let audioVisible=false,demo=false,audioMix=radioAudioModel.defaults,audioAt=0;
const BINS=512, ROWS=160;
const ring=new OffscreenCanvas(BINS,ROWS);
const history=ring.getContext('2d',{alpha:false});
const row=new ImageData(BINS,1);
const palette=Array.from({length:256},(_,i)=>{
  const t=i/255;
  return [Math.round(9+246*t**3),Math.round(21+234*t**.85),Math.round(40+190*Math.sin(t*Math.PI*.76))];
});
let head=0, filled=0, canvases, ctx, port, dpr=1, current=null, hz=98_500_000, span=256, mode='WFM';
let frames=0, lastStats=performance.now(), cpu=0, activeRun=0, frozen=false;
const bg='#0c1626', grid='#22334c', ink='#9dafc8', mint='#72e8c1';

function drawTrace(slot, values, low, high) {
  const c=ctx[slot], {width:w,height:h}=canvases[slot];
  const left=55*dpr,right=w-21*dpr,top=10*dpr,bottom=h-23*dpr;
  if(right<=left || bottom<=top) return;
  c.fillStyle=bg;c.fillRect(0,0,w,h);
  c.strokeStyle=grid;c.lineWidth=dpr;c.font=`${11*dpr}px system-ui`;c.fillStyle=ink;
  for(let i=0;i<=4;i++) {
    const y=top+(bottom-top)*i/4,x=left+(right-left)*i/4;
    c.beginPath();c.moveTo(left,y);c.lineTo(right,y);c.moveTo(x,top);c.lineTo(x,bottom);c.stroke();
    c.textAlign='right';c.fillText(slot===0 ? (high-(high-low)*i/4).toFixed(0) : (1-i*.5).toFixed(1),left-7*dpr,y+4*dpr);
    c.textAlign=i===0?'left':i===4?'right':'center';
    const lengthMs=512/(mode==='WFM'?32:24);
    c.fillText(slot===0 ? ((hz+(i/4-.5)*span*1000)/1e6).toFixed(3) : `${(lengthMs*i/4).toFixed(1)} ms`,x,bottom+16*dpr);
  }
  if (!values) return;
  c.strokeStyle=slot===0?mint:'#67baff';c.lineWidth=1.35*dpr;c.beginPath();
  for(let i=0;i<values.length;i++) {
    const level=Math.max(0,Math.min(1,(values[i]-low)/(high-low)));
    const x=left+(right-left)*i/(values.length-1), y=bottom-level*(bottom-top);
    if(i)c.lineTo(x,y);else c.moveTo(x,y);
  }
  c.stroke();
}
function insert(values) {
  const pixels=row.data;
  for(let i=0;i<BINS;i++) {
    const [r,g,b]=palette[Math.max(0,Math.min(255,Math.round((values[i]+100)*3.4)))];
    pixels[i*4]=r;pixels[i*4+1]=g;pixels[i*4+2]=b;pixels[i*4+3]=255;
  }
  history.putImageData(row,0,head);
  head=(head+1)%ROWS;filled=Math.min(ROWS,filled+1);
}
function drawHistory() {
  const c=ctx[1], {width:w,height:h}=canvases[1];
  c.fillStyle=bg;c.fillRect(0,0,w,h); c.imageSmoothingEnabled=false;
  const left=55*dpr,width=w-76*dpr;
  if(width<=0 || !filled) return;
  const y=h*(1-filled/ROWS);
  if(filled<ROWS) c.drawImage(ring,0,0,BINS,filled,left,y,width,h-y);
  else {
    const first=ROWS-head, split=h*first/ROWS;
    c.drawImage(ring,0,head,BINS,first,left,0,width,split);
    if(head)c.drawImage(ring,0,0,BINS,head,left,split,width,h-split);
  }
}
function draw(data) {
  if(!ctx) return;
  drawTrace(0,data?.subarray(0,BINS),-105,0);
  drawHistory();
  drawTrace(2,data?.subarray(BINS),-1,1);
}
function onFrame({data}) {
  if(data.type==='reset') {
    activeRun=data.run;demo=Boolean(data.demo);audioAt=0;audioViz.reset(); ({hz,span}=data);mode=data.mode??'WFM'; head=filled=0; current=null;draw(null);
    postMessage({type:'tuned',hz,span});return;
  }
  if(data.type!=='frame')return;
  // ACK after rAF + drawing. The main process retains just the newest pending frame.
  requestAnimationFrame(()=>{
    if(frozen || data.run!==activeRun) {port.postMessage({type:'ack',run:data.run});return;}
    const started=performance.now();
    current=new Float32Array(data.buffer);insert(current);draw(current);
    if(demo && audioVisible && started-audioAt>=95) {
      const audio=radioAudioModel.demoReading(current.subarray(BINS),mode==='WFM'?32000:24000,audioMix);
      audioAt=started;audioViz.update(audio);postMessage(audio);
    }
    const end=performance.now(), drawMs=end-started;
    const signal=current.subarray(BINS).some(value => Math.abs(value) > .001);
    port.postMessage({type:'ack',run:data.run,drawMs,signal,ageMs:Date.now()-data.sent});
    frames++;cpu+=drawMs;
    if(end-lastStats>=1000) {
      postMessage({type:'stats',fps:frames*1000/(end-lastStats),draw:cpu/frames});
      lastStats=end;frames=cpu=0;
    }
  });
}
onmessage=({data})=>{
  if(data.type==='canvas') {canvases=data.canvases;ctx=canvases.map(c=>c.getContext('2d',{alpha:false}));}
  if(data.type==='size') {dpr=data.dpr;data.sizes.forEach(([w,h],i)=>{canvases[i].width=w;canvases[i].height=h;});draw(current);}
  if(data.type==='audio-canvas') audioViz.init(data.canvases);
  if(data.type==='audio-size') audioViz.resize(data.sizes,data.dpr);
  if(data.type==='audio-visible') {audioVisible=data.value;audioViz.visibility(data.value);}
  if(data.type==='audio-mix') audioMix=data.settings;
  if(data.type==='audio-data' && !frozen) audioViz.update(data.event);
  if(data.type==='port') {port=data.port;port.onmessage=onFrame;}
  if(data.type==='freeze') {frozen=data.value;frames=cpu=0;lastStats=performance.now();}
};
