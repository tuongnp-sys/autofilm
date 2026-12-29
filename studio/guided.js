// Guided study: a five-step ladder per scene, saved lines and progress kept on this device.
const Progress = (() => {
  const KEY = "autofilm-progress";
  function read() {
    try { return { lessons: {}, saved: {}, last: null, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; }
    catch { return { lessons: {}, saved: {}, last: null }; }
  }
  function write(data) { try { localStorage.setItem(KEY, JSON.stringify(data)); } catch { /* storage full or blocked */ } }
  function update(fn) { const d = read(); fn(d); write(d); return d; }
  const lesson = (id) => read().lessons[id] || { step: 0, done: [] };
  function visit(l, step) {
    update((d) => {
      const cur = d.lessons[l.id] || { done: [] };
      d.lessons[l.id] = { ...cur, step };
      d.last = { id: l.id, title: l.title, film: l.film_title, step };
    });
  }
  function finish(id, step) {
    update((d) => {
      const cur = d.lessons[id] || { step, done: [] };
      d.lessons[id] = { ...cur, done: [...new Set([...(cur.done || []), step])] };
    });
  }
  const lineKey = (id, line) => `${id}#${line.id}`;
  const isSaved = (id, line) => Boolean(read().saved[lineKey(id, line)]);
  function toggle(l, line) {
    const k = lineKey(l.id, line);
    const d = update((d) => {
      if (d.saved[k]) delete d.saved[k];
      else d.saved[k] = { lesson: l.id, line: line.id, en: line.en, vi: line.vi, title: l.title, at: Date.now() };
    });
    return Boolean(d.saved[k]);
  }
  function forget(k) { update((d) => { delete d.saved[k]; }); }
  return { read, lesson, visit, finish, isSaved, toggle, forget };
})();

const STEPS = [
  { name: "Nghe nhìn", hint: "Xem cả cảnh mà không đọc chữ. Cứ đoán theo hình ảnh và giọng nói." },
  { name: "Hiểu", hint: "Chạm vào câu chưa rõ để nghe lại và xem nghĩa." },
  { name: "Nói theo", hint: "Nghe câu mẫu, ghi âm giọng mình rồi so sánh." },
  { name: "Nhập vai", hint: "Chọn một nhân vật. Đến lượt bạn, cảnh sẽ dừng chờ bạn nói." },
  { name: "Tự nói", hint: "Nhìn nghĩa tiếng Việt và tự nói câu tiếng Anh." },
];

const Recorder = (() => {
  const supported = Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  let stream = null, rec = null, chunks = [], started = 0;
  async function start() {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    const type = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported?.(t));
    rec = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
    chunks = [];
    rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    rec.start();
    started = performance.now();
  }
  function stop() {
    return new Promise((resolve) => {
      if (!rec || rec.state === "inactive") { release(); resolve(null); return; }
      rec.onstop = () => {
        const blob = new Blob(chunks, { type: rec.mimeType || "audio/mp4" });
        release();
        resolve({ url: URL.createObjectURL(blob), blob, seconds: (performance.now() - started) / 1000 });
      };
      rec.stop();
    });
  }
  function release() { stream?.getTracks().forEach((t) => t.stop()); stream = null; }
  const active = () => Boolean(rec && rec.state === "recording");
  return { supported, start, stop, active };
})();

// Length of the voiced part of a recording, ignoring silence around it.
async function voicedSeconds(blob) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  const ctx = new Ctx();
  try {
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
    const data = buf.getChannelData(0), win = Math.floor(buf.sampleRate / 50);
    const levels = [];
    for (let i = 0; i + win <= data.length; i += win) {
      let sum = 0;
      for (let j = i; j < i + win; j++) sum += data[j] * data[j];
      levels.push(Math.sqrt(sum / win));
    }
    const peak = Math.max(...levels, 0);
    if (peak < 0.01) return 0;
    const on = levels.map((v) => v > peak * 0.15);
    const first = on.indexOf(true), last = on.lastIndexOf(true);
    return (last - first + 1) / 50;
  } catch { return null; }
  finally { ctx.close?.(); }
}

