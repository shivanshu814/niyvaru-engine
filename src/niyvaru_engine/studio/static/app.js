"use strict";

// Niyvaru Studio. Submits a prompt and renders the job's live event stream.
// Every string from the server is set with textContent, never innerHTML.

const STEPS = [
  ["director", "Director"],
  ["route", "Route"],
  ["plan", "Storyboard"],
  ["keyframes", "Images"],
  ["clips", "Clips"],
  ["compose", "Final cut"],
];
const EXAMPLES = [
  "From Address Jabal Omar in Makkah to King Fahd Gate at golden hour, pilgrims in white ihram",
  "Eiffel Tower to the Louvre on a misty morning",
  "Shibuya Crossing to Meiji Shrine in Tokyo at dusk",
  "Gamla stan to Skansen in Stockholm on a snowy afternoon",
];
// Typical durations on this setup, used for the ETA until real timings arrive.
const TYPICAL_S = { keyframes: 175, clips: { wan: 75, ltx: 45, stills: 4 }, compose: 10 };
const FINISHED = new Set(["done", "skipped", "fallback"]);

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
};
const fmt = (s) => {
  if (s === null || s === undefined || !Number.isFinite(s)) return "";
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h) return `${h}h ${String(m).padStart(2, "0")}m`;
  return m ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`;
};
const nowS = () => Date.now() / 1000;
const api = async (path, options) => {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.title || `Request failed (${res.status})`);
  return body;
};
const fileUrl = (jobId, path) =>
  `/api/jobs/${encodeURIComponent(jobId)}/files/${path.split("/").map(encodeURIComponent).join("/")}`;

let current = null;
let config = { token_required: false };
const TOKEN_KEY = "niyvaru.hf_token";
const JOBS_KEY = "niyvaru.jobs";
const myJobs = () => {
  try {
    return JSON.parse(localStorage.getItem(JOBS_KEY) || "[]").filter((id) => /^[0-9a-f]{12}$/.test(id));
  } catch {
    return [];
  }
};
const rememberJob = (id) => localStorage.setItem(JOBS_KEY, JSON.stringify([id, ...myJobs().filter((x) => x !== id)].slice(0, 30)));

function newState(job) {
  return {
    job,
    steps: Object.fromEntries(STEPS.map(([k]) => [k, { status: "waiting", startedAt: null, elapsed: null, note: "" }])),
    shots: new Map(),
    projectLoaded: false,
    jobStartedAt: null,
    jobEndedAt: null,
    status: job.status,
    output: job.output,
    error: job.error,
    focus: null, // shot id the person clicked, or null to follow the live work
    latest: null, // { shot, kind } of the newest finished artifact
    active: null, // { shot, kind, startedAt } currently rendering
  };
}

function shot(st, id) {
  if (!st.shots.has(id)) st.shots.set(id, { id, label: `Shot ${id}`, prompt: "", key: {}, clip: {} });
  return st.shots.get(id);
}
const orderedShots = (st) => [...st.shots.values()].sort((a, b) => a.id.localeCompare(b.id));

// ---------- recent videos ----------

let recentRequest = 0;
async function refreshRecent() {
  const ticket = ++recentRequest;
  let jobs;
  try {
    const ids = myJobs();
    if (config.token_required && ids.length === 0) jobs = [];
    else jobs = await api(config.token_required ? `/api/jobs?ids=${ids.join(",")}` : "/api/jobs");
  } catch {
    return;
  }
  if (ticket !== recentRequest) return; // a newer refresh is on its way
  const grid = $("recent");
  grid.replaceChildren();
  const others = jobs.filter((j) => !current || j.id !== current.state.job.id);
  $("recentWrap").hidden = others.length === 0;
  for (const job of others.slice(0, 12)) {
    const card = el("button", "recent-card");
    card.type = "button";
    const thumb = el("div", "thumb");
    if (job.slug) {
      const img = el("img");
      img.alt = "";
      img.loading = "lazy";
      img.src = fileUrl(job.id, "keyframes/01.png");
      img.addEventListener("error", () => img.remove());
      thumb.append(img);
    }
    const meta = el("div", "meta");
    meta.append(el("b", "", job.title || job.prompt), el("span", `chip ${job.status}`, job.status));
    card.append(thumb, meta);
    card.addEventListener("click", () => openJob(job.id));
    grid.append(card);
  }
}

// ---------- open and follow a job ----------

async function openJob(id) {
  if (current && current.stream) current.stream.close();
  let job;
  try {
    job = await api(`/api/jobs/${encodeURIComponent(id)}`);
  } catch (err) {
    showFormError(String(err.message || err));
    return;
  }
  current = { stream: null, state: newState(job) };
  document.body.classList.add("has-job");
  $("job").hidden = false;
  $("log").replaceChildren();
  $("board").replaceChildren();
  $("jobError").hidden = true;
  $("facts").hidden = true;
  $("finalActions").hidden = true;
  $("title").textContent = job.title || "Reading your prompt";
  $("promptEcho").textContent = job.prompt;
  $("eyebrow").textContent = `${modelName(job.video_model)} video`;
  history.replaceState(null, "", `#${id}`);
  renderAll();
  refreshRecent();
  if (job.slug) loadProject();

  const stream = new EventSource(`/api/jobs/${encodeURIComponent(id)}/events`);
  current.stream = stream;
  stream.addEventListener("progress", (msg) => {
    if (current && current.state.job.id === id) onEvent(JSON.parse(msg.data));
  });
  stream.addEventListener("end", () => {
    stream.close();
    refreshRecent();
  });
}

