// firebase-messaging-sw.js — يعمل على أي رابط (Netlify أو GitHub Pages)

// عند الضغط على أي إشعار: افتح هذا التطبيق نفسه (يعمل قبل معالج Firebase ويمنعه من فتح رابط قديم)
self.addEventListener('notificationclick', function(event) {
  event.stopImmediatePropagation();
  event.notification.close();
  var target = self.registration.scope;
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function(list) {
      for (var i = 0; i < list.length; i++) {
        if (list[i].url.indexOf(target) === 0 && 'focus' in list[i]) return list[i].focus();
      }
      return clients.openWindow(target);
    })
  );
});

// مطلوب لتثبيت الموقع كتطبيق، ولا يغيّر أي شيء (الشبكة كالمعتاد)
self.addEventListener('fetch', function() {});

importScripts('https://www.gstatic.com/firebasejs/9.23.0/firebase-app-compat.js');
importScripts('https://www.gstatic.com/firebasejs/9.23.0/firebase-messaging-compat.js');

firebase.initializeApp({
  apiKey:            "AIzaSyA-U0EyL6ThSGH4eXhX5JGbl1_Dg7ToSxg",
  authDomain:        "hlaqe-anis.firebaseapp.com",
  databaseURL:       "https://hlaqe-anis-default-rtdb.firebaseio.com",
  projectId:         "hlaqe-anis",
  storageBucket:     "hlaqe-anis.firebasestorage.app",
  messagingSenderId: "739240424099",
  appId:             "1:739240424099:web:4260e06b9262ffd7258516"
});

const messaging = firebase.messaging();

// استقبل الإشعارات في الخلفية
messaging.onBackgroundMessage(function(payload) {
  const n = payload.notification || {};
  const title = n.title || '✂️ تحديث في القائمة';
  const body  = n.body  || 'شوف مكانك الآن';
  self.registration.showNotification(title, {
    body: body,
    icon: self.registration.scope + 'icon-192.png',
    dir:  'rtl',
    lang: 'ar',
    tag:  'berber-notif',
    renotify: true
  });
});
