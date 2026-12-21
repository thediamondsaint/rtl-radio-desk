// Offline smoke test for Saved Channels: real Electron IPC, UI and Python files.
const {app,dialog,BrowserWindow}=require('electron');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const http=require('node:http');
const profile=fs.mkdtempSync(path.join(process.env.TMPDIR||app.getPath('temp'),'saved-channels-ui-'));
process.env.RADIO_DESK_HOME=profile;
app.setPath('userData',path.join(profile,'Chromium'));
const scans=path.join(profile,'Scans');
fs.mkdirSync(scans);
const file=path.join(scans,'Airband-bookmarks.json');
const exported=path.join(profile,'Export.json');
const original={bookmarks:{'Tower Café':{frequency:121500000,mode:2,bandwidth:10000}}};
fs.writeFileSync(file,JSON.stringify(original));
// Electron has no portable automated native dialog driver; substitute only its result.
dialog.showSaveDialog=async()=>({canceled:false,filePath:exported});
let server;
app.on('quit',()=>{server?.close();try{fs.rmSync(profile,{recursive:true,force:true});}catch{}});
const text=selector=>`document.querySelector(${JSON.stringify(selector)}).textContent`;
const click=selector=>`document.querySelector(${JSON.stringify(selector)}).click()`;

function helpers(win) {
  const exec=script=>win.webContents.executeJavaScript(script);
  async function until(script) {
    for (const deadline=Date.now()+8000;Date.now()<deadline;) {
      if (await exec(script)) return;
      await new Promise(resolve=>setTimeout(resolve,60));
    }
    throw Error(`UI failed to reach: ${script}`);
  }
  return {exec,until};
}

async function browserDemo() {
  // HTTP loopback gives the browser build its ordinary worker/security context.
  server=http.createServer((req,res)=>{
    const name=req.url.slice(1);
    if (!/^[a-z-]+\.(?:html|css|js)$/.test(name)) {res.writeHead(404).end();return;}
    const type=name.endsWith('.js')?'text/javascript':name.endsWith('.css')?'text/css':'text/html';
    fs.readFile(path.join(__dirname,name),(error,data)=>{
      if (error) {res.writeHead(404).end();return;}
      res.writeHead(200,{'Content-Type':type}).end(data);
    });
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const browser=new BrowserWindow({show:false,webPreferences:{sandbox:true,contextIsolation:true,nodeIntegration:false}});
  try {
    await browser.loadURL(`http://127.0.0.1:${server.address().port}/index.html`);
    const {exec,until}=helpers(browser);
    await exec(`document.querySelector('#tab-button-library').click()`);
    await until(`${text('#saved-results')}.includes('Demo')`);
    assert.ok(await exec(`typeof window.radio==='undefined' && document.querySelector('#save-favorite').hidden`));
    assert.ok(!(await exec(`${text('#saved-results')}.includes('Tower Café')`)));
    await exec(click('#saved-results [data-tune]'));
    await until(`${text('#status')}.includes('Synthetic demo')`);
  } finally {browser.destroy();}
}

app.once('browser-window-created',(_event,win)=>{
  const {exec,until}=helpers(win);
  win.webContents.once('did-finish-load',async()=>{
    try {
      await until(`document.querySelector('#saved-channels')!==null`);
      await exec(`document.querySelector('#tab-button-library').click()`);
      await until(`${text('#saved-results')}.includes('Tower Café')`);
      await exec(`const filter=document.querySelector('#saved-filter');filter.value='TOWER nfm';filter.dispatchEvent(new Event('input'));`);
      await until(`document.querySelectorAll('#saved-results tr').length===0`);
      await exec(`filter.value='121.5 AM airband';filter.dispatchEvent(new Event('input'));`);
      await until(`document.querySelectorAll('#saved-results tr').length===1`);
      await exec(click('#saved-results [data-tune]'));
      await until(`document.querySelector('#frequency').value==='121.5' && document.querySelector('#mode').value==='AM' && document.querySelector('#status').dataset.phase==='running'`);
      await exec(`filter.value='';filter.dispatchEvent(new Event('input'));${click('#save-favorite')}`);
      await until(`${text('#saved-results')}.includes('Favorites')`);
      assert.equal(JSON.parse(fs.readFileSync(path.join(scans,'Favorites-bookmarks.json'))).bookmarks['121.5 MHz AM'].mode,2);
      await exec(`${click('#saved-results [data-rename]')};document.querySelector('#saved-new-name').value='Tower Updated';${click('#saved-confirm')}`);
      await until(`${text('#saved-results')}.includes('Tower Updated')`);
      await exec(click('#saved-export'));
      await until(`${text('#saved-message')}.includes('Exported 2 bookmarks')`);
      assert.deepEqual(JSON.parse(fs.readFileSync(exported)).bookmarks['Tower Updated'],original.bookmarks['Tower Café']);
      await exec(`${click('#saved-results [data-delete]')};${click('#saved-cancel')}`);
      assert.ok(await exec(`${text('#saved-results')}.includes('Tower Updated')`));
      await exec(`${click('#saved-results [data-delete]')};${click('#saved-confirm')}`);
      await until(`${text('#saved-message')}.includes('Deleted')`);
      assert.deepEqual(JSON.parse(fs.readFileSync(file)),{bookmarks:{}});
      await assert.rejects(()=>exec(`window.radio.savedChannels({op:'export',path:'not-allowed.json'})`),/Invalid Saved Channels request/);
      await browserDemo();
      console.log('Saved Channels verified: desktop list/filter/tune/save/rename/delete/export, browser demo isolated from local files.');
      app.quit();
    } catch(error) {console.error(error);app.exit(1);}
  });
});
require('./main.cjs');
