const { contextBridge, ipcRenderer } = require('electron');

// No generic IPC or filesystem access is exposed to the renderer.
contextBridge.exposeInMainWorld('radio', {
  connect: () => ipcRenderer.invoke('radio:connect'),
  start: settings => ipcRenderer.invoke('radio:start', settings),
  stop: () => ipcRenderer.invoke('radio:stop'),
  status: handler => { ipcRenderer.on('radio:status', (_event, status) => handler(status)); },
});
ipcRenderer.once('radio:frames', event => {
  window.postMessage('radio:frames', '*', event.ports);
});
