/* Audio settings and synthetic PCM analysis; shared by the UI, worker and main process. */
(function () {
  const centers=[63,125,250,500,1000,2000,4000,8000];
  const flat=()=>Array(8).fill(0);
  const defaults={device:null,gain:32.8,squelch:0,volume:.65,muted:false,eq:flat()};
  const presets=[{name:'Flat',gains:flat()},{name:'Voice clarity',gains:[-6,-3,0,2,4,4,2,-2]},
    {name:'Reduce hiss',gains:[0,0,0,0,0,-2,-6,-10]},{name:'Radio comms',gains:[-10,-8,-4,0,3,5,3,-2]},
    {name:'Bass boost',gains:[7,6,4,2,0,0,0,0]},{name:'Bright',gains:[0,0,0,0,1,3,5,6]}];
  const within=(n,lo,hi)=>Number.isFinite(n)&&n>=lo&&n<=hi;
  const validDevice=id=>id===null || (Number.isSafeInteger(id)&&within(id,0,0xffffffff));
  const validEq=eq=>Array.isArray(eq)&&eq.length===8&&eq.every(x=>within(x,-12,12));
  function validateMix(value) {
    if (!value || !within(value.volume,0,1) || typeof value.muted!=='boolean' || !validEq(value.eq)) throw Error('Invalid audio mix');
    return {volume:value.volume,muted:value.muted,eq:[...value.eq]};
  }
  function validateAudio(value) {
    if (!value || !validDevice(value.device) || !(value.gain===null || within(value.gain,0,60)) ||
        !Number.isSafeInteger(value.squelch) || !within(value.squelch,0,120)) throw Error('Invalid receiver audio settings');
    return {device:value.device,gain:value.gain,squelch:value.squelch,...validateMix(value)};
  }
  function response(freq,gains,rate=24000) {
    const w=2*Math.PI*freq/rate;
    const mag=(a,b,c)=>Math.hypot(a+b*Math.cos(w)+c*Math.cos(2*w),b*Math.sin(w)+c*Math.sin(2*w));
    return centers.reduce((sum,center,index)=>{
      const gain=gains[index];if (!gain)return sum;
      const w0=2*Math.PI*center/rate, A=10**(gain/40), alpha=Math.sin(w0)/2.8, b=-2*Math.cos(w0);
      return sum+20*Math.log10(mag(1+alpha*A,b,1-alpha*A)/mag(1+alpha/A,b,1-alpha/A));
    },0);
  }
  const db=value=>Math.max(-96,20*Math.log10(Math.max(1e-8,value)));
  const meters=Array.from({length:48},(_,i)=>40*(10800/40)**(i/47));
  const windowFn=Float64Array.from({length:512},(_,i)=>.5-.5*Math.cos(2*Math.PI*i/511));
  function demoReading(samples,rate,audio) {
    const N=512, real=new Float64Array(N), imag=new Float64Array(N);
    let peak=0,total=0;
    for (let i=0,j=0;i<N;i++) {
      const s=samples[i]||0;peak=Math.max(peak,Math.abs(s));total+=s*s;real[j]=s*windowFn[i];
      let bit=N>>1;while(j&bit){j^=bit;bit>>=1;}j^=bit;
    }
    for(let length=2;length<=N;length*=2) {
      for(let j=0;j<length/2;j++) {
        const angle=-2*Math.PI*j/length, wa=Math.cos(angle),wb=Math.sin(angle);
        for(let i=j;i<N;i+=length) {
          const k=i+length/2, a=real[k]*wa-imag[k]*wb,b=real[k]*wb+imag[k]*wa;
          real[k]=real[i]-a;imag[k]=imag[i]-b;real[i]+=a;imag[i]+=b;
        }
      }
    }
    const bands=Array(8).fill(-96),columns=Array(48).fill(-96);
    let topBin=0,topPower=0;
    for(let k=1;k<N/2;k++) {
      const hz=k*rate/N, power=Math.hypot(real[k],imag[k])*4/N;
      if(power>topPower){topPower=power;topBin=k;}
      const band=centers.findIndex(x=>hz<x*Math.SQRT2);
      if(band!==-1)bands[band]=Math.max(bands[band],db(power));
      const column=Math.max(0,Math.min(47,Math.round(Math.log(hz/40)/Math.log(.45*rate/40)*47)));
      columns[column]=Math.max(columns[column],db(power));
    }
    for(let i=1;i<48;i++) if(columns[i]===-96) columns[i]=Math.max(-96,columns[i-1]-11, (columns[i+1]??-96)-11);
    const output=audio.muted?0:Math.min(1,peak*audio.volume*10**(response(topBin*rate/N,audio.eq,rate)/20));
    return {type:'audio',peak:db(peak),outputPeak:db(output),rms:db(Math.sqrt(total/N)),bands,columns,rate};
  }
  const api={defaults,centers,meters,presets,response,validDevice,validEq,validateAudio,validateMix,demoReading};
  if(typeof module==='object'&&module.exports)module.exports=api;else globalThis.radioAudioModel=api;
}());
