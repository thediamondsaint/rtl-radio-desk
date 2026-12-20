/* Deterministic with a supplied random source; shared by desktop and Pages. */
(function () {
  const scenes = {
    WFM: {peaks: [[.48, 55, .014], [.79, 14, .006]], waveform: (i,t) => .55*Math.sin(i*.11+t*8)*(.65+.3*Math.sin(i*.023+t*3))},
    NFM: {peaks: [[.5, 52, .00028], [.66, 24, .0001]], waveform: (i,t) => .8*Math.sin(i*.12)*Math.abs(Math.sin(i*.016-t*2))*Math.max(0,Math.sin(t*1.8)+.1)},
    AM: {peaks: [[.5, 59, .000085], [.465, 27, .00024], [.535, 27, .00024]], waveform: (i,t) => .5*Math.sin(i*.075+t*7)+.17*Math.sin(i*.17-t*3)},
  };
  function demoFrame(t, mode = 'WFM', random = Math.random) {
    const scene = scenes[mode] || scenes.WFM;
    const frame = new Float32Array(1024);
    for (let i=0;i<512;i++) {
      const x=i/511;
      const peaks = scene.peaks.reduce((power,[center,gain,width],j) =>
        power + gain * Math.exp(-((x-center)**2)/width) * (.88 + .12*Math.sin(t*2+j)), 0);
      frame[i] = -92 + 3*Math.sin(i*2.7+t*9) + 5*random() + peaks;
      frame[512+i] = scene.waveform(i,t);
    }
    return frame.buffer;
  }
  if (typeof module === 'object' && module.exports) module.exports = demoFrame;
  else globalThis.radioDemoFrame = demoFrame;
}());
