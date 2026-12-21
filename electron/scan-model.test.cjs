const test=require('node:test');
const assert=require('node:assert/strict');
const { validateScan, demoSweep }=require('./scan-model.js');
const base={source:'demo', operation:'scan',band:'FM',threshold:10,start:0,stop:0,mode:'WFM',fps:30,audio:false};

test('catalogue supplies named bands and rejects invalid custom input',()=>{
  const fm=validateScan(base);
  assert.equal(fm.start,88000000);
  assert.equal(fm.stop,108000000);
  assert.throws(()=>validateScan({...base,band:'Fake'}));
  for(const changes of [{threshold:0},{threshold:Infinity},{source:'fake'},{operation:'shell'}, {fps:120},
    {band:'Custom',start:10000000,stop:10000010}, {band:'Custom',start:500000,stop:900000,mode:'bad'}])
    assert.throws(()=>validateScan({...base,...changes}));
  const custom=validateScan({...base,band:'Custom',start:450000000,stop:452000000, mode:'NFM'});
  assert.equal(custom.start,450000000); assert.equal(custom.mode,'NFM');
});

test('synthetic sweep respects threshold and keeps all hits within the band',()=>{
  const settings=validateScan(base), sweep=demoSweep(settings,1);
  assert.equal(sweep.buffer.byteLength,4096);
  assert.ok(sweep.hits.length>0);
  assert.ok(sweep.hits.every(hit=>hit.hz>=settings.start && hit.hz<=settings.stop && hit.strength>=settings.threshold));
  assert.deepEqual(demoSweep({...settings,threshold:60},1).hits,[]);
});

test('stderr metadata keeps malformed or oversized records out of the renderer',()=>{
  const { scanEvents }=require('./scan-protocol.cjs');
  const events=[], errors=[]; const consume=scanEvents(row=>events.push(row),line=>errors.push(line));
  consume(Buffer.from('@radio {"ty'));consume(Buffer.from('pe":"axis","hz":100000000,"span":2000,"mode":"AM"}\r\nerror\n'));
  consume(Buffer.from('@radio {"type":"axis","hz":null,"span":1}\n'));
  consume(Buffer.from('@radio '+ 'x'.repeat(100000)+'\n'));
  consume(Buffer.from('@radio {"type":"hits","sweep":1,"hits":[{"hz":100000000,"mode":"AM","strength":12,"name":"one"}]}\n'));
  assert.deepEqual(events.map(x=>x.type),['axis','hits']);
  assert.deepEqual(errors,['error']);
});
