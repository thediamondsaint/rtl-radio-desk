// Capture the real UI to a PNG for review and docs: `npm run shot -- monitor docs/assets/monitor.png`
const { app } = require('electron');
const fs = require('node:fs');
const path = require('node:path');

app.disableHardwareAcceleration();
const view = process.argv[2] || 'monitor';
const out = path.resolve(process.argv[3] || path.join(__dirname, 'shot.png'));
const profile = fs.mkdtempSync(path.join(app.getPath('temp'), 'radio-shot-'));
app.setPath('userData', profile);
app.on('quit', () => { try { fs.rmSync(profile, { recursive: true, force: true }); } catch {} });
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

app.once('browser-window-created', (_event, win) => {
  const exec = script => win.webContents.executeJavaScript(script);
  win.webContents.once('did-finish-load', async () => {
    try {
      await exec(`document.fonts.ready`);
      await sleep(500);
      if (view !== 'monitor') {
        await exec(`document.querySelector('#tab-button-${view}').click()`);
        await sleep(300);
      }
      if (view === 'radar' || view === 'sensors') {
        const button = view === 'radar' ? '#radar-run' : '#sensor-run';
        await exec(`document.querySelector('${button}').click()`);
        await sleep(4200);
      } else {
        await exec(`document.querySelector('#start').click()`);
        await sleep(3500);
      }
      const image = await win.webContents.capturePage();
      fs.mkdirSync(path.dirname(out), { recursive: true });
      fs.writeFileSync(out, image.toPNG());
      console.log(`captured ${view} -> ${out} (${image.getSize().width}x${image.getSize().height})`);
      app.quit();
    } catch (error) { console.error(error); app.exit(1); }
  });
});
require('./main.cjs');
