// Offline Electron integration test: real renderer, worker, IPC and synthetic source.
const {app}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const root=process.env.RADIO_DESK_QA_DIR || app.getPath('temp');
const profile=fs.mkdtempSync(path.join(root,'radio-electron-ui-'));
app.setPath('userData',profile);
// Exercise the live IPC/CLI contract without ever opening a real tuner.
process.env.RTL_POWER_EXE=path.join(profile,'missing-rtl_power.exe');
app.on('quit',()=>{try{fs.rmSync(profile,{recursive:true,force:true});}catch{}});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
app.once('browser-window-created',(_event,win)=>{
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script) {
    const deadline=Date.now()+8000;
    while(Date.now()<deadline) {const value=await exec(script);if(value) return value;await sleep(60);}
    throw Error(`UI failed to reach: ${script}`);
  }
  win.webContents.once('did-finish-load',async()=>{
    try {
      await until(`document.querySelectorAll('#band option').length===40`);
      await exec(`document.querySelector('#tab-button-scanner').click();document.querySelector('[value=scan]').click()`);
      await until(`document.querySelector('#status').textContent==='Synthetic scan complete'`);
      assert.ok(await exec(`document.querySelectorAll('#scan-results tr').length>=2`));
      await exec(`document.querySelector('#scan-results .frequency').click()`);
      await until(`document.querySelector('#metrics').textContent.includes('fps')`);
      await exec(`document.querySelector('[value=sweep]').click()`);
      await until(`document.querySelector('#scan-summary').textContent.startsWith('Sweep 2')`);
      await exec(`document.querySelector('[value=hunt]').click()`);
      await until(`document.querySelector('#status').textContent.startsWith('Demo hunt')`);
      await exec(`document.querySelector('#stop').click()`);
      await until(`document.querySelector('#status').dataset.phase==='idle'`);
      await exec(`document.querySelector('#source').value='live';document.querySelector('[value=scan]').click()`);
      await until(`document.querySelector('#status').dataset.phase==='error'`);
      assert.match(await exec(`document.querySelector('#status').textContent`), /rtl_power\.exe was not found/);
      const count=await exec(`document.querySelectorAll('#band option').length`);
      console.log(`Offline Electron UI verified: ${count} bands, scan hits, tune, continuous sweep, smart hunt, stop, and live-backend error propagation.`);
      app.quit();
    } catch(error){console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
