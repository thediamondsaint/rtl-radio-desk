/* Aircraft snapshot model: validation + deterministic demo, shared by Electron and the site. */
(function () {
  const integer=(v,lo,hi)=>Number.isInteger(v)&&v>=lo&&v<=hi;
  const modes=['auto','0','14.4','19.7','25.4','32.8','38.6','42.1','49.6'];
  const defaults={source:'demo',gain:null,radius_miles:60,fps:2,latitude:null,longitude:null};
  function validate(value) {
    if(!value||typeof value!=='object'||Array.isArray(value)) throw Error('Invalid radar settings');
    const keys=Object.keys(value);
    if(keys.some(key=>!['source','gain','radius_miles','fps','latitude','longitude'].includes(key))) throw Error('Invalid radar settings');
    const {source,gain,radius_miles,fps}=value;
    if(!['demo','live'].includes(source)) throw Error('Invalid radar settings');
    if(!(gain===null||gain===undefined||gain==='auto'||Number.isFinite(Number(gain)))) throw Error('Invalid radar gain');
    if(!Number.isFinite(radius_miles)||radius_miles<1||radius_miles>150) throw Error('Range must be 1–150 miles');
    if(!integer(fps,1,10)) throw Error('Refresh must be 1–10 fps');
    return {source,gain:gain==='auto'||gain===undefined?null:Number(gain),radius_miles,fps};
  }
  const PLANES=[
    {address:'a1b2c3',call:'N510DK',altitude_ft:34000,speed_kt:452,heading_deg:128,nm:18,start:0.4},
    {address:'4c9f21',call:'DAL1041',altitude_ft:21000,speed_kt:388,heading_deg:305,nm:31,start:2.2},
    {address:'a8f312',call:'JBU630',altitude_ft:39000,speed_kt:468,heading_deg:75,nm:47,start:4.1},
    {address:'e4d017',call:'',altitude_ft:7200,speed_kt:132,heading_deg:210,nm:9,start:1.1},
    {address:'3d1a88',call:'SWA2214',altitude_ft:16000,speed_kt:344,heading_deg:352,nm:24,start:5.4},
    {address:'c02b45',call:'',altitude_ft:null,speed_kt:null,heading_deg:null,nm:null,start:0},
  ];
  const EARTH=69.05;
  function demoSnapshot(seconds,center,radiusMiles) {
    const [lat0,lon0]=center;
    const planes=[];
    for(const [index,plane] of PLANES.entries()) {
      const moved=(plane.nm??0)+(plane.speed_kt/3600)*seconds;
      const t=seconds+plane.start;
      const heading=(plane.heading_deg??0)+(index===3?12*Math.sin(seconds/9):0);
      const bearing=(heading*Math.PI)/180;
      const miles=Math.hypot(moved*Math.cos(bearing),moved*Math.sin(bearing));
      const angle=Math.atan2(moved*Math.sin(bearing),moved*Math.cos(bearing));
      const positioned=plane.nm!==null && seconds>plane.start+.5;
      const trail=[];
      if(positioned) for(let step=1;step<=8;step++) {
        const past=Math.max(0,moved-step*2.4), a=Math.atan2(past*Math.sin(bearing),past*Math.cos(bearing));
        trail.push([lat0+(past*Math.cos(a))/EARTH, lon0+(past*Math.sin(a))/(EARTH*Math.cos(lat0*Math.PI/180))]);
      }
      planes.push({address:plane.address,call:plane.call,altitude_ft:plane.altitude_ft,
        speed_kt:plane.speed_kt,heading_deg:plane.heading_deg,position_quality:positioned?(index%3===2?'Single frame':'Paired'):null,
        messages:12+index*7+Math.floor(seconds)%30,
        seconds_since_seen:Math.round((index*1.3+seconds*.35)%4),
        miles:positioned?miles:null,
        position:positioned?[lat0+(moved*Math.cos(angle))/EARTH, lon0+(moved*Math.sin(angle))/(EARTH*Math.cos(lat0*Math.PI/180))]:null,
        trail});
    }
    return planes.filter(plane=>plane.position===null||plane.miles<=radiusMiles)
      .sort((a,b)=>(a.miles??1e9)-(b.miles??1e9)||a.address.localeCompare(b.address));
  }
  const api={defaults,modes,validate,demoSnapshot,planes:PLANES.length};
  if(typeof module==='object'&&module.exports) module.exports=api; else globalThis.radioRadarModel=api;
}());
