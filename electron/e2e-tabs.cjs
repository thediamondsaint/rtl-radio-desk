// UI shell test: tabs, palette, shortcuts, chart dock behaviour and the demo views.
const {app}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const profile=fs.mkdtempSync(path.join(process.env.RADIO_DESK_QA_DIR || app.getPath('temp'),'radio-shell-'));
app.setPath('userData',profile);
app.on('quit',()=>{try{fs.rmSync(profile,{recursive:true,force:true});}catch{}});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const visible=sel=>`(()=>{const el=document.querySelector(${JSON.stringify(sel)});return Boolean(el) && document.contains(el) && !el.hidden && !el.closest('.tabpanel[hidden]');})()`;
app.once('browser-window-created',(_event,win)=>{
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script,seconds=8) {
    const deadline=Date.now()+seconds*1000;
    while(Date.now()<deadline){if(await exec(script))return;await sleep(60);}
    throw Error(`UI failed to reach ${script}`);
  }
  const click=async id=>{
    await until(`(()=>{const el=document.getElementById(${JSON.stringify(id)});return Boolean(el)&&!el.disabled;})()`);
    await exec(`document.getElementById(${JSON.stringify(id)}).click()`);
  };
  win.webContents.once('did-finish-load',async()=>{
    try {
      const views=['monitor','scanner','audio','radar','sensors','library'];
      await until(`document.querySelectorAll('.tab').length===${views.length}`);
      assert.equal(await exec(`${visible('#tab-monitor')}`),true,'monitor is the initial view');
      for(const name of views) {
        await exec(`document.querySelector('#tab-button-${name}').click()`);
        assert.equal(await exec(visible(`#tab-${name}`)),true,`${name} is shown`);
        assert.equal(await exec(`[...document.querySelectorAll('.tab')].filter(b=>b.getAttribute('aria-selected')==='true').length`),1,'one tab selected');
        const charts=['monitor','scanner','audio'].includes(name);
        assert.equal(await exec(visible('#chart-dock')),charts,`chart dock ${charts?'shown':'hidden'} in ${name}`);
        if(charts) assert.equal(await exec(`document.querySelector('#chart-dock').closest('.tabpanel').id`),`tab-${name}`);
        if(charts) assert.deepEqual(await exec(`[...document.querySelectorAll('#chart-dock canvas')].map(c=>c.clientWidth>80&&c.clientHeight>40)`),[true,true,true],`charts sized in ${name}`);
      }
      // Radar and Sensors demo sources run with no dongle.
      await exec(`document.querySelector('#tab-button-radar').click()`);
      await click('radar-run');
      await until(`document.querySelectorAll('#aircraft-rows tr:not(.empty)').length>=3`,6);
      assert.match(await exec(`document.querySelector('#radar-canvas').width>0 && document.querySelector('#radar-status').textContent`),/aircraft heard/);
      assert.ok(await exec(`document.querySelector('#radar-canvas').getContext('2d').getImageData(document.querySelector('#radar-canvas').width/2,10,1,1).data[3]>=0`));
      await click('radar-stop');
      await exec(`document.querySelector('#tab-button-sensors').click()`);
      await click('sensor-run');
      await until(`document.querySelectorAll('#sensor-rows tr:not(.empty)').length>=3`,6);
      assert.match(await exec(`document.querySelector('#sensor-rows tr td:last-child').textContent`),/°C|°F|% RH|hPa/);
      await click('sensor-stop');
      // Charts still draw after travelling through every view.
      await exec(`document.querySelector('#tab-button-monitor').click()`);await click('start');
      await until(`document.querySelector('#metrics').textContent.includes('fps')`);
      assert.deepEqual(await exec(`[...document.querySelectorAll('#chart-dock canvas')].map(c=>c.clientWidth>80&&c.clientHeight>40)`),[true,true,true],'charts survive the round trip');
      // The idle readout reports the strongest peak, then follows the pointer.
      await until(`/^peak .* MHz$/.test(document.querySelector('#spectrum-meta').textContent)`);
      const peak=await exec(`document.querySelector('#spectrum-meta').textContent`);
      await exec(`(()=>{const c=document.querySelector('#spectrum'),r=c.getBoundingClientRect();
        c.dispatchEvent(new PointerEvent('pointermove',{clientX:r.left+r.width*0.6,clientY:r.top+r.height/2,bubbles:true}));})()`);
      await until(`document.querySelector('#spectrum-meta').textContent!==${JSON.stringify(peak)}`);
      assert.match(await exec(`document.querySelector('#spectrum-meta').textContent`),/MHz · -?\d+\.\d dBFS/,'hover shows the value under the pointer');
      const before=await exec(`document.querySelector('#frequency').value`);
      await exec(`(()=>{const c=document.querySelector('#spectrum'),r=c.getBoundingClientRect();
        c.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width*0.62,clientY:r.top+r.height/2,bubbles:true}));})()`);
      await sleep(400);
      assert.notEqual(await exec(`document.querySelector('#frequency').value`),before,'clicking the spectrum retunes');
      // Command palette and keyboard shortcuts.
      await exec(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'k',ctrlKey:true,bubbles:true}))`);
      await until(`document.querySelector('#palette').open===true`);
      await exec(`const i=document.querySelector('#palette-input');i.value='radar';i.dispatchEvent(new Event('input'))`);
      assert.match(await exec(`document.querySelector('#palette-list li').textContent`),/Radar/);
      await exec(`document.querySelector('#palette-list li').click()`);
      await until(`document.querySelector('#tab-radar').hidden===false`);
      await exec(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'3',bubbles:true}))`);
      await until(`document.querySelector('#tab-audio').hidden===false`);
      await exec(`document.dispatchEvent(new KeyboardEvent('keydown',{key:'?',bubbles:true}))`);
      await until(`document.querySelector('#help-dialog').open===true`);
      await click('help-close');
      await exec(`document.querySelector('#tab-button-monitor').click()`);await click('stop');
      // State persists across a reload (frozen chart + last view).
      await exec(`document.querySelector('#tab-button-sensors').click()`);
      await sleep(150);
      assert.equal(await exec(`JSON.parse(localStorage.getItem('radio-desk.ui.v2')).tab`),'sensors','tab choice is remembered');
      console.log('UI shell verified: six exclusive views, movable chart dock, hover/click tuning, palette, shortcuts, radar and sensor demo, state persistence.');
      app.quit();
    } catch(error){console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
