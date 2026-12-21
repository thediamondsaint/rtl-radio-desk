// Shared UI: desktop calls the scoped bookmark service; hosted mode has sample rows only.
function installSavedChannels(request,tune,current) {
  const get=id=>document.getElementById(id);
  const panel=get('saved-channels'), filter=get('saved-filter'), rows=get('saved-results');
  const status=get('saved-message'), summary=get('saved-summary'), dialog=get('saved-dialog');
  const save=get('save-favorite'), exportAll=get('saved-export'), input=get('saved-new-name');
  const confirm=get('saved-confirm'), cancel=get('saved-cancel');
  const sample=[
    {list:'Demo',name:'FM broadcast',hz:98500000,mode:'WFM'},
    {list:'Demo',name:'Airband AM',hz:121500000,mode:'AM'},
    {list:'Demo',name:'Narrowband voice',hz:446000000,mode:'NFM'},
  ];
  let entries=request?[]:sample, busy=false, edit;
  save.hidden=exportAll.hidden=get('saved-actions-heading').hidden=!request;
  if (!request) status.textContent='Demo channels only. Manage local bookmarks in the desktop app.';

  function button(label,action,fn,entry) {
    const result=document.createElement('button');
    result.type='button'; result.textContent=label; result.dataset[action]='';
    result.setAttribute('aria-label',`${action==='tune'?'Tune to':label} ${entry.name} · ${entry.list}`);
    result.addEventListener('click',fn);
    return result;
  }

  function render() {
    const tokens=filter.value.toLowerCase().trim().split(/\s+/u).filter(Boolean);
    const content=document.createDocumentFragment();
    let count=0;
    for (const entry of entries) {
      const mhz=String(entry.hz/1e6), fields=[mhz,entry.mode,entry.name,entry.list];
      const search=fields.join(' ').toLowerCase();
      if (!tokens.every(token=>search.includes(token))) continue;
      const row=document.createElement('tr');
      const knob=button(mhz,'tune',()=>void tune(entry.hz,entry.mode),entry);
      knob.className='frequency';
      if (entry.hz<500000) {knob.disabled=true;knob.title='Below the 0.5 MHz receiver minimum';}
      row.insertCell().append(knob);
      for (const field of fields.slice(1)) row.insertCell().textContent=field;
      if (request) row.insertCell().append(
        button('Rename','rename',()=>openEdit('rename',entry),entry),
        button('Delete','delete',()=>openEdit('delete',entry),entry));
      content.append(row); count++;
    }
    rows.replaceChildren(content);
    summary.textContent=!entries.length?'No saved channels':`${count} of ${entries.length} ${request?'saved':'demo'} channels`;
  }

  async function work(task) {
    if (busy) return;
    busy=true; save.disabled=exportAll.disabled=true;
    try {await task();}
    catch(error) {status.textContent=error.message.replace(/^Error invoking remote method '[^']+': Error: /,'');}
    finally {busy=false;save.disabled=exportAll.disabled=false;}
  }

  async function refresh() {
    entries=await request({op:'list'});
    render();
  }

  function openEdit(op,entry) {
    if (busy) return;
    edit={op,list:entry.list,name:entry.name};
    const rename=op==='rename';
    get('saved-dialog-title').textContent=rename?'Rename bookmark':'Delete bookmark';
    get('saved-dialog-description').textContent=`“${entry.name}” from ${entry.list}`;
    get('saved-name-label').hidden=!rename;
    input.required=rename;
    input.value=rename?entry.name:'';
    confirm.textContent=rename?'Rename':'Delete';
    dialog.showModal();
    if (rename) {input.focus();input.select();} else cancel.focus();
  }

  get('saved-edit-form').addEventListener('submit',event=>{
    if (event.submitter===cancel) return;
    event.preventDefault();
    const payload=edit.op==='rename'?{...edit,newName:input.value.trim()}:edit;
    if (payload.newName==='') {input.value='';input.reportValidity();return;}
    dialog.close();
    void work(async()=>{
      await request(payload);
      await refresh();
      status.textContent=payload.op==='rename'?`Renamed to “${payload.newName}”.`:`Deleted “${payload.name}”.`;
    });
  });
  filter.addEventListener('input',render);
  let loaded=false;
  function show() {
    if (loaded || !request) return;
    loaded=true;
    void work(async()=>{status.textContent='Loading saved channels…';await refresh();status.textContent='';});
  }
  save.addEventListener('click',()=>void work(async()=>{
    const value=current();
    if (!Number.isInteger(value.hz) || value.hz<500000 || value.hz>1766000000) {
      status.textContent='Enter a frequency from 0.5 to 1766 MHz.';return;
    }
    await request({op:'save',...value});
    await refresh();
    status.textContent=`Saved ${value.hz/1e6} MHz ${value.mode} to Favorites.`;
  }));
  exportAll.addEventListener('click',()=>void work(async()=>{
    const {count,canceled}=await request({op:'export'});
    if (!canceled) status.textContent=count?`Exported ${count} bookmark${count===1?'':'s'}.`:'No bookmarks to export.';
  }));
  if (!request) render();
  return {show,refresh,render};
}