const modelName = (m) => ({ wan: "Wan 2.2", ltx: "LTX", stills: "Stills" })[m] || m;

function onEvent(ev) {
  const st = current.state;
  appendLog(ev);
  if (ev.stage === "job") {
    if (ev.status === "started") {
      st.jobStartedAt = ev.ts;
      st.status = "running";
    } else if (ev.status === "done" || ev.status === "failed") {
      st.jobEndedAt = ev.ts;
      st.status = ev.status;
      if (ev.status === "done") {
        st.output = ev.artifact;
        st.focus = null; // show the finished film, not the last shot someone clicked
      } else st.error = ev.message;
      st.active = null;
      refreshAccount();
      refreshJob();
      refreshRecent();
    }
  } else if (ev.shot) {
    onShotEvent(ev);
  } else if (st.steps[ev.stage]) {
    const step = st.steps[ev.stage];
    step.status = ev.status;
    if (ev.status === "started") {
      step.startedAt = ev.ts;
      step.elapsed = null;
      st.active = { stage: ev.stage, startedAt: ev.ts, message: ev.message };
    } else {
      step.elapsed = ev.elapsed_s;
    }
    if (ev.message) step.note = ev.message;
    if (ev.stage === "director" && ev.status === "done") refreshJob();
    if (ev.stage === "plan" && FINISHED.has(ev.status)) loadProject();
  }
  renderAll();
}

function onShotEvent(ev) {
  const st = current.state;
  const s = shot(st, ev.shot);
  const kind = ev.stage === "keyframes" ? "key" : "clip";
  const slot = s[kind];
  slot.status = ev.status;
  if (ev.status === "started") {
    slot.startedAt = ev.ts;
    st.active = { shot: ev.shot, kind, startedAt: ev.ts };
  } else {
    slot.elapsed = ev.elapsed_s;
    if (ev.artifact) slot.artifact = ev.artifact;
    if (ev.message) slot.note = ev.message;
    if (FINISHED.has(ev.status) && slot.artifact) st.latest = { shot: ev.shot, kind };
    if (st.active && st.active.shot === ev.shot && st.active.kind === kind) st.active = null;
  }
  const step = st.steps[ev.stage];
  if (step.startedAt === null) step.startedAt = ev.ts;
  const slots = orderedShots(st).map((x) => x[kind]);
  const finished = slots.filter((x) => FINISHED.has(x.status)).length;
  step.note = `${finished} of ${slots.length}`;
  if (ev.status === "failed") step.status = "failed";
  else if (st.projectLoaded && finished === slots.length) {
    step.status = slots.some((x) => x.status === "fallback") ? "fallback" : "done";
    step.elapsed = ev.ts - step.startedAt;
  } else step.status = "started";
}