function paceNote(mine, original) {
  if (mine === null) return "Đã ghi âm. Nghe lại và so với giọng gốc nhé.";
  if (mine < 0.2) return "Mình chưa nghe rõ giọng bạn. Thử nói gần micro hơn nhé.";
  const ratio = mine / Math.max(original, 0.3);
  if (ratio > 1.6) return "Bạn nói chậm hơn giọng gốc một chút. Thử nối các từ liền mạch hơn.";
  if (ratio < 0.6) return "Bạn nói nhanh hơn giọng gốc. Thử thong thả và nhấn rõ từng ý.";
  return "Nhịp nói của bạn khá gần với giọng gốc. Tốt lắm!";
}

function showGuided(lesson) {
  const id = lesson.id, lines = lesson.lines;
  const audioOnly = lesson.media === "audio";
  const embedded = !audioOnly && isEmbedded(lesson);
  const params = new URLSearchParams(location.search);
  const level = params.get("level") || "";
  const saved = Progress.lesson(id);
  const focus = lines.findIndex((l) => String(l.id) === params.get("line"));
  let step = focus >= 0 ? 2 : Math.min(saved.step || 0, STEPS.length - 1);
  const keys = lines.map((l, i) => (l.key ? i : -1)).filter((i) => i >= 0);
  const practice = keys.length ? keys : lines.map((_, i) => i).slice(0, 5);
  const speakers = [...new Set(lines.map((l) => l.speaker).filter(Boolean))]
    .sort((a, b) => lines.filter((l) => l.speaker === b).length - lines.filter((l) => l.speaker === a).length);

  app.classList.add("guided");
  app.innerHTML = `
    <a class="crumb" href="${withLevel(`/film/${encodeURIComponent(lesson.film_id)}`, level)}#${encodeURIComponent(lesson.episode_id)}">← ${esc(lesson.episode_title || lesson.film_title)}</a>
    <h1>${esc(lesson.title)}</h1>
    <nav class="steps" id="steps" aria-label="Các bước học"></nav>
    <div class="stage${audioOnly ? " listening audio-only" : ""}" id="stage">
      ${audioOnly ? `<audio id="media" preload="auto" src="${mediaUrl(id, "listen.mp3")}" hidden></audio><div class="audio-view"><strong>♪ ${esc(lesson.title)}</strong></div>`
        : embedded ? `<div class="embed"><div id="yt"></div></div>`
        : `<video id="media" playsinline preload="auto" poster="${mediaUrl(id, "poster.jpg")}" src="${mediaUrl(id, "video.mp4")}"></video>`}
      <div class="subs" id="subs"></div>
    </div>
    <div class="g-bar"><span id="gFill"></span></div>
    <section class="g-panel" id="gPanel" aria-live="polite"></section>
    <div class="g-foot"><a class="crumb" href="${withLevel(`/learn/${encodeURIComponent(id)}`, level)}${level ? "&" : "?"}free=1">Chế độ xem tự do</a></div>`;

  const $ = (s) => document.getElementById(s);
  const panel = $("gPanel"), subs = $("subs"), fill = $("gFill");
  const media = embedded ? new YouTubeClip($("yt"), lesson, (m) => { panel.textContent = m; }) : $("media");
  const mine = new Audio();
  let stopAt = null, onStop = null, watch = null, token = 0;
  const takes = new Map();

  function halt() {
    token++;
    stopAt = onStop = watch = null;
    media.pause();
    mine.pause();
    if (Recorder.active()) Recorder.stop();
  }
  function play(from, to = null, done = null, rate = 1) {
    mine.pause();
    media.playbackRate = rate;
    media.currentTime = Math.max(from, 0);
    stopAt = to; onStop = done;
    media.play().catch(() => {});
  }
  const span = (i) => {
    const l = lines[i];
    const before = i ? lines[i - 1].end : 0;
    const after = i < lines.length - 1 ? lines[i + 1].start : lesson.duration;
    return [Math.max(l.start - 0.15, before, 0), Math.min(l.end + 0.25, Math.max(after, l.end), lesson.duration)];
  };
  const say = (i, done, rate = 1) => { const [a, b] = span(i); play(a, b, done, rate); };
  function lineAt(t) {
    let found = -1;
    for (let i = 0; i < lines.length; i++) if (lines[i].start <= t + 0.05) found = i; else break;
    return found;
  }
  const who = (l) => (l.speaker ? `<span class="who w${speakers.indexOf(l.speaker) % 4}">${esc(l.speaker)}</span>` : "");
  function caption(i, mode = "en") {
    const l = lines[i];
    subs.classList.toggle("on", Boolean(l) && mode !== "none");
    if (!l || mode === "none") { subs.innerHTML = ""; return; }
    subs.innerHTML = `<span class="box">${who(l)}<span class="en">${esc(l.en)}</span>${mode === "both" && l.vi ? `<span class="vi">${esc(l.vi)}</span>` : ""}</span>`;
  }
  setInterval(() => {
    const t = media.currentTime;
    fill.style.width = `${Math.min(100, (t / lesson.duration) * 100)}%`;
    if (watch) watch(t);
    if (stopAt !== null && t >= stopAt) {
      const done = onStop;
      stopAt = onStop = null;
      media.pause();
      done?.();
    }
  }, 40);
  media.addEventListener("ended", () => {
    const done = onStop;
    stopAt = onStop = null;
    done?.();
  });

  const star = (i) => `<button class="star" data-star="${i}" aria-pressed="${Progress.isSaved(id, lines[i])}" aria-label="Lưu câu này">${Progress.isSaved(id, lines[i]) ? "★ Đã lưu" : "☆ Lưu câu"}</button>`;
  panel.addEventListener("click", (e) => {
    const b = e.target.closest("[data-star]");
    if (!b) return;
    const on = Progress.toggle(lesson, lines[Number(b.dataset.star)]);
    b.setAttribute("aria-pressed", on);
    b.textContent = on ? "★ Đã lưu" : "☆ Lưu câu";
  });
  const main = (label, act) => `<button class="primary g-main" data-act="${act}">${label}</button>`;
  function on(map) {
    panel.querySelectorAll("[data-act]").forEach((b) => { b.onclick = () => map[b.dataset.act]?.(b); });
  }
  function next() {
    Progress.finish(id, step);
    if (step < STEPS.length - 1) go(step + 1); else complete();
  }
  const skip = () => `<button class="g-link" data-act="next">${step < STEPS.length - 1 ? "Sang bước tiếp" : "Hoàn thành"}</button>`;

  function drawSteps() {
    const done = Progress.lesson(id).done || [];
    $("steps").innerHTML = STEPS.map((s, i) => `<button data-step="${i}" class="${i === step ? "now" : ""}${done.includes(i) ? " done" : ""}" ${i === step ? 'aria-current="step"' : ""}><b>${done.includes(i) && i !== step ? "✓" : i + 1}</b><span>${s.name}</span></button>`).join("");
    $("steps").querySelectorAll("[data-step]").forEach((b) => b.onclick = () => go(Number(b.dataset.step)));
  }
  function go(n) {
    halt();
    step = n;
    caption(-1);
    Progress.visit(lesson, n);
    drawSteps();
    $("stage").classList.remove("veiled");
    [watchStep, understandStep, shadowStep, roleStep, recallStep][n]();
    window.scrollTo(0, 0);
  }
  const head = () => `<p class="g-hint">${STEPS[step].hint}</p>`;

  function watchStep() {
    panel.innerHTML = `${head()}${lesson.description ? `<p class="g-scene">${esc(lesson.description)}</p>` : ""}${main("▶ Xem cảnh", "play")}${skip()}`;
    on({
      next,
      play: () => {
        panel.innerHTML = `${head()}<button class="g-main" data-act="pause">Tạm dừng</button>${skip()}`;
        on({ next, pause: (b) => { if (media.paused) { media.play().catch(() => {}); b.textContent = "Tạm dừng"; } else { media.pause(); b.textContent = "▶ Xem tiếp"; } } });
        play(0, lesson.duration - 0.05, rate);
      },
    });
    function rate() {
      panel.innerHTML = `<h2>Bạn hiểu được bao nhiêu?</h2>
        <div class="g-choices">${["Gần như chưa hiểu", "Hiểu lơ mơ", "Hiểu phần lớn"].map((t, i) => `<button data-act="r${i}">${t}</button>`).join("")}</div>
        <button class="g-link" data-act="again">Xem lại lần nữa</button>`;
      on({ r0: next, r1: next, r2: next, again: watchStep });
    }
  }

  function understandStep() {
    panel.innerHTML = `${head()}
      <div class="bar"><button data-act="all" aria-pressed="false">Hiện hết nghĩa</button></div>
      <div class="g-lines">${lines.map((l, i) => `<div class="g-line" data-i="${i}">
        <button class="g-open" data-open="${i}">${who(l)}<span class="en">${esc(l.en)}</span><span class="vi">${esc(l.vi)}</span></button>
        <div class="g-more" hidden>${l.tip ? `<div class="tip">💡 ${esc(l.tip)}</div>` : ""}
          <div class="bar"><button data-hear="${i}">Nghe lại</button><button data-slow="${i}">Nghe chậm</button>${star(i)}</div></div>
      </div>`).join("")}</div>
      ${lesson.vocab.length ? `<h2 class="g-sub">Cụm từ nên nhớ</h2><div class="g-vocab">${lesson.vocab.map((v) => `<div><b>${esc(v.term)}</b> <span class="ipa">${esc(v.ipa || "")}</span><div>${esc(v.meaning_vi)}</div></div>`).join("")}</div>` : ""}
      ${main("Mình đã hiểu, luyện nói thôi", "next")}`;
    panel.querySelector(".g-lines").onclick = (e) => {
      const o = e.target.closest("[data-open]"), h = e.target.closest("[data-hear]"), s = e.target.closest("[data-slow]");
      if (o) {
        const i = Number(o.dataset.open), box = o.parentElement;
        const opening = box.querySelector(".g-more").hidden;
        panel.querySelectorAll(".g-line.open").forEach((x) => { x.classList.remove("open"); x.querySelector(".g-more").hidden = true; });
        if (opening) { box.classList.add("open"); box.querySelector(".g-more").hidden = false; say(i); }
      } else if (h) say(Number(h.dataset.hear));
      else if (s) say(Number(s.dataset.slow), null, 0.7);
    };
    on({
      next,
      all: (b) => {
        const shown = panel.querySelector(".g-lines").classList.toggle("all");
        b.setAttribute("aria-pressed", shown);
        b.textContent = shown ? "Ẩn nghĩa" : "Hiện hết nghĩa";
      },
    });
  }

  async function record(i, after) {
    const my = token;
    media.pause(); mine.pause();
    try { await Recorder.start(); }
    catch { after(null, "Không mở được micro. Bạn hãy cho phép truy cập micro rồi thử lại."); return; }
    if (my !== token) { Recorder.stop(); return; }
    const limit = Math.max(4, (lines[i].end - lines[i].start) * 2.5 + 2) * 1000;
    const timer = setTimeout(() => finish(), limit);
    let ended = false;
    async function finish() {
      if (ended) return;
      ended = true;
      clearTimeout(timer);
      const take = await Recorder.stop();
      if (!take || my !== token) return;
      const old = takes.get(i);
      if (old) URL.revokeObjectURL(old.url);
      takes.set(i, take);
      const voiced = await voicedSeconds(take.blob);
      if (my === token) after(take, paceNote(voiced, lines[i].end - lines[i].start));
    }
    return finish;
  }
  function playMine(i, done) {
    const take = takes.get(i);
    if (!take) { done?.(); return; }
    media.pause();
    mine.src = take.url;
    mine.onended = () => done?.();
    mine.play().catch(() => done?.());
  }

  function shadowStep() {
    const list = focus >= 0 && !practice.includes(focus) ? [focus, ...practice] : practice;
    let n = Math.max(list.indexOf(focus), 0);
    function draw(note = "") {
      const i = list[n], l = lines[i], take = takes.get(i);
      caption(-1);
      panel.innerHTML = `${head()}<div class="g-count">Câu ${n + 1}/${list.length}</div>
        <div class="g-card">${who(l)}<div class="en">${esc(l.en)}</div><div class="vi">${esc(l.vi)}</div>${l.tip ? `<div class="tip">💡 ${esc(l.tip)}</div>` : ""}</div>
        <div class="bar g-center"><button data-act="hear">▶ Giọng gốc</button><button data-act="slow">Chậm</button>${take ? `<button data-act="mine">▶ Giọng mình</button>` : ""}${star(i)}</div>
        ${note ? `<div class="g-note">${esc(note)}</div>` : ""}
        ${Recorder.supported ? (take ? main("So sánh hai giọng", "compare") + `<button class="g-link" data-act="rec">Ghi âm lại</button>` : main("🎙 Ghi âm giọng mình", "rec")) : `<div class="g-note">Trình duyệt này không ghi âm được. Bạn cứ nói to theo câu mẫu nhé.</div>`}
        <div class="nav"><button data-act="prev" ${n ? "" : "disabled"}>← Câu trước</button><button data-act="fwd">${n < list.length - 1 ? "Câu sau →" : "Xong bước này"}</button></div>`;
      on({
        hear: () => say(i), slow: () => say(i, null, 0.7), mine: () => playMine(i),
        compare: () => { const my = token; say(i, () => { if (my === token) playMine(i); }); },
        rec: async (b) => {
          b.disabled = true;
          const stop = await record(i, (_, msg) => draw(msg));
          if (!stop) return;
          panel.querySelectorAll("button").forEach((x) => { x.disabled = true; });
          panel.querySelector(".g-main").outerHTML = main("■ Dừng ghi âm", "stop");
          const s = panel.querySelector('[data-act="stop"]');
          s.classList.add("rec");
          s.onclick = () => { s.disabled = true; stop(); };
        },
        prev: () => { halt(); n--; draw(); say(list[n]); },
        fwd: () => { halt(); if (n < list.length - 1) { n++; draw(); say(list[n]); } else next(); },
      });
    }
    draw();
  }

  function roleStep() {
    if (speakers.length < 2) {
      panel.innerHTML = `${head()}<p class="g-scene">Cảnh này chỉ có một người nói, nên bạn có thể luyện tiếp ở bước Tự nói.</p>${main("Sang bước Tự nói", "next")}`;
      on({ next });
      return;
    }
    panel.innerHTML = `${head()}<div class="g-choices">${speakers.map((s, k) => `<button data-act="s${k}">${esc(s)} <small>${lines.filter((l) => l.speaker === s).length} câu</small></button>`).join("")}</div>${skip()}`;
    const map = { next };
    speakers.forEach((s, k) => { map[`s${k}`] = () => run(s); });
    on(map);

    function run(role) {
      halt();
      let cursor = 0, shown = -2, holding = false;
      const my = token;
      const waiting = () => {
        panel.innerHTML = `<div class="g-count">Bạn đóng vai <b>${esc(role)}</b></div><p class="g-scene">Đang nghe nhân vật khác nói…</p><button class="g-link" data-act="quit">Đổi vai</button>`;
        on({ quit: () => go(3) });
      };
      const end = () => {
        if (my !== token) return;
        watch = null;
        caption(-1);
        panel.innerHTML = `<h2>Bạn đã diễn xong vai ${esc(role)}!</h2>${main("Sang bước Tự nói", "next")}<button class="g-link" data-act="again">Diễn lại hoặc đổi vai</button>`;
        on({ next, again: () => go(3) });
      };
      const resume = (from) => {
        holding = false;
        if (from >= lesson.duration - 0.1) { end(); return; }
        waiting();
        play(from, lesson.duration - 0.05, end);
      };
      watch = (t) => {
        if (my !== token || holding || media.paused) return;
        while (cursor < lines.length && lines[cursor].speaker !== role && lines[cursor].start <= t) cursor++;
        const target = lines[cursor];
        if (target && target.speaker === role && t >= target.start - 0.05) {
          const i = cursor++;
          stopAt = onStop = null;
          media.pause();
          turn(i);
          return;
        }
        const now = lineAt(t);
        const visible = now >= 0 && t <= lines[now].end + 0.4 && lines[now].speaker !== role ? now : -1;
        if (visible !== shown) { shown = visible; caption(visible, "both"); }
      };
      function turn(i) {
        const l = lines[i];
        holding = true;
        caption(-1); shown = -2;
        panel.innerHTML = `<div class="g-count g-turn">Đến lượt bạn</div>
          <div class="g-card"><div class="en">${esc(l.en)}</div><div class="vi">${esc(l.vi)}</div></div>
          ${main("Mình nói xong rồi", "go")}<button class="g-link" data-act="help">Nghe gợi ý</button>`;
        on({
          go: () => { const [, b] = span(i); resume(Math.min(b, lesson.duration)); },
          help: () => say(i),
        });
      }
      resume(0);
    }
  }

  function recallStep() {
    let n = 0, good = 0;
    findFollowing();
    function ask() {
      const i = practice[n], l = lines[i];
      caption(-1);
      $("stage").classList.add("veiled");
      panel.innerHTML = `${head()}<div class="g-count">Câu ${n + 1}/${practice.length}</div>
        <div class="g-card">${who(l)}<div class="vi big">${esc(l.vi || l.en)}</div></div>
        ${main("Xem đáp án", "show")}<button class="g-link" data-act="hint">Gợi ý chữ đầu</button>`;
      on({
        show: () => reveal(i),
        hint: (b) => {
          panel.querySelector(".g-card").insertAdjacentHTML("beforeend", `<div class="tip">${esc(l.en.split(/\s+/).map((w) => w[0] + "…").join(" "))}</div>`);
          b.remove();
        },
      });
    }
    function reveal(i) {
      const l = lines[i];
      $("stage").classList.remove("veiled");
      panel.innerHTML = `<div class="g-count">Câu ${n + 1}/${practice.length}</div>
        <div class="g-card"><div class="en">${esc(l.en)}</div><div class="vi">${esc(l.vi)}</div></div>
        <div class="bar g-center"><button data-act="hear">▶ Nghe lại</button>${star(i)}</div>
        ${main("Mình nói được", "ok")}<button class="g-link" data-act="later">Chưa nhớ, lưu để ôn</button>`;
      const advance = () => { halt(); if (++n < practice.length) ask(); else finish(); };
      on({
        hear: () => say(i),
        ok: () => { good++; advance(); },
        later: () => { if (!Progress.isSaved(id, l)) Progress.toggle(lesson, l); advance(); },
      });
      say(i);
    }
    function finish() {
      panel.innerHTML = `<h2>Bạn tự nói được ${good}/${practice.length} câu</h2>${main("Hoàn thành cảnh này", "next")}`;
      on({ next });
    }
    ask();
  }

  async function complete() {
    halt();
    $("stage").classList.remove("veiled");
    caption(-1);
    drawSteps();
    panel.innerHTML = `<h2>🎉 Xong cảnh "${esc(lesson.title)}"</h2><p class="g-scene">Bạn đã đi từ nghe hiểu đến tự nói.</p><div id="gNext"></div>`;
    const following = await findFollowing();
    const slot = $("gNext");
    if (!slot) return;
    slot.innerHTML = following
      ? `<a class="btn primary g-main" href="/learn/${encodeURIComponent(following.id)}">Cảnh tiếp theo: ${esc(following.title)}</a>`
      : `<a class="btn primary g-main" href="/">Về trang chủ</a>`;
  }

  // Requested when the last step opens, so the link is ready by the time it is needed.
  let followingRequest = null;
  function findFollowing() {
    followingRequest ??= api(`/api/films/${encodeURIComponent(lesson.film_id)}`)
      .then((items) => { items.sort(byOrder); return items[items.findIndex((l) => l.id === id) + 1] || null; })
      .catch(() => { followingRequest = null; return null; });
    return followingRequest;
  }

  window.addEventListener("pagehide", halt);
  go(step);
}

