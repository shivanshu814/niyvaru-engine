"use strict";

// Niyvaru Studio: submits a prompt and renders the job's live event stream.
// Every string from the server goes through textContent, never innerHTML.

const STAGES = [
  ["director", "Director"],
  ["route", "Route"],
  ["plan", "Shot plan"],
  ["keyframes", "Keyframes"],
  ["clips", "Clips"],
  ["compose", "Final cut"],
];
const EXAMPLES = [
  "Walk from Address Jabal Omar in Makkah to King Fahd Gate at golden hour, pilgrims in white ihram",
  "Eiffel Tower to the Louvre on a misty morning",
  "Shibuya Crossing to Meiji Shrine in Tokyo at dusk",
  "Gamla stan to Skansen in Stockholm, winter afternoon",
];

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
};
const fmt = (s) => {
  if (s === null || s === undefined || !Number.isFinite(s)) return "";
  s = Math.max(0, Math.round(s));
  const m = Math.floor(s / 60);
  return m ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${s}s`;
};
const nowS = () => Date.now() / 1000;

let current = null; // { id, job, stream, state }

function freshState() {
  return {
    stages: Object.fromEntries(STAGES.map(([k]) => [k, { status: "waiting", startedAt: null, elapsed: null, note: "" }])),
    shots: new Map(), // id -> { label, prompt, key: {...}, clip: {...} }
    shotOrder: [],
    jobStartedAt: null,
    jobEndedAt: null,
    jobStatus: "queued",
    output: null,
    error: "",
  };
}

// ---- API ----

async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.title || `HTTP ${res.status}`);
  return body;
}
const fileUrl = (jobId, path) =>
  `/api/jobs/${encodeURIComponent(jobId)}/files/${path.split("/").map(encodeURIComponent).join("/")}`;

// ---- job list ----

async function refreshJobs() {
  let jobs = [];
  try {
    jobs = await api("/api/jobs");
  } catch {
    return;
  }
  const list = $("jobs");
  list.replaceChildren();
  $("noJobs").hidden = jobs.length > 0;
  for (const job of jobs) {
    const li = el("li");
    const btn = el("button");
    btn.type = "button";
    if (current && current.id === job.id) btn.classList.add("active");
    btn.append(el("span", "name", job.title || job.prompt), el("span", `pill s-${job.status}`, job.status));
    btn.addEventListener("click", () => openJob(job.id));
    li.append(btn);
    list.append(li);
  }
}

// ---- open a job and follow its events ----

function openJob(id) {
  if (current && current.stream) current.stream.close();
  current = { id, state: freshState(), stream: null };
  $("empty").hidden = true;
  $("detail").hidden = false;
  $("log").replaceChildren();
  $("shots").replaceChildren();
  $("finalCard").hidden = true;
  $("jobError").hidden = true;
  $("title").textContent = "Loading";
  $("prompt-echo").textContent = "";
  history.replaceState(null, "", `#${id}`);
  renderStages();

  api(`/api/jobs/${encodeURIComponent(id)}`).then((job) => {
    if (!current || current.id !== id) return;
    current.job = job;
    $("title").textContent = job.title || "Reading the prompt";
    $("prompt-echo").textContent = job.prompt;
    const stream = new EventSource(`/api/jobs/${encodeURIComponent(id)}/events`);
    current.stream = stream;
    stream.addEventListener("progress", (msg) => {
      if (!current || current.id !== id) return;
      onEvent(JSON.parse(msg.data));
    });
    stream.addEventListener("end", () => {
      stream.close();
      refreshJobs();
    });
  }).catch((err) => {
    $("title").textContent = "Job not found";
    $("prompt-echo").textContent = String(err.message || err);
  });
  refreshJobs();
}

function onEvent(ev) {
  const st = current.state;
  appendLog(ev);

  if (ev.stage === "job") {
    if (ev.status === "started") st.jobStartedAt = ev.ts;
    if (ev.status === "done" || ev.status === "failed") {
      st.jobEndedAt = ev.ts;
      st.jobStatus = ev.status;
      if (ev.status === "done") st.output = ev.artifact;
      if (ev.status === "failed") st.error = ev.message;
      refreshJobs();
      refreshTitle();
    } else {
      st.jobStatus = ev.status === "started" ? "running" : ev.status;
    }
    renderHead();
    renderFinal();
    return;
  }

  const stage = st.stages[ev.stage];
  if (ev.shot) {
    onShotEvent(ev);
  } else if (stage) {
    if (ev.status === "started") {
      stage.status = "started";
      stage.startedAt = ev.ts;
      stage.elapsed = null;
    } else {
      stage.status = ev.status;
      stage.elapsed = ev.elapsed_s;
    }
    if (ev.message) stage.note = ev.message;
    if (ev.stage === "plan" && (ev.status === "done" || ev.status === "skipped")) loadShots();
    if (ev.stage === "director" && ev.status === "done") refreshTitle();
  }
  renderStages();
}

