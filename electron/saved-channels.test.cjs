const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises');
const path=require('node:path');
const os=require('node:os');
const {service}=require('./saved-channels.cjs');

async function fixture(t, pick) {
  const home=await fs.mkdtemp(path.join(process.env.TMPDIR||os.tmpdir(),'radio-saved-'));
  t.after(()=>fs.rm(home,{recursive:true,force:true}));
  const scans=path.join(home,'Scans');
  await fs.mkdir(scans);
  const source=path.join(scans,'Favorites-bookmarks.json');
  const text='{"bookmarks":{"Tower Café":{"frequency":121500000,"mode":2,"bandwidth":10000}}}';
  await fs.writeFile(source,text);
  const handle=service({python:()=>process.env.RADIO_DESK_PYTHON||'python',home,pick:()=>pick(home,source)});
  return {handle,home,source,text};
}
const current=()=>true;

test('saved IPC rejects renderer paths, unknown fields and invalid tuning before showing a dialog',async t=>{
  const {handle}=await fixture(t,()=>{throw Error('unexpected dialog');});
  for (const request of [null, [], {op:'export',path:'Evil.json'}, {op:'list',path:'x'},
    {op:'delete',list:'../Outside',name:'Tower'}, {op:'rename',list:'Favorites',name:'Tower',newName:' '},
    {op:'save',hz:Infinity,mode:'AM'}, {op:'save',hz:121500000,mode:'-u'}]) {
    await assert.rejects(()=>handle(request,current),/Invalid Saved Channels request/);
  }
});

test('native export writes only the selected JSON and returns a count, not a path',async t=>{
  const {handle,home,source,text}=await fixture(t,home=>path.join(home,'Radio Desk bookmarks.json'));
  assert.deepEqual(await handle({op:'list'},current),[{list:'Favorites',name:'Tower Café',hz:121500000,mode:'AM'}]);
  assert.deepEqual(await handle({op:'export'},current),{count:1});
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(home,'Radio Desk bookmarks.json'),'utf8')),JSON.parse(text));
  assert.equal(await fs.readFile(source,'utf8'),text);
});

test('export cannot overwrite scan files even through a linked folder',async t=>{
  const {handle,home,source,text}=await fixture(t,home=>path.join(home,'alias','Favorites-bookmarks.json'));
  await fs.symlink(path.join(home,'Scans'),path.join(home,'alias'),'junction');
  await assert.rejects(()=>handle({op:'export'},current),/outside the Scans folder/);
  assert.equal(await fs.readFile(source,'utf8'),text);
});

test('export cancel and stale renderer do not write',async t=>{
  const {handle,home}=await fixture(t,(home)=>path.join(home,'must-not-exist.json'));
  await assert.rejects(()=>handle({op:'export'},()=>false),/Display disconnected/);
  await assert.rejects(()=>fs.stat(path.join(home,'must-not-exist.json')), {code:'ENOENT'});
  const canceled=await fixture(t,()=>undefined);
  assert.deepEqual(await canceled.handle({op:'export'},current),{canceled:true});
});
