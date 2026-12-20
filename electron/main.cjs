const { app, BrowserWindow, ipcMain, MessageChannelMain, protocol, net } = require('electron');
const { spawn } = require('node:child_process');
const { join } = require('node:path');
const { pathToFileURL } = require('node:url');
const { unpack, latestOnly, validate } = require('./frame-pipe.cjs');
const demoFrame = require('./demo.js');

const url = 'radio-desk://app/index.html';
const assets = new Set(['/index.html','/renderer.js','/charts.js','/demo.js','/app.css']);
protocol.registerSchemesAsPrivileged([{scheme:'radio-desk', privileges:{standard:true, secure:true, supportFetchAPI:true}}]);
const bench = process.argv.includes('--bench');
const liveTest = process.argv.includes('--live-test');
const test = bench || liveTest;
let window, port, mailbox, producer, interval, quitting = false;
let documentId = 0;
let produced = 0, drawn = 0, signalFrames = 0, t0, stats = [], ages = [], run = 0, chain = Promise.resolve();

const status = (message, phase) => { if (window && !window.isDestroyed()) window.webContents.send('radio:status', {message, phase}); };
const transaction = fn => { const value = chain.then(fn); chain = value.catch(() => {}); return value; };

async function stop() {
  const child = producer;
  producer = null;
  clearInterval(interval); interval = null;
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
  if (!port) throw Error('Display not connected');
  await stop();
  if (!isCurrent()) throw Error('Display disconnected');
  const id=++run;
  produced=drawn=signalFrames=0; t0=undefined; stats=[]; ages=[];
  mailbox.reset();
  const span = settings.mode === 'WFM' ? 256 : 240;
  port.postMessage({type:'reset', run:id, hz:settings.hz, span});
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
    const child = spawn(process.env.RADIO_DESK_PYTHON || 'python', ['-u',join(__dirname,'radio_bridge.py'),
      String(settings.hz),settings.mode,String(settings.fps),settings.audio?'1':'0'], {windowsHide:true, stdio:['pipe','pipe','pipe']});
    producer=child;
    let errors='';
    child.stdin.on('error', () => {});
    child.stderr.on('data', data => { errors=(errors+data.toString()).slice(-2048); });
    child.stdout.on('data', unpack(buffer => { if (producer===child) publish(buffer); }));
    child.on('error', error => { if (producer===child) { status(error.message,'error'); if(test) finish(false); } });
    child.on('close', code => {
      if (producer===child) {
        producer=null;
        const message=errors.trim() || `Radio process exited (${code})`;
        console.error(message); status(message,'error'); if(test) finish(false);
      }
    });
  }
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

function bind(channel, handler) {
  ipcMain.handle(channel, (event,...args) => {
    const frame = event.senderFrame;
    if (window.isDestroyed() || event.sender!==window.webContents || frame?.url!==url || frame.parent) throw Error('Invalid IPC sender');
    const id = documentId;
    const isCurrent = () => id===documentId && event.senderFrame===frame && !frame.isDestroyed();
    return transaction(() => {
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
  window=new BrowserWindow({width:1320,height:920,minWidth:860,minHeight:700,backgroundColor:'#0b1220',
    title:'Radio Desk · Electron',webPreferences:{preload:join(__dirname,'preload.cjs'),contextIsolation:true,sandbox:true,nodeIntegration:false}});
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
  bind('radio:stop', stop);
  void window.loadURL(url);
});
app.on('before-quit', event => {
  if (quitting) return;
  event.preventDefault();
  void transaction(stop).finally(() => { quitting=true; app.quit(); });
});
app.on('window-all-closed', () => app.quit());
