/* Sensor reading model: validation, summary formatting and a deterministic demo. */
(function () {
  const FIELDS=[['temperature_C','°C',1],['temperature_F','°F',1],['humidity','% RH',0],['pressure_hPa','hPa',1],
    ['wind_avg_km_h','km/h wind',1],['rain_mm','mm rain',1],['moisture','% moisture',0]];
  const defaults={source:'demo',frequency_hz:433920000,fps:5};
  function validate(value) {
    if(!value||typeof value!=='object'||Array.isArray(value)) throw Error('Invalid sensor settings');
    if(Object.keys(value).some(key=>!['source','frequency_hz','fps'].includes(key))) throw Error('Invalid sensor settings');
    const {source,frequency_hz,fps}=value;
    if(!['demo','live'].includes(source)) throw Error('Invalid sensor settings');
    if(!Number.isInteger(frequency_hz)||frequency_hz<500000||frequency_hz>1766000000) throw Error('Frequency must be 0.5–1766 MHz');
    if(!Number.isInteger(fps)||fps<1||fps>10) throw Error('Refresh must be 1–10 fps');
    return {source,frequency_hz,fps};
  }
  function summary(reading) {
    const parts=[];
    for(const [name,unit,digits] of FIELDS) {
      const value=reading?.[name];
      if(typeof value==='number'&&Number.isFinite(value)) parts.push(`${value.toFixed(digits)} ${unit}`);
    }
    return parts.join(' · ');
  }
  function values(reading) {
    const out={};
    for(const [name] of FIELDS) {
      const value=reading?.[name];
      if(typeof value==='number'&&Number.isFinite(value)) out[name]=value;
    }
    return out;
  }
  const DEMO=[{model:'Acurite-Tower',id:7721,channel:'A',base:{temperature_C:21.4,humidity:44},drift:{temperature_C:.35,humidity:.6}},
    {model:'Fineoffset-WHx080',id:188,channel:'1',base:{temperature_C:18.9,humidity:61,pressure_hPa:1013.4}},
    {model:'Oregon-THN132N',id:42,channel:'2',base:{temperature_F:71.6,moisture:38}},
    {model:'LaCrosse-TX141THBv2',id:9,channel:'3',base:{temperature_C:24.1,humidity:51},interval:3}];
  function demoReadings(seconds) {
    return DEMO.map((entry,index)=>{
      const reading={model:entry.model,id:entry.id,channel:entry.channel,time:new Date().toISOString()};
      for(const [name,base] of Object.entries(entry.base)) {
        const drift=entry.drift?.[name]??0;
        reading[name]=drift?Number((base+drift*Math.sin(seconds/7+index)).toFixed(1)):base;
      }
      return {reading,label:`${entry.model} · ${entry.id}`,summary:summary(reading),values:values(reading)};
    }).filter((entry,index)=>!DEMO[index].interval||Math.floor(seconds/DEMO[index].interval)!==Math.floor((seconds-.2)/DEMO[index].interval));
  }
  const api={defaults,fields:FIELDS,validate,summary,values,demoReadings};
  if(typeof module==='object'&&module.exports) module.exports=api; else globalThis.radioSensorModel=api;
}());