function onShotEvent(ev) {
  const st = current.state;
  if (!st.shots.has(ev.shot)) {
    st.shots.set(ev.shot, { label: `Shot ${ev.shot}`, prompt: "", key: {}, clip: {} });
    st.shotOrder.push(ev.shot);
  }
  const slot = ev.stage === "keyframes" ? st.shots.get(ev.shot).key : st.shots.get(ev.shot).clip;
  slot.status = ev.status;
  if (ev.status === "started") {
    slot.startedAt = ev.ts;
    slot.note = ev.message;
  } else {
    slot.elapsed = ev.elapsed_s;
    if (ev.artifact) slot.artifact = ev.artifact;
    if (ev.message) slot.note = ev.message;
  }
  // The stage card summarises its shots.
  const stage = st.stages[ev.stage];
  if (stage.startedAt === null) stage.startedAt = ev.ts;
  const slots = st.shotOrder.map((id) => (ev.stage === "keyframes" ? st.shots.get(id).key : st.shots.get(id).clip));
  const finished = slots.filter((s) => ["done", "skipped", "fallback"].includes(s.status)).length;
  const total = Math.max(st.shotOrder.length, finished);
  stage.note = `${finished} of ${total}`;
  if (ev.status === "failed") stage.status = "failed";
  else if (finished === total && total > 0) {
    stage.status = slots.some((s) => s.status === "fallback") ? "fallback" : "done";
    stage.elapsed = ev.ts - stage.startedAt;
  } else stage.status = "started";
  renderShot(ev.shot);
}