async function refreshJob() {
  const id = current.state.job.id;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(id)}`);
    if (!current || current.state.job.id !== id) return;
    current.state.job = job;
    if (job.title) $("title").textContent = job.title;
    if (job.slug && !current.state.projectLoaded) loadProject();
  } catch {
    /* keep what is shown */
  }
}

async function loadProject(attempt = 0) {
  const st = current.state;
  const id = st.job.id;
  if (!st.job.slug) {
    await refreshJob();
    if (!current.state.job.slug) return;
  }
  let project;
  try {
    project = await api(fileUrl(id, "project.json"));
  } catch {
    if (attempt < 5) setTimeout(() => current && current.state.job.id === id && loadProject(attempt + 1), 1500);
    return;
  }
  if (!current || current.state.job.id !== id) return;
  for (const p of project.shots) Object.assign(shot(st, p.id), { label: p.label, prompt: p.image_prompt });
  st.projectLoaded = true;
  st.route = project.route;
  $("facts").hidden = false;
  $("fFrom").textContent = project.origin.name;
  $("fTo").textContent = project.destination.name;
  const km = project.route.distance_m >= 1000 ? `${(project.route.distance_m / 1000).toFixed(1)} km` : `${Math.round(project.route.distance_m)} m`;
  $("fWalk").textContent = `${km}, about ${Math.max(1, Math.round(project.route.duration_s / 60))} min`;
  $("fShots").textContent = String(project.shots.length);
  for (const [kind, stage] of [["key", "keyframes"], ["clip", "clips"]]) {
    const step = st.steps[stage];
    if (step.status === "waiting") continue;
    const slots = orderedShots(st).map((x) => x[kind]);
    const finished = slots.filter((x) => FINISHED.has(x.status)).length;
    step.note = `${finished} of ${slots.length}`;
  }
  renderAll();
}

// ---------- rendering ----------

function renderAll() {
  renderHead();
  renderSteps();
  renderScreen();
  renderBoard();
}

function renderHead() {
  const st = current.state;
  const chip = $("status");
  chip.className = `chip ${st.status}`;
  chip.textContent = { queued: "In queue", running: "Making", done: "Ready", failed: "Stopped" }[st.status] || st.status;
  const banner = $("jobError");
  banner.hidden = !st.error;
  banner.textContent = st.error ? `Stopped: ${st.error}` : "";
  tick();
}

function renderSteps() {
  const st = current.state;
  const list = $("steps");
  list.replaceChildren();
  for (const [key, name] of STEPS) {
    const step = st.steps[key];
    const li = el("li", step.status);
    li.append(el("span", "name", name));
    const sub = el("span", "sub");
    if (step.status === "started") {
      sub.dataset.since = step.startedAt;
      if (step.note && /of/.test(step.note)) sub.dataset.prefix = `${step.note}, `;
    } else if (step.status === "waiting") {
      sub.textContent = "";
    } else {
      const label = step.status === "fallback" ? "stills fallback" : step.status === "skipped" ? "kept" : fmt(step.elapsed);
      sub.textContent = step.note && /of/.test(step.note) && step.status !== "failed" ? label : label || step.status;
    }
    li.title = step.note || "";
    li.append(sub);
    list.append(li);
  }
}

function renderScreen() {
  const st = current.state;
  const img = $("screenImg");
  const vid = $("screenVideo");
  const fin = $("finalVideo");
  const empty = $("screenEmpty");
  const caption = $("screenCaption");
  let showImg = null;
  let showVid = null;
  let captionTitle = "";
  let captionSub = "";

  if (st.focus === null && st.status === "done" && st.output) {
    const url = fileUrl(st.job.id, st.output);
    if (fin.getAttribute("src") !== url) fin.src = url;
    fin.hidden = false;
    img.hidden = vid.hidden = empty.hidden = caption.hidden = true;
    $("finalActions").hidden = false;
    $("download").href = `${url}?download=1`;
    $("playFinal").hidden = true;
    $("finalNote").textContent = `Made in ${fmt(st.jobEndedAt - st.jobStartedAt)}. Scenery is AI-generated; the route is real.`;
    return;
  }
  fin.hidden = true;
  if (!fin.paused) fin.pause();
  $("finalActions").hidden = !(st.status === "done" && st.output);
  $("playFinal").hidden = false;
  if (st.output) $("download").href = `${fileUrl(st.job.id, st.output)}?download=1`;

  const pick = st.focus !== null ? { shot: st.focus } : st.latest;
  if (pick) {
    const s = st.shots.get(pick.shot);
    if (s) {
      if (s.clip.artifact && FINISHED.has(s.clip.status) && pick.kind !== "key") showVid = fileUrl(st.job.id, s.clip.artifact);
      else if (s.key.artifact && FINISHED.has(s.key.status)) showImg = fileUrl(st.job.id, s.key.artifact);
      captionTitle = `${s.id}  ${s.label}`;
    }
  }
  if (st.active && st.active.shot) {
    const a = st.shots.get(st.active.shot);
    captionSub = `Now ${st.active.kind === "key" ? "painting" : "animating"} shot ${st.active.shot}${a ? `, ${a.label}` : ""}`;
  } else if (st.active && st.active.stage) {
    captionSub = { director: "The director is reading", route: "Finding the real route", plan: "Writing the storyboard", compose: "Cutting the final video" }[st.active.stage] || "";
  }

  if (showVid) {
    if (vid.getAttribute("src") !== showVid) vid.src = showVid;
    vid.hidden = false;
    img.hidden = true;
  } else if (showImg) {
    if (img.getAttribute("src") !== showImg) img.src = showImg;
    img.hidden = false;
    vid.hidden = true;
  } else {
    img.hidden = vid.hidden = true;
  }
  const hasPicture = Boolean(showVid || showImg);
  empty.hidden = hasPicture;
  $("screenMsg").textContent =
    st.status === "failed" ? "Stopped" : st.status === "queued" ? "Waiting for the previous video to finish" : captionSub || "Getting ready";
  caption.hidden = !hasPicture;
  caption.replaceChildren();
  if (hasPicture) {
    const left = el("div");
    left.append(el("b", "", captionTitle), el("span", "", showVid ? "Clip" : "Image"));
    caption.append(left, el("span", "", captionSub));
  }
}

function renderBoard() {
  const st = current.state;
  const board = $("board");
  const shots = orderedShots(st);
  $("boardEmpty").hidden = shots.length > 0;
  const existing = new Map([...board.children].map((c) => [c.dataset.id, c]));
  for (const s of shots) {
    let card = existing.get(s.id);
    const signature = JSON.stringify([s.label, s.key.status, s.key.artifact, s.clip.status, s.clip.artifact, st.focus === s.id]);
    if (card && card.dataset.sig === signature) continue;
    const fresh = buildFrame(s, st);
    fresh.dataset.sig = signature;
    if (card) card.replaceWith(fresh);
    else board.append(fresh);
  }
}

function buildFrame(s, st) {
  const card = el("article", `frame${st.focus === s.id ? " selected" : ""}`);
  card.dataset.id = s.id;
  card.tabIndex = 0;
  card.title = s.prompt;
  const pickThis = () => {
    st.focus = st.focus === s.id ? null : s.id;
    renderScreen();
    renderBoard();
    $("screen").scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  card.addEventListener("click", pickThis);
  card.addEventListener("keydown", (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), pickThis()));

  const thumb = el("div", "thumb");
  if (s.clip.artifact && FINISHED.has(s.clip.status)) {
    const v = el("video");
    v.src = fileUrl(st.job.id, s.clip.artifact);
    v.muted = v.loop = v.autoplay = v.playsInline = true;
    thumb.append(v);
  } else if (s.key.artifact && FINISHED.has(s.key.status)) {
    const img = el("img");
    img.alt = s.label;
    img.src = fileUrl(st.job.id, s.key.artifact);
    thumb.append(img);
    if (s.clip.status === "started") thumb.append(waiting(s.clip, "Animating"));
  } else {
    thumb.append(waiting(s.key, "Painting"));
  }
  thumb.append(el("span", "num", s.id));

  const body = el("div", "frame-body");
  const title = el("div", "frame-title");
  const state = s.clip.status || s.key.status || "queued";
  const label = { started: "working", done: "done", skipped: "done", fallback: "stills", failed: "failed", queued: "waiting" }[state] || state;
  title.append(el("b", "", s.label), el("span", `chip ${state}`, label));
  const times = el("div", "frame-times");
  times.append(timing("Image", s.key), timing("Clip", s.clip));
  body.append(title, times);
  if (s.clip.status === "fallback") body.append(el("div", "frame-note", "Free GPU quota used up, made with a slow push-in"));
  if (s.key.status === "failed" || s.clip.status === "failed") body.append(el("div", "frame-note error", s.key.note || s.clip.note || "failed"));
  card.append(thumb, body);
  return card;
}

function waiting(slot, verb) {
  const box = el("div", "wait");
  if (slot.status === "started") {
    box.classList.add("busy");
    const t = el("span");
    t.dataset.since = slot.startedAt;
    t.dataset.prefix = `${verb}  `;
    box.append(t);
  } else if (slot.status === "failed") {
    box.textContent = "Failed";
  } else {
    box.textContent = "Waiting";
  }
  return box;
}

function timing(name, slot) {
  const span = el("span");
  if (slot.status === "started") {
    span.dataset.since = slot.startedAt;
    span.dataset.prefix = `${name} `;
  } else if (slot.elapsed !== undefined && slot.elapsed !== null) {
    span.textContent = `${name} ${fmt(slot.elapsed)}`;
  } else {
    span.textContent = `${name} -`;
  }
  return span;
}

function appendLog(ev) {
  const li = el("li");
  const time = new Date(ev.ts * 1000).toLocaleTimeString([], { hour12: false });
  const what = [ev.shot ? `shot ${ev.shot}` : "", ev.message || "", ev.elapsed_s != null ? `(${fmt(ev.elapsed_s)})` : ""]
    .filter(Boolean)
    .join("  ");
  li.append(el("span", "t", time), el("span", "", ev.stage), el("span", ev.status, ev.status), el("span", "", what));
  const log = $("log");
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  log.append(li);
  if (atBottom) log.scrollTop = log.scrollHeight;
  $("logCount").textContent = `${log.children.length} events`;
}

// ETA from real timings where available, typical ones otherwise.
function eta(st) {
  if (st.status !== "running" || !st.projectLoaded) return null;
  const shots = orderedShots(st);
  const avg = (kind, fallback) => {
    const done = shots.map((s) => s[kind]).filter((x) => x.status === "done" && x.elapsed);
    return done.length ? done.reduce((a, x) => a + x.elapsed, 0) / done.length : fallback;
  };
  const keyAvg = avg("key", TYPICAL_S.keyframes);
  const clipAvg = avg("clip", TYPICAL_S.clips[st.job.video_model] || 60);
  let left = 0;
  for (const s of shots) {
    if (!FINISHED.has(s.key.status)) left += s.key.status === "started" ? Math.max(5, keyAvg - (nowS() - s.key.startedAt)) : keyAvg;
    if (!FINISHED.has(s.clip.status)) left += s.clip.status === "started" ? Math.max(3, clipAvg - (nowS() - s.clip.startedAt)) : clipAvg;
  }
  if (!FINISHED.has(st.steps.compose.status)) left += TYPICAL_S.compose;
  return left;
}

function tick() {
  if (!current) return;
  const st = current.state;
  const total = st.jobStartedAt ? (st.jobEndedAt || nowS()) - st.jobStartedAt : null;
  $("total").textContent = total === null ? "" : fmt(total);
  const left = eta(st);
  $("eta").textContent = left === null ? (st.status === "queued" ? "waiting in line" : "") : `about ${fmt(left)} left`;
  for (const node of document.querySelectorAll("[data-since]")) {
    node.textContent = `${node.dataset.prefix || ""}${fmt(nowS() - Number(node.dataset.since))}`;
  }
}
setInterval(tick, 1000);

// ---------- composer ----------

function showFormError(text) {
  $("formError").textContent = text;
  $("formError").hidden = !text;
}

function setupComposer() {
  for (const text of EXAMPLES) {
    const b = el("button", "", text.length > 46 ? `${text.slice(0, 44).trim()}...` : text);
    b.type = "button";
    b.title = text;
    b.addEventListener("click", () => {
      $("prompt").value = text;
      $("prompt").focus();
    });
    $("examples").append(b);
  }
  $("prompt").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("composer").requestSubmit();
    }
  });
  $("composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    const prompt = $("prompt").value.trim();
    showFormError("");
    if (prompt.length < 3) return showFormError("Describe the walk in a few words.");
    const token = $("token").value.trim();
    if (config.token_required && !/^hf_[A-Za-z0-9]{20,80}$/.test(token)) {
      $("token").focus();
      return showFormError("Paste your Hugging Face token first. It starts with hf_.");
    }
    $("go").disabled = true;
    try {
      const model = document.querySelector('input[name="model"]:checked').value;
      const payload = { prompt, video_model: model };
      if (token) payload.hf_token = token;
      const job = await api("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (token && $("remember").checked) localStorage.setItem(TOKEN_KEY, token);
      else localStorage.removeItem(TOKEN_KEY);
      rememberJob(job.id);
      $("prompt").value = "";
      await openJob(job.id);
    } catch (err) {
      showFormError(String(err.message || err));
    } finally {
      $("go").disabled = false;
    }
  });
  $("playFinal").addEventListener("click", () => {
    if (!current) return;
    current.state.focus = null;
    renderScreen();
    renderBoard();
    $("screen").scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
  $("home").addEventListener("click", (e) => {
    e.preventDefault();
    if (current && current.stream) current.stream.close();
    current = null;
    document.body.classList.remove("has-job");
    $("job").hidden = true;
    history.replaceState(null, "", "/");
    refreshRecent();
    refreshAccount();
  });
}

// ---------- Hugging Face account and free GPU time ----------

let accountTicket = 0;
async function refreshAccount() {
  const token = $("token").value.trim();
  const box = $("account");
  if (config.token_required && !/^hf_[A-Za-z0-9]{20,80}$/.test(token)) {
    box.hidden = true;
    return;
  }
  const ticket = ++accountTicket;
  let acc;
  try {
    acc = await api("/api/account", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(token ? { hf_token: token } : {}),
    });
  } catch (err) {
    if (ticket !== accountTicket) return;
    box.hidden = false;
    $("accName").textContent = "Token not accepted";
    $("accPlan").textContent = "";
    $("accLine").textContent = String(err.message || err);
    $("accBar").style.width = "0";
    $("accWarn").hidden = true;
    return;
  }
  if (ticket !== accountTicket) return;
  renderAccount(acc);
}

function renderAccount(acc) {
  $("account").hidden = false;
  $("accName").textContent = acc.name || "Hugging Face account";
  $("accPlan").textContent = acc.is_pro ? "PRO" : "Free";
  $("accPlan").className = `chip ${acc.is_pro ? "done" : ""}`;
  const bar = $("accBar");
  const warn = $("accWarn");
  if (acc.gpu_left_s === null || acc.gpu_total_s === null) {
    $("accLine").textContent = "GPU time left could not be read for this token; rendering still works.";
    bar.style.width = "0";
    warn.hidden = true;
    return;
  }
  const pct = Math.max(0, Math.min(100, (acc.gpu_left_s / acc.gpu_total_s) * 100));
  bar.style.width = `${pct}%`;
  bar.className = pct < 10 ? "empty" : pct < 35 ? "low" : "";
  const parts = [`GPU time left today: ${fmt(acc.gpu_left_s)} of ${fmt(acc.gpu_total_s)}`];
  if (acc.runs_left !== null && acc.runs_limit !== null) parts.push(`${acc.runs_left} of ${acc.runs_limit} GPU runs left`);
  if (acc.gpu_resets_at) {
    const wait = (Date.parse(acc.gpu_resets_at) - Date.now()) / 1000;
    if (wait > 0) parts.push(`resets in ${fmt(wait)}`);
  }
  $("accLine").textContent = parts.join(", ");
  // Each image and each clip is one GPU run; an image reserves about 60 s, a Wan clip about 105 s.
  const runs = acc.runs_left ?? Infinity;
  if (!config.images_use_gpu_quota) {
    // Images render on this machine; only clips use GPU time.
    const clips = Math.min(runs, Math.floor(acc.gpu_left_s / 105));
    warn.textContent = clips < 1
      ? "No GPU time left for AI clips today: images still render here and clips become slow push-ins."
      : `Enough GPU time for about ${clips} AI clips; the rest become slow push-ins.`;
    warn.hidden = clips >= 9;
    return;
  }
  if (acc.gpu_left_s < 60 || runs < 1) {
    warn.textContent = "Not enough GPU time left today to paint images. Try after the reset, or use another account's token.";
    warn.hidden = false;
  } else if (runs < 8 || acc.gpu_left_s < 300) {
    warn.textContent = `Enough for about ${Math.min(runs, Math.floor(acc.gpu_left_s / 60))} images; clips beyond your quota become slow push-ins.`;
    warn.hidden = false;
  } else warn.hidden = true;
}

async function loadConfig() {
  try {
    config = await api("/api/config");
  } catch {
    /* local defaults */
  }
  $("tokenBox").hidden = !config.token_required;
  const saved = localStorage.getItem(TOKEN_KEY);
  if (saved) $("token").value = saved;
  let typing;
  $("token").addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(refreshAccount, 600);
  });
  refreshAccount();
}

setupComposer();
loadConfig().then(() => {
  refreshRecent();
  const fromHash = location.hash.slice(1);
  if (/^[0-9a-f]{12}$/.test(fromHash)) openJob(fromHash);
  setInterval(refreshRecent, 15000);
});
