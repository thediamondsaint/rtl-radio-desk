/* Nearby FM panel. The host owns IPC and receiver tuning. */
globalThis.installNearbyFM = function installNearbyFM(api, tune) {
  const panel = document.getElementById('nearby-fm');
  if (!panel) return;
  const make = (tag, properties = {}) => Object.assign(document.createElement(tag), properties);
  const status = make('p', {id:'fm-status'});
  status.setAttribute('role','status');
  panel.replaceChildren(make('h2', {textContent:'Nearby FM'}), status);
  if (typeof api?.nearbyFM !== 'function') {
    status.textContent = 'The local station directory is available in the desktop app.';
    return;
  }

  const form = make('form');
  const zip = make('input', {id:'fm-zip', type:'text', inputMode:'numeric', pattern:'[0-9]{5}',
    maxLength:5, size:6, required:true, autocomplete:'off', title:'Five-digit US ZIP code'});
  const radius = make('input', {id:'fm-radius', type:'number', min:'1', max:'150', step:'any', value:'60', required:true});
  const update = make('button', {type:'submit', textContent:'Update'});
  const refresh = make('button', {type:'button', textContent:'Refresh directory'});
  const label = (input, text) => make('label', {htmlFor:input.id, textContent:text});
  form.append(label(zip,'US ZIP code '), zip, ' ', label(radius,'Search radius (mi) '), radius, ' ', update, ' ', refresh);

  const scroll = make('div', {className:'hit-scroll'});
  scroll.style.maxHeight = '16rem';
  const table = make('table');
  const header = table.createTHead().insertRow();
  for (const name of ['Frequency','Call sign','Format','Community of license','Miles']) {
    header.append(make('th', {scope:'col', textContent:name}));
  }
  const body = table.createTBody();
  const note = make('p');
  scroll.append(table);
  panel.insertBefore(form, status);
  panel.append(scroll, note);

  const controls = [zip, radius, update, refresh];
  let busy = false;
  async function load(request, initial = false) {
    if (busy) return;
    busy = true;
    for (const control of controls) control.disabled = true;
    status.textContent = request.refresh ? 'Refreshing station directory…' : 'Reading saved station directory…';
    body.replaceChildren();
    note.textContent = '';
    try {
      const result = await api.nearbyFM(request);
      zip.value = result.zip;
      radius.value = result.radius;
      radius.max = result.max_radius;
      const count = result.count;
      status.textContent = result.cached
        ? `${count} licensed ${count === 1 ? 'entry' : 'entries'}${count > result.stations.length ? ` · showing nearest ${result.stations.length}` : ''}`
        : 'No saved station directory for this ZIP.';
      note.textContent = result.source_note;
      for (const station of result.stations) {
        const row = body.insertRow();
        const hz = station.frequency_hz;
        const button = make('button', {type:'button', className:'frequency', textContent:`${(hz / 1e6).toFixed(1)} MHz`});
        button.setAttribute('aria-label', `Tune ${station.call} at ${button.textContent}`);
        button.addEventListener('click', () => tune(hz, 'WFM'));
        row.insertCell().append(button);
        for (const value of [station.call, station.format || '—', station.city, station.miles.toFixed(1)]) {
          row.insertCell().textContent = value;
        }
      }
    } catch {
      status.textContent = initial ? 'Enter a ZIP code to look for a saved station directory.' : 'Could not load the station directory.';
    } finally {
      for (const control of controls) control.disabled = false;
      busy = false;
    }
  }

  const lookup = refresh => void load({zip:zip.value, radius:radius.valueAsNumber, refresh});
  form.addEventListener('submit', event => { event.preventDefault(); lookup(false); });
  refresh.addEventListener('click', () => { if (form.reportValidity()) lookup(true); });
  void load({refresh:false}, true);
};
