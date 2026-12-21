const { StringDecoder } = require('node:string_decoder');
const {modes} = require('./scan-model.js');
const {validatePlane} = require('./stream-args.cjs');

function scanEvents(notify, errorLine) {
  const reader=new StringDecoder('utf8');
  let line='', discarded=false;
  function parse(text) {
    if (!text.startsWith('@radio ')) { if (text) errorLine(text.slice(-2048));return; }
    let obj;
    try {obj=JSON.parse(text.slice(7));} catch {return;}
    if (!obj || typeof obj!=='object') return;
    if (obj.type==='axis' && Number.isFinite(obj.hz) && obj.hz>=500000 && obj.hz<=1766000000 &&
        Number.isFinite(obj.span) && obj.span>0 && obj.span<=1766000 && modes.includes(obj.mode)) {
      notify({type:'axis',hz:obj.hz,span:obj.span,mode:obj.mode});
    } else if (obj.type==='hits' && Number.isSafeInteger(obj.sweep) && Array.isArray(obj.hits)) {
      const hits=obj.hits.slice(0,100).filter(hit=>hit && Number.isSafeInteger(hit.hz) && hit.hz>=500000 && hit.hz<=1766000000 &&
         Number.isFinite(hit.strength) && modes.includes(hit.mode)).map(hit=>({hz:hit.hz,mode:hit.mode,strength:hit.strength,name:String(hit.name??'').slice(0,120)}));
      notify({type:'hits',hits,sweep:obj.sweep});
    } else if (obj.type==='center' && Number.isFinite(obj.latitude) && Math.abs(obj.latitude)<=90 &&
        Number.isFinite(obj.longitude) && Math.abs(obj.longitude)<=180 &&
        Number.isFinite(obj.radius_miles) && obj.radius_miles>=1 && obj.radius_miles<=150) {
      notify({type:'center',latitude:obj.latitude,longitude:obj.longitude,radius_miles:obj.radius_miles});
    } else if (obj.type==='aircraft' && Array.isArray(obj.planes)) {
      const planes=obj.planes.slice(0,500).map(validatePlane).filter(Boolean);
      notify({type:'aircraft',planes});
    } else if (obj.type==='sensor' && typeof obj.label==='string' && obj.reading && typeof obj.reading==='object') {
      const latest=Array.isArray(obj.latest)?obj.latest.slice(0,100).filter(item=>item && typeof item.label==='string' &&
        typeof item.summary==='string').map(item=>({label:item.label.slice(0,120),channel:String(item.channel??'').slice(0,4),
        time:String(item.time??'').slice(0,32),summary:item.summary.slice(0,200)})):undefined;
      notify({type:'sensor',label:obj.label.slice(0,120),time:String(obj.time??'').slice(0,32),
        reading:obj.reading,summary:typeof obj.summary==='string'?obj.summary.slice(0,200):undefined,latest});
    } else if (obj.type==='audio' && [obj.peak,obj.outputPeak,obj.rms].every(Number.isFinite) &&
        Array.isArray(obj.bands) && obj.bands.length===8 && obj.bands.every(Number.isFinite) &&
        Array.isArray(obj.columns) && obj.columns.length===48 && obj.columns.every(Number.isFinite)) {
      notify({type:'audio',peak:obj.peak,outputPeak:obj.outputPeak,rms:obj.rms,bands:obj.bands,columns:obj.columns,
        rate:obj.rate===32000?32000:24000});
    } else if (obj.type==='recording' && typeof obj.active==='boolean' && typeof obj.message==='string') {
      notify({type:'recording',active:obj.active,message:obj.message.slice(0,300)});
    } else if (['status','done','error'].includes(obj.type) && typeof obj.message==='string') {
      notify({type:obj.type,message:obj.message.slice(0,300)});
    }
  }
  return chunk=>{
    const pieces=reader.write(chunk).split('\n');
    for(let i=0;i<pieces.length;i++) {
      if (!discarded) {
        if (line.length+pieces[i].length>65536) {line='';discarded=true;}
        else line+=pieces[i];
      }
      if(i<pieces.length-1) {if(!discarded) parse(line.trimEnd());line='';discarded=false;}
    }
  };
}
module.exports={scanEvents};
