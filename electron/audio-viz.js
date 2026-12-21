/* Audio graph and bounded waterfall raster, rendered inside the chart worker. */
function makeAudioViz() {
  const N=48,H=100;
  const ring=new OffscreenCanvas(N,H), texture=ring.getContext('2d',{alpha:false});
  const pixels=new ImageData(N,1);
  let head=0,filled=0,canvases=[],ctx=[],dpr=1,current=null,visible=false;
  function init(next) {canvases=next;ctx=next.map(c=>c.getContext('2d',{alpha:false}));}
  function draw() {
    if (!visible || !ctx.length) return;
    const c=ctx[0], w=canvases[0].width,h=canvases[0].height;
    c.fillStyle='#0c1626';c.fillRect(0,0,w,h);
    const left=39*dpr,right=w-13*dpr,top=7*dpr,bottom=h-22*dpr;
    if(right<=left || bottom<=top)return;
    c.font=`${10*dpr}px system-ui`;c.fillStyle='#a4b5cb';c.strokeStyle='#263750';c.lineWidth=dpr;
    [0,-24,-48,-72,-96].forEach((db,i)=>{
      const y=top+(bottom-top)*i/4;
      c.beginPath();c.moveTo(left,y);c.lineTo(right,y);c.stroke();
      c.textAlign='right';c.fillText(db,left-5*dpr,y+3*dpr);
    });
    const rate=current?.rate||24000;
    [80,250,1000,4000,8000].forEach(hz=>{
      const x=left+(right-left)*Math.log(hz/40)/Math.log(.45*rate/40);
      c.strokeStyle='#263750';c.beginPath();c.moveTo(x,top);c.lineTo(x,bottom);c.stroke();
      c.textAlign='center';c.fillText(hz>=1000?`${hz/1000}k`:hz,x,h-6*dpr);
    });
    if(current){
      c.strokeStyle='#75bbff';c.lineWidth=1.5*dpr;c.beginPath();
      current.columns.forEach((db,i)=>{const x=left+(right-left)*i/(N-1), y=bottom-(bottom-top)*(Math.max(-96,Math.min(0,db))+96)/96;
        if(i)c.lineTo(x,y);else c.moveTo(x,y);});c.stroke();
    }
    const c2=ctx[1],w2=canvases[1].width,h2=canvases[1].height;
    c2.fillStyle='#0c1626';c2.fillRect(0,0,w2,h2);c2.imageSmoothingEnabled=false;
    if(!filled)return;
    const x=39*dpr,width=w2-x-13*dpr;
    if(width<=0)return;
    if(filled<H){const y=h2*(1-filled/H);c2.drawImage(ring,0,0,N,filled,x,y,width,h2-y);}
    else{
      const split=h2*(H-head)/H;
      c2.drawImage(ring,0,head,N,H-head,x,0,width,split);
      if(head)c2.drawImage(ring,0,0,N,head,x,split,width,h2-split);
    }
  }
  function update(data) {
    current=data;
    if(!visible)return;
    for(let i=0;i<N;i++) {
      const level=Math.max(0,Math.min(1,(data.columns[i]+96)/72));
      pixels.data.set([9+246*level**2.5,21+234*level**.82,38+187*Math.sin(level*2.3),255],i*4);
    }
    texture.putImageData(pixels,0,head);head=(head+1)%H;filled=Math.min(H,filled+1);draw();
  }
  return {init,update,resize(sizes,scale){dpr=scale;sizes.forEach(([w,h],i)=>{canvases[i].width=w;canvases[i].height=h;});draw();},
    visibility(value){visible=value;draw();},reset(){head=filled=0;current=null;draw();}};
}
