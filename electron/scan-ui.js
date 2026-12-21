function installBandScanner(api, action, setFreeze, settings, tune) {
  const get=id=>document.getElementById(id);
  const {catalogue,validateScan}=globalThis.radioScanModel;
  const form=get('scan-tools'), category=get('category'), bands=get('band'), shortcuts=get('shortcuts');
  const rows=get('scan-results');
  const label=(hz)=>`${(hz/1e6).toFixed(6).replace(/0+$/,'').replace(/\.$/,'')} MHz`;
  function option(text,value) {return new Option(text,value);}
  function selected() {return catalogue.bands.find(item=>item.id===bands.value);}
  function description() {
    const band=selected();
    if (!band) return;
    const custom=band.id==='Custom';
    get('custom-range').hidden=!custom;
    for(const control of get('custom-range').querySelectorAll('input,select')) control.disabled=!custom;
    get('scan-description').textContent=custom?'Choose a frequency range and a demodulation mode.':
      `${label(band.start)} – ${label(band.stop)} · ${band.mode}. ${band.description}`;
    get('threshold').value=band.threshold;
    shortcuts.replaceChildren(option('Choose a shortcut…',''),...band.channels.map(([hz,name])=>option(`${label(hz)} · ${name}`,String(hz))));
    shortcuts.disabled=band.channels.length===0;
  }
  function filter() {
    const previous=bands.value;
    const choices=catalogue.bands.filter(band=>category.value==='All bands' || (band.id==='Custom'?'Custom':band.category)===category.value);
    bands.replaceChildren(...choices.map(band=>option(band.title,band.id)));
    if(choices.some(band=>band.id===previous)) bands.value=previous;
    description();
  }
  function render(event) {
    if(event?.type!=='hits') return;
    rows.replaceChildren();
    for (const hit of event.hits) {
      const row=rows.insertRow();
      const button=document.createElement('button');
      button.type='button';button.className='frequency';button.textContent=label(hit.hz);
      button.title='Tune and listen';button.addEventListener('click',()=>tune(hit.hz,hit.mode));
      row.insertCell().append(button);
      for(const text of [hit.mode,`+${hit.strength.toFixed(1)} dB`,hit.name||'—']) row.insertCell().textContent=text;
    }
    get('scan-summary').textContent=event.sweep?`Sweep ${event.sweep} · ${event.hits.length} signals`:'Waiting for sweep…';
  }
  category.replaceChildren(...catalogue.categories.map(name=>option(name,name)));
  category.addEventListener('change',filter);bands.addEventListener('change',description);
  shortcuts.addEventListener('change',()=>{
    if(shortcuts.value) tune(Number(shortcuts.value),selected().mode);
  });
  form.addEventListener('submit',event=>{
    event.preventDefault();
    const operation=event.submitter?.value||'scan';
    void action(()=>{
      const chosen=validateScan({...settings(),operation,band:bands.value,threshold:get('threshold').valueAsNumber,
        start:Math.round(get('scan-start').valueAsNumber*1e6),stop:Math.round(get('scan-stop').valueAsNumber*1e6),mode:get('scan-mode').value});
      setFreeze(false);render({type:'hits',hits:[],sweep:0});
      return api.scan(chosen);
    });
  });
  api.scanEvents(render);
  filter();bands.value='FM';description();
}
