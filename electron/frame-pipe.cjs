const FRAME_BYTES = 4096; // 512 RF bins, 512 PCM samples; float32 LE

function unpack(onFrame) {
  let frame = new Uint8Array(FRAME_BYTES), used = 0;
  return chunk => {
    for (let offset = 0; offset < chunk.length;) {
      const n = Math.min(chunk.length - offset, FRAME_BYTES - used);
      frame.set(chunk.subarray(offset, offset + n), used);
      used += n; offset += n;
      if (used === FRAME_BYTES) {
        const complete = frame;
        frame = new Uint8Array(FRAME_BYTES); used = 0;
        onFrame(complete.buffer);
      }
    }
  };
}

function latestOnly(send) {
  let busy = false, pending, dropped = 0;
  const dispatch = frame => { busy = true; send(frame); };
  return {
    push(frame) {
      if (!busy) dispatch(frame);
      else { if (pending !== undefined) dropped++; pending = frame; }
    },
    ack() {
      if (!busy) return;
      const next = pending; pending = undefined; busy = false;
      if (next !== undefined) dispatch(next);
    },
    reset() { pending = undefined; dropped = 0; },
    get dropped() { return dropped; },
  };
}

function validate(value) {
  if (!value || !['live','demo'].includes(value.source) || !['WFM','NFM','AM','USB','LSB','CW'].includes(value.mode) ||
      ![10,20,30,60].includes(value.fps) || typeof value.mhz !== 'number' || !Number.isFinite(value.mhz) ||
      value.mhz < 0.5 || value.mhz > 1766 || typeof value.audio !== 'boolean') throw Error('Invalid receiver settings');
  return {source:value.source, hz:Math.round(value.mhz * 1e6), mode:value.mode, fps:value.fps, audio:value.audio};
}

module.exports = { FRAME_BYTES, unpack, latestOnly, validate };
