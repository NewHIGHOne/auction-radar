// 인터넷이 끊겨도 열리게: 새 버전을 먼저 받아 보고, 안 되면 저장해 둔 것을 씀
const C='gongsu-14',F=['./','manifest.webmanifest','icon-192.png','icon-512.png','hero.jpg','dh-ko.woff2','dh-la.woff2','px-ko-400.woff2','px-la-400.woff2','px-ko-700.woff2','px-la-700.woff2'];
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(F)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x.startsWith('gongsu-')&&x!==C).map(x=>caches.delete(x)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{const r=e.request;if(r.method!=='GET'||!r.url.startsWith(self.registration.scope))return;
 if(/\.(woff2|png)$/.test(new URL(r.url).pathname))return e.respondWith(caches.match(r).then(h=>h||fetch(r)));
 e.respondWith(fetch(r).then(x=>{if(x.ok){const y=x.clone();caches.open(C).then(c=>c.put(r,y))}return x}).catch(()=>caches.match(r,{ignoreSearch:true}).then(h=>h||caches.match('./'))))});
