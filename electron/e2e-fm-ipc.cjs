// Nearby FM over the real IPC bridge with a synthetic profile/cache; no network, no tuner.
const {app}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const home=fs.mkdtempSync(path.join(process.env.TMPDIR||app.getPath('temp'),'radio-fm-ipc-'));
process.env.RADIO_DESK_HOME=home;
app.setPath('userData',path.join(home,'Chromium'));
const CATALOG={zip:'00001',center:[30, -85],source_note:'Sources: synthetic fixture',
  stations:[{frequency_hz:99100000,call:'WTTT',city:'Fixture, ZZ',format:'Fixture format',latitude:30.1,longitude:-85},
            {frequency_hz:101500000,call:'WFFF',city:'Far, ZZ',format:'',latitude:33,longitude:-85}]};
fs.writeFileSync(path.join(home,'fm-directory.json'),JSON.stringify(CATALOG));
fs.writeFileSync(path.join(home,'profile.json'),JSON.stringify({zip:'00001',radius:60}));
app.on('quit',()=>{try{fs.rmSync(home,{recursive:true,force:true});}catch{}});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
app.once('browser-window-created',(_event,win)=>{
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script) {
    const deadline=Date.now()+9000;
    while(Date.now()<deadline){if(await exec(script))return;await sleep(60);}
    throw Error(`UI failed to reach ${script}`);
  }
  win.webContents.once('did-finish-load',async()=>{
    try {
      await until(`document.querySelector('#nearby-fm-panel')!==null`);
      await until(`document.querySelector('#nearby-fm tbody tr')!==null`);
      assert.equal(await exec(`document.querySelector('#fm-zip').value`),'00001');
      assert.equal(await exec(`document.querySelectorAll('#nearby-fm tbody tr').length`),1,'far station is outside 60 mi');
      assert.match(await exec(`document.querySelector('#nearby-fm tbody').textContent`),/WTTT.*Fixture format.*Fixture, ZZ/);
      assert.equal(await exec(`document.querySelector('#fm-status').textContent`),'1 licensed entry');
      await exec(`document.querySelector('#nearby-fm tbody button').click()`);
      await until(`document.querySelector('#frequency').value==='99.1' && document.querySelector('#mode').value==='WFM'`);
      await exec(`{const zip=document.querySelector('#fm-zip');zip.value='00002';document.querySelector('#nearby-fm button[type=submit]').click();}`);
      await until(`document.querySelector('#fm-status').textContent.startsWith('No saved station directory')`);
      assert.ok(await exec(`window.radio.nearbyFM({zip:'1234',refresh:false}).then(()=>false,error=>/Invalid station directory/.test(error.message))`));
      assert.ok(await exec(`window.radio.nearbyFM({zip:'00001',refresh:false,extra:1}).then(()=>false,error=>/Invalid station directory/.test(error.message))`));
      console.log('Nearby FM verified over real IPC: profile default, cache rows, WFM tune, cache miss, and request validation.');
      app.quit();
    } catch(error){console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
