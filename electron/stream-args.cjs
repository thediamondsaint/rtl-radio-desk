/* Main-process validation for radar and sensor stream requests. */
const MODES=['auto','0','14.4','19.7','25.4','32.8','38.6','42.1','49.6'];
const designator=/^[0-9a-f]{6}$/;

function validateRadar(value) {
  if(!value||typeof value!=='object'||Array.isArray(value)) throw Error('Invalid radar settings');
  const keys=Object.keys(value);
  if(keys.some(key=>!['source','gain','radius_miles','fps','latitude','longitude'].includes(key))) throw Error('Invalid radar settings');
  const {source,gain,radius_miles,fps,latitude,longitude}=value;
  if(!['demo','live'].includes(source)) throw Error('Radar source must be demo or live');
  if(!(gain===null||gain===undefined)) {
    if(typeof gain==='number') {if(!Number.isFinite(gain)||gain<0||gain>60) throw Error('Invalid radar gain');}
    else if(!MODES.includes(gain)) throw Error('Invalid radar gain');
  }
  if(!Number.isFinite(radius_miles)||radius_miles<1||radius_miles>150) throw Error('Range must be 1–150 miles');
  if(!Number.isInteger(fps)||fps<1||fps>10) throw Error('Refresh must be 1–10 fps');
  for(const [name,value,bound] of [['latitude',latitude,90],['longitude',longitude,180]]) {
    if(value===null||value===undefined) continue;
    if(!Number.isFinite(value)||Math.abs(value)>bound) throw Error(`Invalid ${name}`);
  }
  return {source,gain:typeof gain==='number'?gain:null,radius_miles,fps,
    latitude:latitude??null,longitude:longitude??null};
}

function validateSensors(value) {
  if(!value||typeof value!=='object'||Array.isArray(value)) throw Error('Invalid sensor settings');
  if(Object.keys(value).some(key=>!['source','frequency_hz','fps'].includes(key))) throw Error('Invalid sensor settings');
  const {source,frequency_hz,fps}=value;
  if(!['demo','live'].includes(source)) throw Error('Sensor source must be demo or live');
  if(!Number.isInteger(frequency_hz)||frequency_hz<500000||frequency_hz>1766000000) throw Error('Frequency must be 0.5–1766 MHz');
  if(!Number.isInteger(fps)||fps<1||fps>10) throw Error('Refresh must be 1–10 fps');
  return {source,frequency_hz,fps};
}

function validatePlane(plane) {
  if(!plane||typeof plane!=='object'||Array.isArray(plane)) return null;
  const address=String(plane.address??'');
  if(!designator.test(address)) return null;
  const number=(value,bound)=>typeof value==='number'&&Number.isFinite(value)&&Math.abs(value)<=bound?value:null;
  const trail=Array.isArray(plane.trail)?plane.trail.slice(0,12)
    .filter(point=>Array.isArray(point)&&point.length===2&&number(point[0],90)!==null&&number(point[1],180)!==null):[];
  const position=Array.isArray(plane.position)&&plane.position.length===2&&number(plane.position[0],90)!==null&&number(plane.position[1],180)!==null
    ?[plane.position[0],plane.position[1]]:null;
  return {address,call:String(plane.call??'').slice(0,8),altitude_ft:number(plane.altitude_ft,200000),
    speed_kt:number(plane.speed_kt,2000),heading_deg:number(plane.heading_deg,360),
    position_quality:['Paired','Single frame'].includes(plane.position_quality)?plane.position_quality:null,
    messages:Number.isSafeInteger(plane.messages)&&plane.messages>=0?plane.messages:0,
    seconds_since_seen:number(plane.seconds_since_seen,86400)??0,miles:number(plane.miles,20000),position,trail};
}

module.exports={validateRadar,validateSensors,validatePlane};
