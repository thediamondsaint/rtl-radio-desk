/* Command palette (Ctrl+K): keyboard-first access to every action and view. */
function installPalette({items}) {
  const $=id=>document.getElementById(id);
  const dialog=$('palette'), input=$('palette-input'), list=$('palette-list');
  let matches=[], active=0, opener=null;

  function score(item,query) {
    const haystack=`${item.title} ${item.hint??''} ${item.keywords??''}`.toLowerCase();
    if(!query) return 1;
    let index=0;
    for(const token of query.toLowerCase().split(/\s+/).filter(Boolean)) {
      const found=haystack.indexOf(token,0);
      if(found===-1) return 0;
      index+=found;
    }
    return 1000-index+haystack.indexOf(query.toLowerCase())>-1?1:0;
  }
  function render() {
    const query=input.value.trim();
    matches=items().map(item=>({item,rank:score(item,query)})).filter(entry=>entry.rank>0)
      .sort((a,b)=>b.rank-a.rank).slice(0,40).map(entry=>entry.item);
    if(!matches.length) {
      list.replaceChildren(Object.assign(document.createElement('li'),{textContent:'No matching command'}));
      list.firstElementChild.setAttribute('aria-selected','true');
      active=0; return;
    }
    active=Math.min(active,matches.length-1);
    const fragment=document.createDocumentFragment();
    matches.forEach((item,index)=>{
      const li=document.createElement('li');
      li.setAttribute('role','option'); li.setAttribute('aria-selected',String(index===active));
      li.innerHTML=`<span></span><small></small>`;
      li.firstElementChild.textContent=item.title;
      li.lastElementChild.textContent=item.hint??item.group??'';
      li.addEventListener('mouseenter',()=>{active=index;highlight();});
      li.addEventListener('click',()=>run(item));
      fragment.append(li);
    });
    list.replaceChildren(fragment);
  }
  function highlight() {
    [...list.children].forEach((li,index)=>li.setAttribute('aria-selected',String(index===active)));
    const current=list.children[active];
    if(current) current.scrollIntoView({block:'nearest'});
  }
  function open(trigger) {
    opener=trigger??document.activeElement;
    dialog.showModal(); input.value=''; active=0; render(); input.focus();
  }
  function close() {dialog.close();opener?.focus?.();}
  function run(item) {
    close();
    try {item.run();} catch(error) {console.error(error);}
  }
  input.addEventListener('input',()=>{active=0;render();});
  input.addEventListener('keydown',event=>{
    if(event.key==='ArrowDown'||event.key==='ArrowUp') {
      event.preventDefault();
      if(!matches.length) return;
      active=(active+(event.key==='ArrowDown'?1:-1)+matches.length)%matches.length;
      highlight();
    } else if(event.key==='Enter') {
      event.preventDefault();
      if(matches[active]) run(matches[active]);
    } else if(event.key==='Escape') {event.preventDefault();close();}
  });
  dialog.addEventListener('keydown',event=>{if(event.key==='Escape') close();});
  dialog.addEventListener('cancel',event=>{event.preventDefault();close();});
  return {open,close,toggle:()=>dialog.open?close():open(),get isOpen(){return dialog.open;}};
}
