// Hardware-free Chromium audio monitor smoke test. Never plays a test tone.
const {app}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const profile=fs.mkdtempSync(path.join(process.env.RADIO_DESK_QA_DIR || app.getPath('temp'),'radio-audio-ui-'));
app.setPath('userData',profile);
app.on('quit',()=>{try{fs.rmSync(profile,{recursive:true,force:true});}catch{}});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
app.once('browser-window-created',(_event,win)=>{
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script) {
    const deadline=Date.now()+7000;
    while(Date.now()<deadline){const value=await exec(script);if(value)return value;await sleep(65);}
    throw Error(`UI failed to reach ${script}`);
  }
  win.webContents.once('did-finish-load',async()=>{
    try {
      await until(`document.querySelectorAll('#eq-sliders input').length===8`);
      const devices=await exec(`window.radio.audioDevices()`);
      assert.ok(devices.devices.length>=1 && devices.presets.length===6,'Windows devices and EQ constants cross the real IPC bridge');
      await exec(`document.querySelector('#tab-button-audio').click();document.querySelector('#start').click()`);
      await until(`document.querySelector('#input-meter').value>-50`);
      await until(`document.querySelector('#output-meter').value>-65`);
      const original=await exec(`document.querySelector('#eq-response polyline').getAttribute('points')`);
      await exec(`{const select=document.querySelector('#eq-preset');select.value='Voice clarity';select.dispatchEvent(new Event('change'));}`);
      assert.notEqual(await exec(`document.querySelector('#eq-response polyline').getAttribute('points')`),original);
      await exec(`{const slider=document.querySelector('#eq-sliders input');slider.value='9';slider.dispatchEvent(new Event('input'));}`);
      assert.equal(await exec(`document.querySelector('#eq-preset').value`),'Custom');
      await exec(`document.querySelector('#mute-audio').click()`);
      await until(`document.querySelector('#output-meter').value===-96 && document.querySelector('#input-meter').value>-50`);
      await exec(`document.querySelector('#mute-audio').click()`);
      await until(`document.querySelector('#output-meter').value>-65`);
      await exec(`document.querySelector('#reset-eq').click()`);
      assert.equal(await exec(`document.querySelector('#eq-preset').value`),'Flat');
      assert.ok(await exec(`document.querySelector('#record-audio').disabled`),'Demo must not record');
      await exec(`document.querySelector('#stop').click()`);
      await until(`document.querySelector('#input-meter').value===-96`);
      console.log('Electron audio demo verified: PCM meters, EQ presets/response, custom sliders, mute/unmute, reset and idle.');
      app.quit();
    } catch(error){console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
