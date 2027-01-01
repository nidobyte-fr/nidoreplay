// Notifications push. Aucun cache : la page vient toujours du serveur.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("push", event => {
  let data = {};
  try { data = event.data.json(); } catch { /* message vide */ }
  event.waitUntil(self.registration.showNotification(data.title || "NidoReplay", { body: data.body || "", tag: data.tag, image: data.image || undefined, icon: "icon-192.png", badge: "icon-badge.png" }));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  event.waitUntil((async () => {
    const scope = self.registration.scope, pages = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const page = pages.find(p => p.url.startsWith(scope));
    return page ? page.focus() : self.clients.openWindow(scope);
  })());
});
