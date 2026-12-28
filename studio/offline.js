// Films imported onto this device, kept in IndexedDB.
const Device = (() => {
  const TYPES = { "video.mp4": "video/mp4", "listen.mp3": "audio/mpeg", "shadow.mp3": "audio/mpeg", "poster.jpg": "image/jpeg" };
  const ID = /^[A-Za-z0-9_-]{1,100}$/;
  const urls = new Map();
  let dbPromise = null;

  function open() {
    if (!dbPromise) {
      dbPromise = new Promise((resolve, reject) => {
        if (!window.indexedDB) { reject(new Error("Trình duyệt này không hỗ trợ lưu offline.")); return; }
        const req = indexedDB.open("autofilm", 1);
        req.onupgradeneeded = () => {
          const db = req.result;
          const lessons = db.createObjectStore("lessons", { keyPath: "id" });
          lessons.createIndex("film_id", "film_id");
          db.createObjectStore("files");
        };
        req.onsuccess = () => {
          const db = req.result;
          db.onclose = db.onversionchange = () => { dbPromise = null; };
          resolve(db);
        };
        req.onerror = () => { dbPromise = null; reject(req.error); };
      });
    }
    return dbPromise;
  }

  async function tx(stores, mode, fn) {
    let db = await open();
    let t;
    try { t = db.transaction(stores, mode); }
    catch {
      // iOS may drop the connection while the app is in the background.
      dbPromise = null;
      db = await open();
      t = db.transaction(stores, mode);
    }
    return new Promise((resolve, reject) => {
      let result;
      const out = fn(...stores.map((s) => t.objectStore(s)));
      if (out) out.onsuccess = () => { result = out.result; };
      t.oncomplete = () => resolve(result);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error || new Error("Không ghi được dữ liệu."));
    });
  }

  const all = () => tx(["lessons"], "readonly", (s) => s.getAll()).catch(() => []);
  const get = (id) => tx(["lessons"], "readonly", (s) => s.get(id)).catch(() => undefined);
  const film = (id) => tx(["lessons"], "readonly", (s) => s.index("film_id").getAll(id)).catch(() => []);
  const file = (id, name) => tx(["files"], "readonly", (s) => s.get(`${id}/${name}`));

  function summary(l) {
    const { lines, vocab, ...rest } = l;
    return rest;
  }

  async function load(id, names) {
    for (const name of names) {
      const key = `${id}/${name}`;
      if (urls.has(key)) continue;
      const blob = await file(id, name);
      if (blob) urls.set(key, URL.createObjectURL(blob.type ? blob : new Blob([blob], { type: TYPES[name] })));
    }
  }

  const url = (id, name) => urls.get(`${id}/${name}`);

  async function removeLessons(list) {
    await tx(["lessons", "files"], "readwrite", (lessons, files) => {
      for (const l of list) {
        lessons.delete(l.id);
        for (const name of Object.keys(TYPES)) files.delete(`${l.id}/${name}`);
      }
    });
  }

  async function removeFilm(filmId) { await removeLessons(await film(filmId)); }

  async function readZip(blob) {
    const tailSize = Math.min(blob.size, 65557);
    const tail = new DataView(await blob.slice(blob.size - tailSize).arrayBuffer());
    let eocd = -1;
    for (let i = tail.byteLength - 22; i >= 0; i--) {
      if (tail.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error("File này không phải gói phim AutoFilm.");
    let count = tail.getUint16(eocd + 10, true);
    let dirSize = tail.getUint32(eocd + 12, true);
    let dirOffset = tail.getUint32(eocd + 16, true);
    if (eocd >= 20 && tail.getUint32(eocd - 20, true) === 0x07064b50) {
      const at = Number(tail.getBigUint64(eocd - 12, true));
      const z64 = new DataView(await blob.slice(at, at + 56).arrayBuffer());
      count = Number(z64.getBigUint64(32, true));
      dirSize = Number(z64.getBigUint64(40, true));
      dirOffset = Number(z64.getBigUint64(48, true));
    }
    const dir = new DataView(await blob.slice(dirOffset, dirOffset + dirSize).arrayBuffer());
    const entries = new Map();
    const decoder = new TextDecoder();
    let p = 0;
    for (let n = 0; n < count; n++) {
      if (dir.getUint32(p, true) !== 0x02014b50) throw new Error("Gói phim bị hỏng.");
      const method = dir.getUint16(p + 10, true);
      let size = dir.getUint32(p + 20, true);
      let full = dir.getUint32(p + 24, true);
      const nameLen = dir.getUint16(p + 28, true), extraLen = dir.getUint16(p + 30, true), commentLen = dir.getUint16(p + 32, true);
      let offset = dir.getUint32(p + 42, true);
      const name = decoder.decode(new Uint8Array(dir.buffer, p + 46, nameLen));
      let e = p + 46 + nameLen;
      const end = e + extraLen;
      while (e + 4 <= end) {
        const tag = dir.getUint16(e, true), len = dir.getUint16(e + 2, true);
        if (tag === 1) {
          let q = e + 4;
          if (full === 0xffffffff) { full = Number(dir.getBigUint64(q, true)); q += 8; }
          if (size === 0xffffffff) { size = Number(dir.getBigUint64(q, true)); q += 8; }
          if (offset === 0xffffffff) offset = Number(dir.getBigUint64(q, true));
        }
        e += 4 + len;
      }
      entries.set(name, { method, size, offset });
      p = end + commentLen;
    }
    return async (name, type = "") => {
      const entry = entries.get(name);
      if (!entry) throw new Error(`Gói phim thiếu ${name}.`);
      if (entry.method !== 0) throw new Error("Gói phim bị nén lại. Hãy dùng đúng file do AutoFilm xuất ra.");
      const head = new DataView(await blob.slice(entry.offset, entry.offset + 30).arrayBuffer());
      const start = entry.offset + 30 + head.getUint16(26, true) + head.getUint16(28, true);
      return blob.slice(start, start + entry.size, type);
    };
  }

  async function importPack(pack, onProgress) {
    const read = await readZip(pack);
    let manifest;
    try { manifest = JSON.parse(await (await read("manifest.json")).text()); }
    catch { throw new Error("File này không phải gói phim AutoFilm."); }
    if (manifest.format !== "autofilm-pack" || !Array.isArray(manifest.lessons)) throw new Error("File này không phải gói phim AutoFilm.");
    if (manifest.version !== 1) throw new Error("Gói phim thuộc phiên bản mới hơn. Hãy mở lại ứng dụng khi có mạng để cập nhật.");
    const filmId = manifest.film?.id;
    if (!ID.test(filmId || "")) throw new Error("Gói phim bị hỏng.");
    const existing = new Map((await all()).map((l) => [l.id, l.film_id]));
    for (const l of manifest.lessons) {
      if (!ID.test(l.id) || l.film_id !== filmId || !ID.test(l.episode_id || "") || !Array.isArray(l.lines)) throw new Error("Gói phim bị hỏng.");
      if (existing.has(l.id) && existing.get(l.id) !== filmId) throw new Error("Gói phim trùng mã với phim khác.");
      if (!/^https?:\/\//.test(l.source_url || "")) l.source_url = "";
      l.vocab = Array.isArray(l.vocab) ? l.vocab : [];
      l.files = (Array.isArray(l.files) ? l.files : []).filter((name) => Object.prototype.hasOwnProperty.call(TYPES, name));
      l.youtube_id = null;
      l.local_video = l.files.includes("video.mp4");
      l.media = l.local_video ? "video" : "audio";
      l.has_audio = true;
      l.episode = Number(l.episode) || 1;
      l.part = Number(l.part) || 1;
    }
    navigator.storage?.persist?.().catch(() => {});

    const episodes = new Map();
    for (const l of manifest.lessons) {
      if (!episodes.has(l.episode_id)) episodes.set(l.episode_id, []);
      episodes.get(l.episode_id).push(l);
    }
    let done = 0;
    for (const [episodeId, parts] of episodes) {
      const records = [];
      for (const l of parts) {
        const blobs = [];
        for (const name of l.files) {
          // Copy the bytes so storage no longer depends on the picked file.
          const bytes = await (await read(`media/${l.id}/${name}`, TYPES[name])).arrayBuffer();
          blobs.push([name, new Blob([bytes], { type: TYPES[name] })]);
        }
        records.push([{ ...l, device: true, size: blobs.reduce((s, [, b]) => s + b.size, 0) }, blobs]);
        onProgress?.(++done, manifest.lessons.length);
      }
      const stale = (await film(filmId)).filter((l) => l.episode_id === episodeId);
      await tx(["lessons", "files"], "readwrite", (lessons, files) => {
        for (const l of stale) {
          lessons.delete(l.id);
          for (const name of Object.keys(TYPES)) files.delete(`${l.id}/${name}`);
        }
        for (const [l, blobs] of records) {
          lessons.put(l);
          for (const [name, b] of blobs) files.put(b, `${l.id}/${name}`);
        }
      });
    }
    // Keep the film title consistent on episodes imported earlier.
    const others = await film(filmId);
    await tx(["lessons"], "readwrite", (s) => {
      for (const l of others) {
        s.put({ ...l, film_title: manifest.film.title, film_kind: manifest.film.kind, film_description: manifest.film.description || "" });
      }
    });
    return { film: manifest.film, episodes: episodes.size, parts: manifest.lessons.length };
  }

  return { all, get, film, file, summary, load, url, removeFilm, removeLessons, importPack };
})();
