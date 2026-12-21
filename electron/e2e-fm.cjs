// Real Chromium DOM without shared renderer/IPC or real radio/profile/network data.
const {app,BrowserWindow}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
app.commandLine.appendSwitch('disable-background-networking');
const home=fs.mkdtempSync(path.resolve(process.env.RADIO_DESK_QA_DIR || app.getPath('temp'),'radio-fm-ui-'));
app.setPath('userData',home);
app.on('quit',()=>{try{fs.rmSync(home,{recursive:true,force:true});}catch{}});

app.whenReady().then(async()=>{
  const win=new BrowserWindow({show:false});
  const exec=script=>win.webContents.executeJavaScript(script);
  await win.loadURL('data:text/html,<section id="nearby-fm"></section>');
  await exec(`${fs.readFileSync(path.join(__dirname,'fm-ui.js'),'utf8')}\nvoid 0;`);
  await exec(`
    globalThis.requests=[];
    globalThis.tunes=[];
    globalThis.fmFixture={zip:'00001',radius:20,max_radius:150,cached:true,count:1,
      source_note:'Synthetic source',stations:[{frequency_hz:99100000,call:'<em>TEST-FM</em>',
      city:'Fixture, ZZ',format:'Fixture format',miles:6.91}]};
    globalThis.fmAPI={nearbyFM:async request=>{requests.push(request);return fmFixture;}};
    globalThis.tuneFixture=(...args)=>tunes.push(args);
    globalThis.installNearbyFM(fmAPI,tuneFixture);
  `);
  assert.deepEqual(await exec('requests'),[{refresh:false}]);
  assert.equal(await exec(`document.querySelector('#fm-zip').value`),'00001');
  assert.equal(await exec(`document.querySelector('#fm-radius').value`),'20');
  assert.match(await exec(`document.querySelector('#nearby-fm tbody').textContent`),/<em>TEST-FM<\/em>.*Fixture, ZZ.*6\.9/);
  assert.equal(await exec(`document.querySelector('#nearby-fm tbody em')===null`),true);
  assert.equal(await exec(`document.querySelector('#fm-status').textContent`),'1 licensed entry');
  assert.deepEqual(await exec('tunes'),[]);
  await exec(`document.querySelector('#nearby-fm tbody button').click()`);
  assert.deepEqual(await exec('tunes'),[[99100000,'WFM']]);
  await exec(`
    document.querySelector('#fm-zip').value='1234';
    document.querySelector('#nearby-fm button[type="submit"]').click();
    document.querySelector('#nearby-fm button[type="submit"] + button').click();
  `);
  assert.equal(await exec('requests.length'),1);
  await exec(`
    fmFixture={zip:'00002',radius:8.5,max_radius:150,cached:false,count:0,
      source_note:'Synthetic cache miss',stations:[]};
    document.querySelector('#fm-zip').value='00002';
    document.querySelector('#fm-radius').value='8.5';
    document.querySelector('#nearby-fm button[type="submit"]').click();
  `);
  assert.deepEqual(await exec('requests[1]'),{zip:'00002',radius:8.5,refresh:false});
  assert.equal(await exec(`document.querySelector('#nearby-fm tbody tr')===null`),true);
  assert.match(await exec(`document.querySelector('#fm-status').textContent`),/No saved station directory/);
  await exec(`document.querySelector('#nearby-fm button[type="submit"] + button').click()`);
  assert.deepEqual(await exec('requests[2]'),{zip:'00002',radius:8.5,refresh:true});
  console.log('Offline Nearby FM renderer verified: cached load, WFM tuning, validation, update and explicit refresh.');
  app.quit();
}).catch(error=>{console.error(error);app.exit(1);});