async function refreshTitle() {
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(current.id)}`);
    if (job.title) $("title").textContent = job.title;
    current.job = job;
  } catch {
    /* keep the old title */
  }
}

async function loadShots() {
  const id = current.id;
  await refreshTitle();
  let project;
  try {
    project = await api(fileUrl(id, "project.json"));
  } catch {
    return;
  }
  if (!current || current.id !== id) return;
  const st = current.state;
  for (const shot of project.shots) {
    if (!st.shots.has(shot.id)) {
      st.shots.set(shot.id, { label: shot.label, prompt: shot.image_prompt, key: {}, clip: {} });
      st.shotOrder.push(shot.id);
    } else {
      Object.assign(st.shots.get(shot.id), { label: shot.label, prompt: shot.image_prompt });
    }
  }
  st.shotOrder.sort();
  $("shotCount").textContent = `(${st.shotOrder.length}, ${Math.round(project.route.distance_m)} m walk)`;
  for (const sid of st.shotOrder) renderShot(sid);
}

// ---- rendering ----

function renderHead() {
  const st = current.state;
  const pill = $("status");
  pill.className = `pill s-${st.jobStatus}`;
  pill.textContent = st.jobStatus;
  tick();
  if (st.error) {
    $("jobError").hidden = false;
    $("jobError").textContent = st.error;
  }
}

function renderStages() {
  const list = $("stages");
  list.replaceChildren();
  for (const [key, name] of STAGES) {
    const stage = current.state.stages[key];
    const li = el("li", `s-${stage.status}`);
    li.dataset.stage = key;
    const label = { waiting: "waiting", started: "working", done: "done", skipped: "kept", failed: "failed", fallback: "fallback" }[stage.status] || stage.status;
    li.append(el("div", "name", name), el("div", `state s-${stage.status}`, label));
    const meta = el("div", "meta", stage.note);
    const time = el("div", "meta timer-cell");
    if (stage.status === "started" && stage.startedAt) time.dataset.since = stage.startedAt;
    else time.textContent = fmt(stage.elapsed);
    li.append(meta, time);
    list.append(li);
  }
  $("shotsWaiting").hidden = current.state.shotOrder.length > 0;
}

function placeholder(slot, what) {
  const p = el("div", "placeholder");
  if (slot.status === "started") {
    p.classList.add("busy");
    const t = el("span");
    t.dataset.since = slot.startedAt;
    t.dataset.prefix = `${what} `;
    p.append(t);
  } else if (slot.status === "failed") {
    p.classList.add("error");
    p.textContent = slot.note || "failed";
  } else {
    p.textContent = `${what}: waiting`;
  }
  return p;
}

function renderShot(sid) {
  const shot = current.state.shots.get(sid);
  let card = document.querySelector(`.shot[data-id="${CSS.escape(sid)}"]`);
  if (!card) {
    card = el("article", "shot");
    card.dataset.id = sid;
    const grid = $("shots");
    const after = [...grid.children].find((c) => c.dataset.id > sid);
    grid.insertBefore(card, after || null);
  }
  card.replaceChildren();

  const label = el("div", "label");
  label.append(el("b", "", `${sid}  ${shot.label}`));
  const badge = shot.clip.status === "fallback" ? "stills fallback" : shot.clip.status || shot.key.status || "waiting";
  label.append(el("span", `pill s-${shot.clip.status || shot.key.status || "queued"}`, badge));
  card.append(label);

  const media = el("div", "media");
  if (shot.clip.artifact && ["done", "fallback", "skipped"].includes(shot.clip.status)) {
    const v = el("video");
    v.src = fileUrl(current.id, shot.clip.artifact);
    v.muted = true;
    v.loop = true;
    v.autoplay = true;
    v.playsInline = true;
    if (shot.key.artifact) v.poster = fileUrl(current.id, shot.key.artifact);
    media.append(v);
  } else if (shot.key.artifact && ["done", "skipped"].includes(shot.key.status)) {
    const img = el("img");
    img.alt = shot.label;
    img.src = fileUrl(current.id, shot.key.artifact);
    media.append(img);
    if (shot.clip.status === "started" || shot.clip.status === "failed") media.append(placeholder(shot.clip, "animating"));
  } else {
    media.append(placeholder(shot.key, "rendering image"));
  }
  card.append(media);

  const tabs = el("div", "tabs");
  tabs.append(
    el("span", "", `Image ${shot.key.elapsed !== undefined ? fmt(shot.key.elapsed) : shot.key.status === "started" ? "..." : "-"}`),
    el("span", "", `Clip ${shot.clip.elapsed !== undefined ? fmt(shot.clip.elapsed) : shot.clip.status === "started" ? "..." : "-"}`),
  );
  card.append(tabs);

  if (shot.prompt) {
    const details = el("details", "prompt-text");
    details.append(el("summary", "", "Prompt"), el("div", "", shot.prompt));
    card.append(details);
  }
  if (shot.clip.status === "fallback" && shot.clip.note) card.append(el("div", "prompt-text", shot.clip.note));
}

function renderFinal() {
  const st = current.state;
  if (!st.output) return;
  const url = fileUrl(current.id, st.output);
  $("finalCard").hidden = false;
  if ($("final").getAttribute("src") !== url) $("final").src = url;
  $("download").href = url;
}

function appendLog(ev) {
  const li = el("li");
  const time = new Date(ev.ts * 1000).toLocaleTimeString([], { hour12: false });
  const what = [ev.shot ? `shot ${ev.shot}` : "", ev.message || "", ev.elapsed_s != null ? `(${fmt(ev.elapsed_s)})` : ""]
    .filter(Boolean)
    .join(" ");
  li.append(el("span", "t", time), el("span", "", ev.stage), el("span", `s-${ev.status}`, ev.status), el("span", "", what));
  const log = $("log");
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 8;
  log.append(li);
  if (atBottom) log.scrollTop = log.scrollHeight;
}

// Live timers: one interval updates every element that carries a start time.
function tick() {
  if (!current) return;
  const st = current.state;
  const total = st.jobStartedAt ? (st.jobEndedAt || nowS()) - st.jobStartedAt : null;
  $("total").textContent = total === null ? "" : fmt(total);
  for (const node of document.querySelectorAll("[data-since]")) {
    node.textContent = `${node.dataset.prefix || ""}${fmt(nowS() - Number(node.dataset.since))}`;
  }
}
setInterval(tick, 1000);

// ---- composer ----

function setupComposer() {
  const examples = $("examples");
  for (const text of EXAMPLES) {
    const b = el("button", "", text.length > 38 ? `${text.slice(0, 36)}...` : text);
    b.type = "button";
    b.title = text;
    b.addEventListener("click", () => {
      $("prompt").value = text;
      $("prompt").focus();
    });
    examples.append(b);
  }

  $("composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    const prompt = $("prompt").value.trim();
    const error = $("formError");
    error.hidden = true;
    if (prompt.length < 3) {
      error.textContent = "Describe the walk in a few words.";
      error.hidden = false;
      return;
    }
    $("go").disabled = true;
    try {
      const job = await api("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt, video_model: $("model").value }),
      });
      openJob(job.id);
    } catch (err) {
      error.textContent = String(err.message || err);
      error.hidden = false;
    } finally {
      $("go").disabled = false;
    }
  });
}

setupComposer();
refreshJobs();
const fromHash = location.hash.slice(1);
if (/^[0-9a-f]{12}$/.test(fromHash)) openJob(fromHash);
setInterval(refreshJobs, 10000);
