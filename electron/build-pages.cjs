// GitHub Pages serves /docs; copy only static UI files, never the hardware bridge.
const { copyFileSync, readFileSync } = require('node:fs');
const { join } = require('node:path');
const assets = ['index.html','app.css','renderer.js','demo.js','charts.js','catalogue.js','scan-model.js','scan-ui.js','audio-model.js','audio-ui.js','audio-viz.js','saved-ui.js','fm-ui.js','radar-model.js','radar-ui.js','sensor-model.js','sensor-ui.js','palette.js'];
const check = process.argv.includes('--check');
for (const asset of assets) {
  const source = join(__dirname,asset), target = join(__dirname,'../docs',asset);
  if (!check) copyFileSync(source,target);
  else if (readFileSync(source,'utf8').replace(/\r\n/g,'\n') !== readFileSync(target,'utf8').replace(/\r\n/g,'\n')) {
    console.error(`${asset} is stale; run npm run pages in electron/`);
    process.exitCode = 1;
  }
}
if (!process.exitCode) console.log(`${assets.length} public UI files ${check?'in sync':'generated'}`);
