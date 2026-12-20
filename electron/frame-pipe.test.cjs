const { test } = require('node:test');
const assert = require('node:assert/strict');
const { unpack, latestOnly, FRAME_BYTES, validate } = require('./frame-pipe.cjs');

test('fixed binary frames survive partial and coalesced pipe reads', () => {
  const received = []; const push = unpack(frame => received.push(new Uint8Array(frame)[0]));
  const a = Buffer.alloc(FRAME_BYTES, 7); const b = Buffer.alloc(FRAME_BYTES, 42);
  push(a.subarray(0, 11)); assert.deepEqual(received, []);
  push(Buffer.concat([a.subarray(11), b])); assert.deepEqual(received, [7,42]);
});

test('slow worker drops stale pending frames instead of queueing', () => {
  const sent = []; const pipe = latestOnly(value => sent.push(value));
  pipe.push(1); pipe.push(2); pipe.push(3);
  assert.deepEqual(sent, [1]); assert.equal(pipe.dropped, 1);
  pipe.ack(); assert.deepEqual(sent, [1,3]);
  pipe.reset(); pipe.push(4); assert.deepEqual(sent,[1,3]);
  pipe.ack(); assert.deepEqual(sent,[1,3,4]);
});

test('renderer cannot supply process arguments', () => {
  assert.deepEqual(validate({ source:'live', mhz: 98.5, mode:'WFM', fps: 30, audio:true }),
    { source:'live', hz: 98_500_000, mode:'WFM', fps:30, audio:true });
  for (const bad of [{source:'bad'},{source:'live',mhz:'98.5 & cmd'}, {source:'live',mhz:98.5,mode:'other'},
    {source:'live',mhz:98.5,mode:'WFM',fps:10000}]) assert.throws(() => validate(bad));
});
