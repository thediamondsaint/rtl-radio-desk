const test=require('node:test');
const assert=require('node:assert/strict');
const {defaults,validateAudio,validateMix,response,demoReading}=require('./audio-model.js');

test('audio inputs reject nonfinite values, arbitrary output IDs and invalid equalizers',()=>{
  assert.deepEqual(validateAudio(defaults),defaults);
  for(const change of [{gain:100},{volume:NaN},{muted:1},{eq:[0]},{device:-2},{squelch:-1}])
    assert.throws(()=>validateAudio({...defaults,...change}));
  assert.throws(()=>validateMix({...defaults,eq:Array(8).fill(18)}));
});

test('digital EQ response matches boost and cut at the center frequency',()=>{
  assert.equal(response(1000,defaults.eq),0);
  const boost=[0,0,0,0,6,0,0,0];
  assert.ok(Math.abs(response(1000,boost)-6)<1e-8);
  assert.ok(Math.abs(response(1000,boost.map(x=>-x))+6)<1e-8);
});

test('demo analyzes the PCM waveform and shows muted output without muting the input',()=>{
  const pcm=Float32Array.from({length:512},(_,i)=>.5*Math.sin(2*Math.PI*1000*i/24000));
  const live=demoReading(pcm,24000,defaults), mute=demoReading(pcm,24000,{...defaults,muted:true});
  assert.equal(live.columns.length,48);
  assert.equal(live.bands.indexOf(Math.max(...live.bands)),4);
  assert.ok(live.outputPeak>mute.outputPeak);
  assert.equal(live.peak,mute.peak);
  assert.equal(mute.outputPeak,-96);
});
