const test=require('node:test');
const assert=require('node:assert/strict');
const {validateRadar,validateSensors,validatePlane}=require('./stream-args.cjs');

const radar={source:'demo',gain:38.6,radius_miles:60,fps:2,latitude:null,longitude:null};
const sensors={source:'demo',frequency_hz:433920000,fps:5};

test('radar and sensor requests are validated before any process is spawned',()=>{
  assert.deepEqual(validateRadar(radar),{source:'demo',gain:38.6,radius_miles:60,fps:2,latitude:null,longitude:null});
  assert.deepEqual(validateRadar({...radar,gain:'auto'}),{...validateRadar(radar),gain:null});
  assert.deepEqual(validateSensors(sensors),{source:'demo',frequency_hz:433920000,fps:5});
  for(const bad of [null,{}, {source:'nope'},{...radar,radius_miles:0},{...radar,radius_miles:'60'},{...radar,fps:0},{...radar,fps:11},
    {...radar,gain:'99'},{...radar,latitude:91},{...radar,extra:1},{...radar,gain:-1}])
    assert.throws(()=>validateRadar(bad));
  for(const bad of [null,{source:'live',frequency_hz:2e9,fps:5},{source:'live',frequency_hz:433.92,fps:5},
    {source:'live',frequency_hz:433920000,fps:0},{source:'live',frequency_hz:433920000,fps:5,extra:1}])
    assert.throws(()=>validateSensors(bad));
});

test('aircraft snapshots are sanitised so malformed planes never reach the UI',()=>{
  const clean=validatePlane({address:'a1b2c3',call:'N510DK',altitude_ft:34000,speed_kt:452,heading_deg:128,
    position_quality:'Paired',messages:12,seconds_since_seen:3,miles:18.4,position:[30.1,-85.2],trail:[[30.0,-85.1],[30.1,-85.2]]});
  assert.equal(clean.address,'a1b2c3');
  assert.deepEqual(clean.position,[30.1,-85.2]);
  assert.equal(clean.trail.length,2);
  assert.equal(validatePlane({address:'NOT-HEX'}),null);
  assert.equal(validatePlane(null),null);
  assert.equal(validatePlane({address:'a1b2c3',position:[999,-85]}).position,null);
  assert.equal(validatePlane({address:'a1b2c3','evil':'<script>'}).evil,undefined);
});
