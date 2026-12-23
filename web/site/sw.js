// Opens the app without a connection, using the last files that loaded.
const NAME="jobs-v1";
self.addEventListener("install",e=>{self.skipWaiting();e.waitUntil(caches.open(NAME).then(c=>c.addAll(["./","app.js","free.js","app.css","meta.json","jobs.json"])))});
self.addEventListener("activate",e=>e.waitUntil(self.clients.claim()));
self.addEventListener("fetch",e=>{const r=e.request;if(r.method!=="GET"||new URL(r.url).origin!==location.origin||r.cache==="no-store")return;
 e.respondWith(fetch(r).then(a=>{if(a.ok){const c=a.clone();e.waitUntil(caches.open(NAME).then(x=>x.put(r,c)))}return a}).catch(()=>caches.match(r).then(a=>a||Response.error())))});
