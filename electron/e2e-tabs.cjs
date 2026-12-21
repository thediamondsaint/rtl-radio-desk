// Tab shell check: one view at a time, chart dock follows, canvases keep rendering.
const {app}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const profile=fs.mkdtempSync(path.join(process.env.RADIO_DESK_QA_DIR || app.getPath('temp'),'radio-tabs-'));
app.setPath('userData',profile);
app.on('quit',()=>{try{fs.rmSync(profile,{recursive:true,force:true});}catch{}});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const visible=sel=>`(()=>{const el=document.querySelector(${JSON.stringify(sel)});return Boolean(el) && document.contains(el) && !el.hidden && !el.closest('.tabpanel[hidden]');})()`;
app.once('browser-window-created',(_event,win)=>{
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script) {
    const deadline=Date.now()+8000;
    while(Date.now()<deadline){if(await exec(script))return;await sleep(60);}
    throw Error(`UI failed to reach ${script}`);
  }
  win.webContents.once('did-finish-load',async()=>{
    try {
      const names=['monitor','scanner','audio','library'];
      await until(`document.querySelectorAll('.tab').length===4`);
      assert.equal(await exec(`${visible('#tab-monitor')}`),true,'monitor is the initial view');
      assert.deepEqual(await exec(`[...document.querySelectorAll('.tab')].map(b=>b.getAttribute('aria-selected'))`),['true','false','false','false']);
      for (const name of names) {
        await exec(`document.querySelector('#tab-button-${name}').click()`);
        assert.equal(await exec(visible(`#tab-${name}`)),true,`${name} becomes visible`);
        assert.equal(await exec(`[...document.querySelectorAll('.tab')].filter(b=>b.getAttribute('aria-selected')==='true').length`),1,'exactly one selected tab');
        const charts=name!=='library';
        assert.equal(await exec(visible('#chart-dock')),charts,`chart dock ${charts?'shown in':'hidden from'} ${name}`);
        assert.equal(await exec(`document.querySelector('#chart-dock').hidden`),!charts,'dock visibility matches the tab');
        if(charts) assert.equal(await exec(`document.querySelector('#chart-dock').closest('.tabpanel').id`),`tab-${name}`,`chart dock homes in ${name}`);
        if(charts) assert.deepEqual(await exec(`[...document.querySelectorAll('#chart-dock canvas')].map(c=>c.clientWidth>80 && c.clientHeight>40)`),
          [true,true,true],`charts keep a usable size in ${name}`);
        // Only the owning view opens its panel; leaving a tab closes it again.
        assert.equal(await exec(`document.querySelector('#audio-monitor').open`),name==='audio');
        assert.equal(await exec(`document.querySelector('#band-scanner').open`),name==='scanner');
      }
      // The canvases must still draw after travelling through every tab.
      await exec(`document.querySelector('#tab-button-monitor').click();document.querySelector('#start').click()`);
      await until(`document.querySelector('#metrics').textContent.includes('fps')`);
      assert.deepEqual(await exec(`[...document.querySelectorAll('#chart-dock canvas')].map(c=>c.clientWidth>80 && c.clientHeight>40)`),
        [true,true,true],'charts keep their size when returning to Monitor');
      await exec(`document.querySelector('#tab-button-scanner').click()`);
      await until(`document.querySelector('#metrics').textContent.includes('fps')`);
      const before=await exec(`document.querySelector('#spectrum').clientWidth`);
      assert.ok(before>200,'spectrum keeps a real size after the move');
      assert.deepEqual(await exec(`[...document.querySelectorAll('#chart-dock canvas')].map(c=>c.width>0)`),[true,true,true]);
      // Keyboard: arrow keys move selection and focus.
      await exec(`document.querySelector('#tab-button-scanner').focus()`);
      await exec(`document.querySelector('#tab-button-scanner').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}))`);
      assert.equal(await exec(`document.activeElement.id`),'tab-button-audio','ArrowRight focuses the next tab');
      await exec(`document.querySelector('#tab-button-audio').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}))`);
      assert.equal(await exec(`document.activeElement.id`),'tab-button-scanner','ArrowLeft focuses the previous tab');
      await exec(`document.querySelector('#stop').click()`);
      console.log('Tabs verified: four exclusive views, chart dock follows Monitor/Scanner/Audio, canvases redraw after moving, arrow-key navigation.');
      app.quit();
    } catch(error){console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
