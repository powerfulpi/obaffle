// Administrative responses and console output are never cached offline.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('push', event => {
  let data = {title:'Obaffle', body:'Open the dashboard for an update.', url:'/'};
  try { Object.assign(data, event.data.json()); } catch (_) {}
  event.waitUntil(self.registration.showNotification(data.title, {
    body:data.body, icon:'/icon-192.png', badge:'/icon-192.png', tag:data.tag, data:{url:'/'}
  }));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({type:'window',includeUncontrolled:true}).then(async clients => {
    const window = clients.find(client => new URL(client.url).origin === self.location.origin);
    if (window) { await window.focus(); return; }
    return self.clients.openWindow('/');
  }));
});
// Browsers expire subscriptions; the app renews them on the next authenticated visit.
