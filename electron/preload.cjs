const { contextBridge, ipcRenderer } = require('electron');

// No generic IPC or filesystem access is exposed to the renderer.
contextBridge.exposeInMainWorld('radio', {
  connect: () => ipcRenderer.invoke('radio:connect'),
  start: settings => ipcRenderer.invoke('radio:start', settings),
  scan: settings => ipcRenderer.invoke('radio:scan', settings),
  savedChannels: request => ipcRenderer.invoke('radio:saved-channels',request),
  nearbyFM: request => ipcRenderer.invoke('radio:nearby-fm',request),
  radar: settings => ipcRenderer.invoke('radio:radar',settings),
  radarEvents: handler => { ipcRenderer.on('radio:radar-event',(_event,event)=>handler(event)); },
  sensors: settings => ipcRenderer.invoke('radio:sensors',settings),
  sensorEvents: handler => { ipcRenderer.on('radio:sensor-event',(_event,event)=>handler(event)); },
  scanEvents: handler => { ipcRenderer.on('radio:scan-event', (_event, event) => handler(event)); },
  audioDevices: () => ipcRenderer.invoke('radio:audio-devices'),
  audioMix: settings => ipcRenderer.invoke('radio:audio-mix',settings),
  audioEvents: handler => { ipcRenderer.on('radio:audio-event',(_event,event)=>handler(event)); },
  recording: enabled => ipcRenderer.invoke('radio:record',enabled),
  speakerTest: settings => ipcRenderer.invoke('radio:speaker-test',settings),
  openRecordings: () => ipcRenderer.invoke('radio:recordings'),
  stop: () => ipcRenderer.invoke('radio:stop'),
  status: handler => { ipcRenderer.on('radio:status', (_event, status) => handler(status)); },
});
ipcRenderer.once('radio:frames', event => {
  window.postMessage('radio:frames', '*', event.ports);
});
