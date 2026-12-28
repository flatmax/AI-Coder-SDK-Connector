// The unsent images, kept across a browser refresh.
//
// The other half of the draft: the text is in localStorage
// (`_saveDraft` in input.js), and the pictures attached to it
// are here. They are in IndexedDB because they do not fit
// beside the text — a message may carry five images of 5 MiB,
// and localStorage holds about 5 MB for the whole origin.
//
// One record, holding the whole strip as an array of data
// URIs. Global rather than per-repo, like the text.
//
// Every failure is silent, also like the text: a browser with
// no IndexedDB, or one that refuses the write, simply does not
// remember the images.

const DB_NAME = 'aic-dc.chat';
const STORE = 'draft';
const KEY = 'images';

let _db = null;

function openDb() {
  if (_db) return _db;
  _db = new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  // A failed open is not remembered, so the next save tries again.
  _db.catch(() => { _db = null; });
  return _db;
}

/** Run one request against the store and resolve with its result. */
async function run(mode, makeRequest) {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, mode);
    const req = makeRequest(tx.objectStore(STORE));
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });
}

/** The remembered images, or an empty array. Never rejects. */
export async function loadDraftImages() {
  try {
    const images = await run('readonly', (store) => store.get(KEY));
    return Array.isArray(images) ? images : [];
  } catch {
    return [];
  }
}

/** Remember `images`, or forget them all when empty. Never rejects. */
export async function saveDraftImages(images) {
  try {
    await run('readwrite', (store) => (
      images.length > 0 ? store.put(images, KEY) : store.delete(KEY)
    ));
  } catch {
    /* IndexedDB unavailable or full — silent. */
  }
}
