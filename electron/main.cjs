const { app, BrowserWindow, ipcMain, MessageChannelMain, protocol, net, shell, dialog } = require('electron');
const { spawn, execFile } = require('node:child_process');
const { promisify }=require('node:util');
const {mkdir}=require('node:fs/promises');
const execPython=promisify(execFile);
const python=()=>process.env.RADIO_DESK_PYTHON || 'python';
const { join } = require('node:path');
const bridge=join(__dirname,'radio_bridge.py');
const { pathToFileURL } = require('node:url');
const { unpack, latestOnly, validate } = require('./frame-pipe.cjs');
const demoFrame = require('./demo.js');
const {validateScan,bandAxis,demoScanner}=require('./scan-model.js');
const {scanEvents}=require('./scan-protocol.cjs');
const {defaults,validateAudio,validateMix,validDevice}=require('./audio-model.js');
const {service:savedChannels}=require('./saved-channels.cjs');
const {validateRadar,validateSensors}=require('./stream-args.cjs');

const url = 'radio-desk://app/index.html';
const assets = new Set(['/index.html','/renderer.js','/charts.js','/demo.js','/app.css','/catalogue.js','/scan-model.js','/scan-ui.js','/audio-model.js','/audio-ui.js','/audio-viz.js','/saved-ui.js','/fm-ui.js','/radar-model.js','/radar-ui.js','/sensor-model.js','/sensor-ui.js','/palette.js']);
protocol.registerSchemesAsPrivileged([{scheme:'radio-desk', privileges:{standard:true, secure:true, supportFetchAPI:true}}]);
const bench = process.argv.includes('--bench');
const liveTest = process.argv.includes('--live-test');
const test = bench || liveTest;
let window, port, mailbox, producer, interval, quitting = false;
let radarChild = null, sensorChild = null;
let documentId = 0, manualAudio=false;
let produced = 0, drawn = 0, signalFrames = 0, t0, stats = [], ages = [], run = 0, chain = Promise.resolve();

const status = (message, phase) => { if (window && !window.isDestroyed()) window.webContents.send('radio:status', {message, phase}); };
const report = event => { if (window && !window.isDestroyed()) window.webContents.send('radio:scan-event',event); };
const audioEvent = event => { if(window && !window.isDestroyed()) window.webContents.send('radio:audio-event',event); };
const radarEvent = event => { if(window && !window.isDestroyed()) window.webContents.send('radio:radar-event',event); };
const sensorEvent = event => { if(window && !window.isDestroyed()) window.webContents.send('radio:sensor-event',event); };
const runAudioCommand = args => execPython(python(),['-u',bridge,...args],{timeout:8000,maxBuffer:64*1024,windowsHide:true});
function sendAudio(command) {
  if(!manualAudio || !producer?.stdin.writable) return false;
  if(producer.stdin.writableLength>4096) return false;
  producer.stdin.write(JSON.stringify(command)+'\n');
  return true;
}
const transaction = fn => { const value = chain.then(fn); chain = value.catch(() => {}); return value; };

function stopStream(which) {
  const child = which === 'radar' ? radarChild : sensorChild;
  if (which === 'radar') radarChild = null; else sensorChild = null;
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  try { if (child.stdin.writable) child.stdin.end('stop\n'); } catch { /* already gone */ }
}

