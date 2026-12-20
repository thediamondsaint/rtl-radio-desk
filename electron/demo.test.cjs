const test = require('node:test');
const assert = require('node:assert/strict');
const demoFrame = require('./demo.js');

test('each demo mode generates a finite 512-bin RF trace and normalized waveform', () => {
  const modes = ['WFM','NFM','AM'];
  const frames = modes.map(mode => new Float32Array(demoFrame(.8, mode, () => .5)));
  for (const view of frames) {
    assert.equal(view.length, 1024);
    assert.ok(view.every(Number.isFinite));
    assert.ok(view.subarray(512).every(sample => Math.abs(sample) <= 1));
    assert.ok(view.subarray(512).some(sample => Math.abs(sample) > .1));
    assert.ok(Math.max(...view.subarray(0,512)) > -60);
  }
  assert.notDeepEqual(frames[0], frames[1]);
  assert.notDeepEqual(frames[1], frames[2]);
});
