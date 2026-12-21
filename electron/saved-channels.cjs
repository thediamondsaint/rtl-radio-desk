const {execFile}=require('node:child_process');
const {promisify}=require('node:util');
const {lstat,mkdtemp,realpath,rename,rm,writeFile}=require('node:fs/promises');
const {basename,dirname,extname,isAbsolute,join,relative,sep}=require('node:path');
const runPython=promisify(execFile);
const sidecar=join(__dirname,'saved_channels.py');
const modes=new Set(['NFM','WFM','AM','USB','CW','LSB']);

function validate(value) {
  const invalid=()=>{throw Error('Invalid Saved Channels request.');};
  if (!value || typeof value!=='object' || Array.isArray(value)) invalid();
  const has=(...keys)=>Object.keys(value).length===keys.length+1 && keys.every(key=>Object.hasOwn(value,key));
  const text=(s,max)=>typeof s==='string' && s.length<=max;
  const {op,hz,mode,list,name,newName}=value;
  if ((op==='list' || op==='export') && has()) return {op};
  if (op==='save' && has('hz','mode') && Number.isInteger(hz) && hz>=500000 && hz<=1766000000 && modes.has(mode)) return {op,hz,mode};
  if (!text(list,240) || !list || /[<>:"/\\|?*\u0000-\u001f]/u.test(list) || !text(name,1024)) invalid();
  if (op==='delete' && has('list','name')) return {op,list,name};
  if (op==='rename' && has('list','name','newName') && text(newName,1024) && newName.trim()) return {op,list,name,newName:newName.trim()};
  invalid();
}

async function canonical(path) {
  try { return await realpath(path); }
  catch(error) { if (error.code!=='ENOENT') throw error; return path; }
}

async function writeExport(path, scans, data) {
  if (!isAbsolute(path) || basename(path).includes(':') || extname(path).toLowerCase()!=='.json') {
    throw Error('Choose a destination with a .json extension.');
  }
  const folder=await realpath(dirname(path));
  const target=join(folder,basename(path));
  const rel=relative(await canonical(scans),folder);
  if (!rel || (rel!=='..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel))) {
    throw Error('Choose a destination outside the Scans folder.');
  }
  const existing=await lstat(target).catch(error=>{if(error.code!=='ENOENT') throw error;});
  if (existing && !existing.isFile()) throw Error('Choose a regular JSON file.');
  const temporary=await mkdtemp(join(folder,'.radio-desk-export-'));
  try {
    const staging=join(temporary,'bookmarks.json');
    await writeFile(staging,JSON.stringify(data,null,4)+'\n',{flag:'wx'});
    await rename(staging,target);
  } finally {
    await rm(temporary,{recursive:true,force:true}).catch(()=>{});
  }
}

function service({python,home,pick}) {
  return async (raw,isCurrent)=>{
    const request=validate(raw);
    if (!isCurrent()) throw Error('Display disconnected');
    let reply;
    try {
      const {stdout}=await runPython(python(),['-u',sidecar,JSON.stringify(request)],{
        timeout:8000,maxBuffer:16*1024*1024,windowsHide:true,env:{...process.env,RADIO_DESK_HOME:home},
      });
      reply=JSON.parse(stdout);
    } catch {
      throw Error('Could not run the Saved Channels service. Check the Python setup.');
    }
    if (reply.error) throw Error(reply.error);
    if (request.op!=='export') return reply.result;
    const count=Object.keys(reply.result.bookmarks).length;
    if (!count) return {count};
    if (!isCurrent()) throw Error('Display disconnected');
    let path;
    try { path=await pick(); }
    catch { throw Error('Could not open the export dialog.'); }
    if (!path) return {canceled:true};
    if (!isCurrent()) throw Error('Display disconnected');
    try { await writeExport(path,join(home,'Scans'),reply.result); }
    catch(error) {
      if (error.code) throw Error('Could not write the bookmarks export.');
      throw error;
    }
    return {count};
  };
}

module.exports={service};
