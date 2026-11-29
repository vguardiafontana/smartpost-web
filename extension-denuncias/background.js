chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === 'borrar-denuncia') chrome.storage.session.remove('denuncia');
});
