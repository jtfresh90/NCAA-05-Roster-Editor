'use strict';
/* Streaming-download service worker for the NCAA Next patcher.
 *
 * Intercepts GET ./download/<filename>[?part=N&partSize=B] and responds
 * with the patched output streamed straight out of OPFS, with
 * Content-Disposition: attachment so Safari's download manager saves it
 * to Files. The file is never loaded into memory: File.stream() pipes
 * disk -> download in chunks.
 *
 * Why: navigator.share() file sharing rejects .iso / octet-stream
 * payloads (not a shareable type), and an anchor download of a 2 GB
 * blob: URL fails silently in iOS Safari. A same-origin URL answered
 * by a service worker with attachment headers is the StreamSaver
 * pattern and goes through the browser's real download path.
 */
self.addEventListener('install', (e) => { e.waitUntil(self.skipWaiting()); });
self.addEventListener('activate', (e) => { e.waitUntil(self.clients.claim()); });

const KNOWN_OUTPUTS = [
  'NCAA Football 2005 (USA) NEXT.iso',
  'NCAA Football 2005 (USA) NEXT.nkit.iso',
];

async function findOutput() {
  const root = await navigator.storage.getDirectory();
  for (const name of KNOWN_OUTPUTS) {
    try {
      const fh = await root.getFileHandle(name);
      const f = await fh.getFile();
      if (f.size > 0) return f;
    } catch (_) { /* not present */ }
  }
  // Fallback: any large file in OPFS root.
  for await (const entry of root.values()) {
    if (entry.kind === 'file') {
      const f = await entry.getFile();
      if (f.size > 100 * 1024 * 1024) return f;
    }
  }
  return null;
}

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  const marker = '/patcher/download/';
  const idx = url.pathname.indexOf(marker);
  if (idx === -1) return; // not ours; normal network fetch
  const requestedName = decodeURIComponent(url.pathname.slice(idx + marker.length));
  e.respondWith((async () => {
    try {
      const file = await findOutput();
      if (!file) {
        return new Response('No patched output found in on-device storage. ' +
          'Open the patcher page and run the patch first.',
          { status: 404, headers: { 'Content-Type': 'text/plain' } });
      }
      let body = file;
      let name = requestedName || file.name;
      const part = url.searchParams.get('part');
      if (part !== null) {
        const partSize = Number(url.searchParams.get('partSize')) || 400 * 1024 * 1024;
        const n = Number(part);
        const start = n * partSize;
        if (!Number.isFinite(n) || start >= file.size) {
          return new Response('Part out of range', { status: 416 });
        }
        body = file.slice(start, Math.min(file.size, start + partSize));
      }
      const safeName = name.replace(/["\\]/g, '');
      return new Response(body.stream(), {
        headers: {
          'Content-Type': 'application/octet-stream',
          'Content-Length': String(body.size),
          'Content-Disposition': 'attachment; filename="' + safeName + '"',
          'Cache-Control': 'no-store',
        },
      });
    } catch (err) {
      return new Response('Download failed in service worker: ' +
        (err && err.message || err),
        { status: 500, headers: { 'Content-Type': 'text/plain' } });
    }
  })());
});