function startStream(which, script, payload, isCurrent) {
  stopStream(which);
  const child = spawn(python(), ['-u', join(__dirname, script), `--${which}`, JSON.stringify(payload)],
    { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  if (which === 'radar') radarChild = child; else sensorChild = child;
  const forward = which === 'radar' ? radarEvent : sensorEvent;
  let errors = '';
  child.stdin.on('error', () => {});
  child.stdout.resume(); // streams emit JSON on stderr only
  child.stderr.on('data', scanEvents(event => {
    if ((which === 'radar' ? radarChild : sensorChild) !== child) return;
    if (event.type === 'error') { errors = event.message; status(event.message, 'error'); return; }
    if (event.type === 'done') { status(event.message, 'idle'); return; }
    if (event.type === 'status') { status(event.message, 'running'); return; }
    forward(event);
  }, line => { errors = line; }));
  child.on('error', error => {
    if ((which === 'radar' ? radarChild : sensorChild) === child) status(error.message, 'error');
  });
  child.on('close', code => {
    if ((which === 'radar' ? radarChild : sensorChild) !== child) return;
    if (which === 'radar') radarChild = null; else sensorChild = null;
    status(code === 0 ? `${which === 'radar' ? 'Radar' : 'Sensor'} decoder stopped` : errors || `Decoder exited (${code})`,
      code === 0 ? 'idle' : 'error');
  });
}

async function stop() {
  const child = producer;
  producer = null;
  manualAudio=false;
  clearInterval(interval); interval = null;
  stopStream('radar'); stopStream('sensors');
  mailbox?.reset();
  if (child && child.exitCode === null && child.signalCode === null) {
    const closed = new Promise(resolve => child.once('close', resolve));
    const watchdog = setTimeout(() => {
      if (child.pid && child.exitCode === null && child.signalCode === null) {
        if (process.platform === 'win32') spawn('taskkill.exe',['/PID',String(child.pid),'/T','/F'], {windowsHide:true, stdio:'ignore'}).on('error', () => child.kill());
        else child.kill();
      }
    }, 2200);
    try { if (child.stdin.writable) child.stdin.end('stop\n'); await closed; }
    finally { clearTimeout(watchdog); }
  }
  status('Receiver idle', 'idle');
}

async function disconnect(expectedPort) {
  if (!expectedPort || port !== expectedPort) return;
  // Invalidate the old channel before close can deliver any callbacks.
  port = mailbox = null;
  expectedPort.close();
  await stop();
}

async function start(raw, isCurrent) {
  const settings = validate(raw);
  const mix=validateAudio(raw.monitor??defaults);
  if (!port) throw Error('Display not connected');
  await stop();
  if (!isCurrent()) throw Error('Display disconnected');
  const id=++run;
  produced=drawn=signalFrames=0; t0=undefined; stats=[]; ages=[];
  mailbox.reset();
  const span = settings.mode === 'WFM' ? 256 : 240;
  port.postMessage({type:'reset', run:id, hz:settings.hz, span,mode:settings.mode,demo:settings.source==='demo'});
  function publish(buffer) {
    if (!produced++) status(settings.source==='live' ? 'Receiving from RTL-SDR' : 'Synthetic demo · no USB tuner', 'running');
    mailbox.push({type:'frame', run:id, sent:Date.now(), buffer});
  }
  if (settings.source==='demo') {
    status('Starting synthetic demo…','starting');
    interval=setInterval(() => {
      const t=performance.now()/1000;
      publish(demoFrame(t,settings.mode));
      if (bench) publish(demoFrame(t+.004,settings.mode)); // guaranteed overload even with coarse Windows timers
    }, bench ? 8 : Math.round(1000/settings.fps));
  } else {
    status('Opening RTL-SDR…','starting');
    const child = spawn(python(), ['-u',bridge,
      String(settings.hz),settings.mode,String(settings.fps),settings.audio?'1':'0',JSON.stringify(mix)], {windowsHide:true, stdio:['pipe','pipe','pipe']});
    producer=child;manualAudio=true;
    let errors='';
    child.stdin.on('error', () => {});
    child.stderr.on('data',scanEvents(event=>{
      if(producer!==child && event.type!=='recording') return;
      if(event.type==='audio') audioEvent(event);
      if(event.type==='recording') audioEvent(event);
      if(event.type==='error') errors=event.message;
    },line=>{errors=line;}));
    child.stdout.on('data', unpack(buffer => { if (producer===child) publish(buffer); }));
    child.on('error', error => { if (producer===child) { status(error.message,'error'); if(test) finish(false); } });
    child.on('close', code => {
      if (producer===child) {
        producer=null;manualAudio=false;
        const message=errors.trim() || `Radio process exited (${code})`;
        console.error(message); status(message,'error'); if(test) finish(false);
      }
    });
  }
}

async function startScan(raw, isCurrent) {
  const settings=validateScan(raw);
  if(!port) throw Error('Display not connected');
  await stop();
  if(!isCurrent() || !port) throw Error('Display disconnected');
  report({type:'hits',hits:[],sweep:0});
  let signature='', completion='Scan complete';
  const axis=event=>{
    const key=`${event.hz}/${event.span}/${event.mode}`;
    if(key===signature) return;
    signature=key; mailbox.reset();
    port.postMessage({...event,type:'reset',run:++run,demo:settings.source==='demo'});
  };
  const publish=buffer=>mailbox.push({type:'frame',run,sent:Date.now(),buffer});
  status(settings.source==='demo'?'Starting synthetic scanner…':'Opening RTL-SDR for band scan…','starting');
  if (settings.source==='demo') {
    const tick=demoScanner(settings,{publish,axis,report,status:message=>status(message,'running'),done:message=>{
      clearInterval(interval); interval=null; status(message,'idle');
    }});
    interval=setInterval(()=>tick(performance.now()),Math.round(1000/settings.fps));
    return;
  }
  axis(bandAxis(settings));
  const {operation,band,threshold,start,stop:stopHz,mode,fps,audio}=settings;
  const request={operation,band,threshold,start,stop:stopHz,mode,fps,audio};
  const child=spawn(process.env.RADIO_DESK_PYTHON || 'python',['-u',join(__dirname,'radio_bridge.py'),'--scan',JSON.stringify(request)],
    {windowsHide:true,stdio:['pipe','pipe','pipe']});
  producer=child;
  let errors='';
  child.stdin.on('error',()=>{});
  child.stdout.on('data',unpack(buffer=>{if(producer===child) publish(buffer);}));
  const consume=scanEvents(event=>{
    if (producer!==child) return;
    if (event.type==='axis') axis(event);
    if (event.type==='hits') {report(event);status(`Sweep ${event.sweep} · ${event.hits.length} signals`,'running');}
    if (event.type==='status') status(event.message,'running');
    if (event.type==='done') completion=event.message;
    if (event.type==='error') errors=event.message;
  },line=>{errors=line;});
  child.stderr.on('data',consume);
  child.on('error',error=>{errors=error.message;});
  child.on('close',code=>{
    if(producer!==child) return;
    producer=null;
    status(code===0?completion:errors||`Scan process exited (${code})`,code===0?'idle':'error');
  });
}

const p95 = list => list.length ? [...list].sort((a,b)=>a-b)[Math.floor((list.length-1)*.95)] : null;
let finishing=false;
async function finish(ready) {
  if (finishing) return; finishing=true;
  const elapsed = t0 ? (Date.now()-t0)/1000 : 0;
  const report = {source:liveTest?'RTL-SDR':'demo', produced, drawn, signalFrames, dropped:mailbox?.dropped || 0,
    seconds:Number(elapsed.toFixed(2)), fps:elapsed?Number((drawn/elapsed).toFixed(1)):0,
    drawP95ms:p95(stats), mainToDrawP95ms:p95(ages)};
  console.log(JSON.stringify(report));
  await transaction(stop);
  app.exit(ready && signalFrames > 0 && drawn >= (bench ? 90 : 35) && report.drawP95ms < 12 ? 0 : 1);
}

function bind(channel, handler, enqueue=transaction) {
  ipcMain.handle(channel, (event,...args) => {
    const frame = event.senderFrame;
    if (window.isDestroyed() || event.sender!==window.webContents || frame?.url!==url || frame.parent) throw Error('Invalid IPC sender');
    const id = documentId;
    const isCurrent = () => id===documentId && event.senderFrame===frame && !frame.isDestroyed();
    return enqueue(() => {
      if (!isCurrent()) throw Error('Display disconnected');
      return handler({frame, isCurrent}, ...args);
    });
  });
}
app.whenReady().then(() => {
  protocol.handle('radio-desk', request => {
    const target=new URL(request.url);
    if (request.method!=='GET' || target.host!=='app' || !assets.has(target.pathname)) return new Response(null,{status:404});
    return net.fetch(pathToFileURL(join(__dirname,target.pathname.slice(1))).href);
  });
  const harness = /e2e-.*\.cjs$/.test(process.argv[1] || '');
  window=new BrowserWindow({width:1320,height:920,minWidth:860,minHeight:700,backgroundColor:'#08090a',
    title:'Radio Desk',webPreferences:{preload:join(__dirname,'preload.cjs'),contextIsolation:true,sandbox:true,nodeIntegration:false}});
  const label = harness ? 'Radio Desk · test harness' : 'Radio Desk';
  // Pin the window title so the document title cannot rename the app window.
  window.on('page-title-updated', event => { event.preventDefault(); window.setTitle(label); });
  window.setTitle(label);
  window.webContents.setWindowOpenHandler(() => ({action:'deny'}));
  window.webContents.on('will-navigate', event => event.preventDefault());
  const rendererGone = () => {
    documentId++;
    const previous = port;
    if (previous) void transaction(() => disconnect(previous));
  };
  window.webContents.on('did-navigate', rendererGone);
  window.webContents.on('render-process-gone', rendererGone);
  window.webContents.on('destroyed', rendererGone);
  bind('radio:connect', async ({frame, isCurrent}) => {
    await disconnect(port);
    if (!isCurrent()) throw Error('Display disconnected');
    const {port1: next, port2: remote} = new MessageChannelMain();
    port = next;
    mailbox = latestOnly(message => next.postMessage(message));
    next.once('close', () => { void transaction(() => disconnect(next)); });
    next.on('message', ({data}) => {
      if (port!==next || !isCurrent() || data?.type!=='ack') return;
      if (data.run===run) {
        drawn++;
        if (test) {
          t0??=Date.now(); stats.push(data.drawMs); ages.push(data.ageMs);
          if (data.signal) signalFrames++;
          if(Date.now()-t0>=5000) void finish(true);
        }
      }
      mailbox.ack();
    });
    try {
      next.start();
      frame.postMessage('radio:frames', null, [remote]);
    } catch (error) {
      remote.close();
      await disconnect(next);
      throw error;
    }
    if (test || process.argv.includes('--demo')) {
      await start({source:liveTest?'live':'demo',mhz:98.5,mode:'WFM',fps:30,audio:false}, isCurrent);
      if (test) setTimeout(() => void finish(false),22000).unref();
    }
  });
  bind('radio:start', ({isCurrent}, settings) => start(settings, isCurrent));
  bind('radio:scan', ({isCurrent},settings) => startScan(settings,isCurrent));
  const saved=savedChannels({python,home:process.env.RADIO_DESK_HOME || join(process.env.LOCALAPPDATA || join(app.getPath('home'),'AppData','Local'),'RadioDesk'),
    pick:async()=>{
      const result=await dialog.showSaveDialog(window,{title:'Export SDR++ bookmarks',defaultPath:'Radio Desk bookmarks.json',
        filters:[{name:'SDR++ bookmarks',extensions:['json']}]});
      return result.canceled?undefined:result.filePath;
    }});
  // Keep bookmark mutations in order without making Stop wait on a save dialog.
  let savedQueue=Promise.resolve();
  bind('radio:saved-channels',({isCurrent},request)=>saved(request,isCurrent),fn=>{
    const result=savedQueue.then(fn);
    savedQueue=result.catch(()=>{});
    return result;
  });
  // Nearby FM reads the local directory; run it outside the receiver queue so a
  // refresh can never delay Stop or tuning. One lookup at a time; the refresh
  // deadline allows the legacy provider downloads to finish.
  let fmActive=false;
  const runFM=promisify(execFile);
  bind('radio:nearby-fm',async(_sender,raw)=>{
    if(!raw || typeof raw!=='object' || Array.isArray(raw)) throw Error('Invalid station directory request.');
    const zip=raw.zip===''?undefined:raw.zip;
    if(Object.keys(raw).some(key=>!['zip','radius','refresh'].includes(key)) ||
       (raw.refresh!==true && raw.refresh!==false) ||
       (zip!==undefined && !(typeof zip==='string' && /^[0-9]{5}$/.test(zip))) ||
       (raw.radius!==undefined && !(typeof raw.radius==='number' && Number.isFinite(raw.radius) && raw.radius>=1 && raw.radius<=150)))
      throw Error('Invalid station directory request.');
    if(fmActive) throw Error('A station directory lookup is already running.');
    const args=['-u',join(__dirname,'fm_directory.py')];
    if(zip!==undefined) args.push('--zip',zip);
    if(raw.radius!==undefined) args.push('--radius',String(raw.radius));
    if(raw.refresh) args.push('--refresh');
    fmActive=true;
    try {
      const {stdout}=await runFM(python(),args,{timeout:raw.refresh?120000:8000,
        maxBuffer:8*1024*1024,encoding:'utf8',windowsHide:true});
      const reply=JSON.parse(stdout);
      if(!reply || typeof reply!=='object' || Array.isArray(reply) || reply.error) throw Error('directory');
      return reply;
    } catch {
      throw Error('Could not read the station directory. Check the Python setup.');
    } finally { fmActive=false; }
  },fn=>fn());
  bind('radio:audio-devices',async()=>JSON.parse((await runAudioCommand(['--audio-devices'])).stdout));
  bind('radio:audio-mix',(_sender,value)=>sendAudio({type:'audio',...validateMix(value)}));
  bind('radio:record',(_sender,enabled)=>{
    if(typeof enabled!=='boolean' || !sendAudio({type:'record',enabled})) throw Error('Start live playback before recording.');
  });
  bind('radio:speaker-test',async(_sender,value)=>{
    if(!value || !validDevice(value.device) || !Number.isFinite(value.volume) || value.volume<0 || value.volume>1) throw Error('Invalid speaker settings');
    await runAudioCommand(['--speaker-test',JSON.stringify({device:value.device,volume:value.volume})]);
  });
  bind('radio:recordings',async()=>{
    const home=process.env.RADIO_DESK_HOME || join(process.env.LOCALAPPDATA || join(app.getPath('home'),'AppData','Local'),'RadioDesk');
    const folder=join(home,'Scans','Recordings');
    await mkdir(folder,{recursive:true});
    const error=await shell.openPath(folder);if(error)throw Error(error);
  });
  bind('radio:radar',({isCurrent},raw)=>{
    const payload=validateRadar(raw);
    if(payload.source==='demo') {startStream('radar','aircraft_stream.py',payload,isCurrent);return {demo:true};}
    startStream('radar','aircraft_stream.py',payload,isCurrent);
    return {};
  });
  bind('radio:sensors',({isCurrent},raw)=>{
    const payload=validateSensors(raw);
    startStream('sensors','sensor_stream.py',payload,isCurrent);
    return {};
  });
  bind('radio:stop', stop);
  void window.loadURL(url);
});
app.on('before-quit', event => {
  if (quitting) return;
  event.preventDefault();
  void transaction(stop).finally(() => { quitting=true; app.quit(); });
});
app.on('window-all-closed', () => app.quit());