function todayPanel(lessons) {
  const data = Progress.read();
  const known = new Map(lessons.map((l) => [l.id, l]));
  const last = data.last && known.get(data.last.id);
  const saved = Object.entries(data.saved).filter(([, s]) => known.has(s.lesson)).sort((a, b) => b[1].at - a[1].at);
  if (!last && !saved.length) return "";
  const done = last ? (data.lessons[last.id]?.done || []).length : 0;
  return `<section class="panel today">
    ${last ? `<div class="label">Học tiếp</div><h2>${esc(last.title)}</h2><div class="label">${esc(last.film_title)} · đã xong ${done}/${STEPS.length} bước</div>
      <a class="btn primary g-main" href="/learn/${encodeURIComponent(last.id)}">Học tiếp</a>` : ""}
    ${saved.length ? `<details class="g-saved"${last ? "" : " open"}><summary>Câu đã lưu (${saved.length})</summary>
      ${saved.map(([k, s]) => `<div class="row"><a class="crumb" href="/learn/${encodeURIComponent(s.lesson)}?line=${encodeURIComponent(s.line)}">${esc(s.en)}<small>${esc(s.vi)}</small></a><button data-forget="${esc(k)}" aria-label="Bỏ lưu">✕</button></div>`).join("")}</details>` : ""}
  </section>`;
}
