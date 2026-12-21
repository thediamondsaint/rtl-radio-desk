/* Validated band settings and synthetic sweeps, shared by Electron and Pages. */
(function () {
  const node=typeof module==='object' && module.exports;
  const catalogue=node?require('./catalogue.js'):globalThis.radioBandCatalogue;
  const makeWave=node?require('./demo.js'):globalThis.radioDemoFrame;
  const modes=['WFM','NFM','AM','USB','LSB','CW'];
  const integerHz=value=>Number.isSafeInteger(value) && value>=500000 && value<=1766000000;

  function validateScan(value) {
    const band=catalogue.bands.find(item=>item.id===value?.band);
    if (!band || !['demo','live'].includes(value.source) || !['scan','sweep','hunt'].includes(value.operation) ||
        ![10,20,30,60].includes(value.fps) || typeof value.audio!=='boolean' ||
        !Number.isFinite(value.threshold) || !(value.threshold>0 && value.threshold<=60)) throw Error('Invalid band or scan settings');
    const {start,stop,mode}=value.band==='Custom'?value:band;
    if (!integerHz(start) || !integerHz(stop) || stop-start<10000 || !modes.includes(mode))
      throw Error('Use 0.5–1766 MHz and a span of at least 0.010 MHz.');
    return {source:value.source,operation:value.operation,band:band.id,start,stop,mode,threshold:value.threshold,fps:value.fps,audio:value.audio};
  }

  function bandAxis(settings) {
    return {type:'axis',hz:(settings.start+settings.stop)/2,span:(settings.stop-settings.start)/1000,mode:settings.mode};
  }
  function demoSweep(settings, sweep) {
    const values=new Float32Array(1024);
    const carriers=[{bin:98,strength:16},{bin:245,strength:33},{bin:380,strength:20+7*Math.sin(sweep*.65)}];
    for (let i=0;i<512;i++) {
      values[i]=-91+2*Math.sin(i*1.9+sweep);
      for (const c of carriers) values[i]+=c.strength*Math.exp(-((i-c.bin)**2)/9);
    }
    const hits=carriers.filter(c=>c.strength>=settings.threshold).map(c=>({
      hz:Math.round(settings.start+(settings.stop-settings.start)*c.bin/512),
      mode:settings.mode,strength:Math.round(c.strength*10)/10,name:'Synthetic carrier',
    })).sort((a,b)=>b.strength-a.strength);
    return {buffer:values.buffer,hits};
  }

  function demoScanner(settings,{publish,axis,report,status,done}) {
    let sweep=0, next=0, hit=null, ends=0;
    axis(bandAxis(settings));
    return now=>{
      if (hit && now<ends) {publish(makeWave(now/1000,settings.mode));return;}
      if (hit) {hit=null;axis(bandAxis(settings));}
      if (now<next) return;
      next=now+800;
      const data=demoSweep(settings,++sweep);
      publish(data.buffer);
      report({type:'hits',hits:data.hits,sweep});
      if (settings.operation==='scan') done('Synthetic scan complete');
      else if (settings.operation==='hunt' && data.hits.length) {
        hit=data.hits[(sweep-1)%data.hits.length];ends=now+2400;
        axis({type:'axis',hz:hit.hz,span:settings.mode==='WFM'?256:240,mode:settings.mode});
        status(`Demo hunt · monitoring ${(hit.hz/1e6).toFixed(4)} MHz`);
      } else status(`Synthetic sweep ${sweep} · ${data.hits.length} signals`);
    };
  }
  const api={validateScan,bandAxis,demoSweep,demoScanner,modes,catalogue};
  if (node) module.exports=api;
  else globalThis.radioScanModel=api;
}());
