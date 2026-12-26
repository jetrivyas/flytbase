"use strict";

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const place = (zone) => state.property?.zones?.[zone]?.label ?? String(zone).replaceAll("_", " ");
const clock = (ts) => ts.slice(11, 19);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const SEVERITY = ["INFO", "LOW", "MEDIUM", "HIGH", "CRITICAL"];
const SEV_COLOR = { CRITICAL: "#ff5f5f", HIGH: "#ff9a45", MEDIUM: "#f1d04f", LOW: "#84b8dc", INFO: "#a7b0ae" };
const RULE_NAMES = { LOITER: "Loitering", AFTER_HOURS_PRESENCE: "After-hours presence", GPS_LOSS: "GPS lost" };
const ruleName = (id) => RULE_NAMES[id] ?? id[0] + id.slice(1).toLowerCase().replaceAll("_", " ");

const state = {
  property: null, details: {}, scenario: "",
  frames: [], alerts: [], entities: [], events: [],
  idx: 0, playing: false, speed: 1, timer: null,
  clips: {},      // clip name -> tracked boxes for the video overlay
  video: null,    // the visitor's own scanned video: {clip, url, title, stills}
  uploads: {},    // frame id -> picture the visitor uploaded in this session
  focus: null,    // alert whose objects are highlighted after a click
  entityType: "",
};

// A private session per browser, so two reviewers cannot overwrite each other's replay.
const sessionId = (() => {
  const fresh = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  try {
    const id = localStorage.getItem("session") || fresh();
    localStorage.setItem("session", id);
    return id;
  } catch { return fresh(); }
})();

// The visitor's own video lives in a second session, so switching to a scenario and back never repeats the scan.
const videoSession = `${sessionId}-video`;
let activeSession = sessionId;

async function api(path, body, session = activeSession) {
  const options = { headers: { "X-Session-Id": session } };
  if (body) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const res = await fetch(path, options);
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : `The server could not process that (error ${res.status}).`);
  }
  return res.json();
}

/* ---------- Loading ---------- */

async function loadAll({ keepIndex = false } = {}) {
  const [health, scenarios, frames, alerts, entities, events] = await Promise.all([
    api("/healthz"), api("/scenarios"), api("/frames?limit=2500"), api("/alerts"), api("/entities"), api("/events"),
  ]);
  Object.assign(state, {
    property: scenarios.property, details: scenarios.details, scenario: scenarios.active_scenario,
    frames: frames.frames, alerts: alerts.alerts, entities: entities.entities, events: events.events, focus: null,
  });
  if (!keepIndex) state.idx = 0;
  state.idx = Math.min(state.idx, Math.max(0, state.frames.length - 1));
  await loadClips();
  renderHeader(health, scenarios.scenarios);
  renderAlerts(); renderEvents(); renderEntities(); renderSuggestions();
  $("scrubber").max = Math.max(0, state.frames.length - 1);
  showFrame(state.idx);
  drawTimeline();
  loadSummary();
}

async function loadClips() {
  const names = new Set(state.frames.map((f) => f.media?.clip).filter(Boolean));
  await Promise.all([...names].filter((n) => !state.clips[n]).map(async (n) => {
    state.clips[n] = await (await fetch(`/static/media/${encodeURIComponent(n)}.json`)).json();
  }));
}

async function loadSummary() {
  try { $("summary-banner").textContent = (await api("/summary")).summary; }
  catch (err) { $("summary-banner").textContent = err.message; }
}

const OWN_VIDEO = "your_video";
const clipUrl = (clip) => (state.video?.clip === clip ? state.video.url : `/static/media/${clip}.mp4`);
/** A still picture of a frame: a prepared thumbnail, a still kept from the visitor's video, or an uploaded photo. */
function stillOf(f) {
  if (f?.media?.thumb) return `/static/media/${f.media.thumb}`;
  if (f?.media && f.media.clip === state.video?.clip) return state.video.stills.get(Math.round(f.media.t * state.clips[f.media.clip].fps));
  return state.uploads[f?.frame_id];
}

function renderHeader(health, names) {
  const select = $("scenario-select");
  select.innerHTML = names.map((n) => `<option value="${esc(n)}">${esc(state.details[n].title)}</option>`).join("");
  if (state.video) select.insertAdjacentHTML("afterbegin", `<option value="${OWN_VIDEO}">Your video: ${esc(state.video.title)}</option>`);
  if (state.scenario === OWN_VIDEO) select.value = OWN_VIDEO;
  else if (!names.includes(state.scenario)) select.insertAdjacentHTML("afterbegin", `<option value="" selected>Your own frames</option>`);
  else select.value = state.scenario;
  $("scenario-about").textContent = state.scenario === OWN_VIDEO ? state.video.about : state.details[state.scenario]?.about ?? "Memory was cleared. Add frames under Test it yourself.";
  $("prop-meta").textContent = state.property.property_name;
  const live = health.llm_mode === "gemini";
  $("llm-badge").textContent = live ? "Gemini on" : "Gemini off, rules only";
  $("llm-badge").className = `mode ${live ? "on" : ""}`;
  const detector = health.detector !== "unavailable";
  $("detector-badge").textContent = detector ? "Detector on" : "Detector off";
  $("detector-badge").className = `mode ${detector ? "on" : ""}`;
  const zones = Object.entries(state.property.zones).map(([id, z]) => `<option value="${esc(id)}">${esc(z.label)}</option>`).join("");
  if (!$("inj-zone").options.length) { $("inj-zone").innerHTML = zones; $("inj-zone").value = "main_gate"; $("query-zone").insertAdjacentHTML("beforeend", zones); $("scan-zone").innerHTML = zones; $("scan-zone").value = "main_gate"; }
}

/* ---------- Stage ---------- */

const video = $("video");
const frame = () => state.frames[state.idx];
const activeAlerts = (f) => (f ? state.alerts.filter((a) => a.evidence_frame_ids.includes(f.frame_id)) : []);

function showFrame(i, { seek = true } = {}) {
  state.idx = Math.max(0, Math.min(i, state.frames.length - 1));
  const f = frame();
  $("scrubber").value = state.idx;
  $("play-toggle").textContent = state.playing ? "Pause" : "Play";
  if (!f) {
    video.hidden = true; $("still").hidden = true; $("big-play").hidden = true;
    $("narration").hidden = false; $("narration").textContent = "No frames yet.";
    $("clock").textContent = ""; $("caption").textContent = ""; $("source").textContent = "";
    renderMap(null); $("telemetry").innerHTML = "";
    return;
  }
  const clip = f.media?.clip;
  const upload = state.uploads[f.frame_id];
  video.hidden = !clip;
  $("still").hidden = !upload;
  $("narration").hidden = Boolean(clip || upload);
  if (clip) {
    const own = clip === state.video?.clip;
    if (video.dataset.clip !== clip) { video.dataset.clip = clip; video.poster = own ? "" : `/static/media/${clip}_000.jpg`; video.src = clipUrl(clip); seek = true; }
    if (seek) video.currentTime = f.media.t + 0.01;
    video.playbackRate = state.speed;
    if (state.playing && video.paused) video.play().catch(() => setPlaying(false));
  } else {
    video.pause();
    if (upload) $("still").src = upload; else $("narration").textContent = f.caption || "Empty frame: nothing was described.";
  }
  $("big-play").hidden = state.playing || state.started || !clip;
  $("source").textContent = clip ? (clip === state.video?.clip ? "Your video" : "Real drone video, VisDrone") : upload ? "Your upload" : "Simulated frame, described in text";
  $("clock").textContent = clock(f.ts);
  $("clock").title = f.ts.slice(0, 10);
  $("caption").textContent = clip || upload ? f.caption : `Frame ${f.frame_id} of ${state.frames.length}`;
  renderTelemetry(f); renderMap(f); drawOverlay(); drawTimeline(); markLiveAlerts(f);
  if ($("sync-events").checked) renderEvents();
}

function renderTelemetry(f) {
  const t = f.telemetry;
  const row = (name, value, bad) => `<dt>${name}</dt><dd class="${bad ? "bad" : ""}">${esc(value)}</dd>`;
  $("telemetry").innerHTML = t
    ? row("Zone", place(t.zone)) + row("Altitude", `${t.alt_m} m`, t.alt_m > 60) + row("Battery", `${Math.round(t.battery_pct)}%`, t.battery_pct <= 20)
      + row("GPS", t.gps_ok ? "Locked" : "Lost", !t.gps_ok) + row("In view", f.detections.length)
    : row("Telemetry", "Missing", true) + row("In view", f.detections.length);
}

function renderMap(f) {
  if (!state.property) return;
  const here = f?.telemetry?.zone ?? f?.zone;
  const zones = Object.entries(state.property.zones).map(([id, z]) => {
    const xs = z.polygon.map((p) => p[0]), ys = z.polygon.map((p) => p[1]);
    const hot = activeAlerts(f).filter((a) => a.zone === id).sort((a, b) => SEVERITY.indexOf(b.severity) - SEVERITY.indexOf(a.severity))[0];
    const stroke = hot ? SEV_COLOR[hot.severity] : id === here ? "#eceee9" : "#4a5458";
    const words = z.label.split(" ");
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2, cy = (Math.min(...ys) + Math.max(...ys)) / 2;
    const text = words.map((w, i) => `<tspan x="${cx}" dy="${i ? 6 : 2 - (words.length - 1) * 3}">${esc(w)}</tspan>`).join("");
    return `<polygon points="${z.polygon.map((p) => p.join(",")).join(" ")}" fill="#191d20" stroke="${stroke}" stroke-width="${hot || id === here ? 1.4 : 0.7}"/>`
      + (id === "dock" ? "" : `<text y="${cy}" text-anchor="middle" font-size="5.6" fill="${id === here ? "#eceee9" : "#a7b0ae"}">${text}</text>`);
  }).join("");
  const t = f?.telemetry;
  const drone = t ? `<g transform="translate(${t.x} ${t.y})"><circle r="5.5" fill="#111416" stroke="#eceee9" stroke-width="1"/><path d="M-2.6-2.6l5.2 5.2M2.6-2.6l-5.2 5.2" stroke="#eceee9" stroke-width="1.3"/></g>` : "";
  $("property-map").innerHTML = zones + drone;
}

/** Which box colour each object gets: neutral, unless an alert is about it right now. */
function highlighted() {
  const colors = new Map();
  const alerts = state.focus && state.focus.evidence_frame_ids.includes(frame()?.frame_id) ? [state.focus] : activeAlerts(frame());
  alerts.sort((a, b) => SEVERITY.indexOf(a.severity) - SEVERITY.indexOf(b.severity));
  for (const a of alerts) for (const id of a.subject_ids) colors.set(id, SEV_COLOR[a.severity]);
  return colors;
}

function currentBoxes() {
  const f = frame();
  if (!f) return [];
  if (!f.media) return f.detections.filter((d) => d.box).map((d) => ({ box: d.box, type: d.canonical_type, color: d.attrs.color, entity: d.entity_id }));
  const clip = state.clips[f.media.clip];
  if (!clip) return [];
  const at = Math.min(video.currentTime * clip.fps, clip.frames.length - 1);
  const n = Math.max(0, Math.floor(at)), mix = at - n;
  const next = new Map((clip.frames[n + 1] ?? []).map((r) => [r[0], r]));
  return clip.frames[n].map((r) => {
    const [type, color] = clip.tracks[r[0]];
    const to = next.get(r[0]) ?? r;
    return { box: r.slice(1).map((v, i) => v + (to[i + 1] - v) * mix), type, color, entity: entityOfTrack(`${f.media.clip}:${r[0]}`) };
  });
}

let trackIndex = { frames: null, map: new Map() };
function entityOfTrack(track) {
  if (trackIndex.frames !== state.frames) {
    trackIndex = { frames: state.frames, map: new Map() };
    for (const f of state.frames) for (const d of f.detections) if (d.track_id) trackIndex.map.set(d.track_id, d.entity_id);
  }
  return trackIndex.map.get(track);
}

function fitCanvas(canvas) {
  const ratio = Math.min(2, devicePixelRatio || 1), w = canvas.clientWidth, h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
    canvas.width = Math.round(w * ratio); canvas.height = Math.round(h * ratio);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return [ctx, w, h];
}

function drawOverlay() {
  const [ctx, w, h] = fitCanvas($("overlay"));
  const boxes = currentBoxes();
  if (!boxes.length) return;
  // The picture is letterboxed inside the 16:9 stage; draw in picture coordinates.
  const media = frame().media ? video : $("still");
  const mw = media.videoWidth || media.naturalWidth || 16, mh = media.videoHeight || media.naturalHeight || 9;
  const scale = Math.min(w / mw, h / mh), ox = (w - mw * scale) / 2, oy = (h - mh * scale) / 2;
  const hot = highlighted();
  const labels = []; // drawn after every box, so no outline crosses the text
  const taken = []; // label rectangles already drawn; a label that would cover another is skipped
  const size = (b) => (b.box[2] - b.box[0]) * (b.box[3] - b.box[1]);
  boxes.sort((a, b) => hot.has(b.entity) - hot.has(a.entity) || size(b) - size(a));
  ctx.font = "600 12px Barlow, sans-serif";
  ctx.textBaseline = "middle";
  for (const { box, type, color, entity } of boxes) {
    const x = ox + box[0] * mw * scale, y = oy + box[1] * mh * scale, bw = (box[2] - box[0]) * mw * scale, bh = (box[3] - box[1]) * mh * scale;
    const alertColor = hot.get(entity);
    ctx.lineWidth = alertColor ? 2.5 : 1.25;
    ctx.strokeStyle = alertColor ?? "rgba(236,238,233,.85)";
    ctx.setLineDash(type === "person" ? [4, 2] : []); // people are dashed, because colour is kept for alerts
    ctx.strokeRect(x, y, bw, bh);
    if (bw < 46 && !(alertColor && bw > 24)) continue; // labels on tiny boxes only add clutter
    const label = [color, type].filter(Boolean).join(" ");
    const tw = ctx.measureText(label).width + 8, ly = Math.max(oy, y - 17);
    if (taken.some((r) => x < r[0] + r[2] && x + tw > r[0] && ly < r[1] + 17 && ly + 17 > r[1])) continue;
    taken.push([x, ly, tw]);
    labels.push({ label, x, ly, tw, alertColor });
  }
  for (const { label, x, ly, tw, alertColor } of labels) {
    ctx.fillStyle = alertColor ?? "rgba(17,20,22,.85)";
    ctx.fillRect(x - 1, ly, tw, 17);
    ctx.fillStyle = alertColor ? "#111416" : "#eceee9";
    ctx.fillText(label, x + 4, ly + 9);
  }
}

/* ---------- Timeline ---------- */

function drawTimeline() {
  const [ctx, w, h] = fitCanvas($("activity"));
  const total = state.frames.length;
  if (!total) return;
  const bins = Math.min(total, Math.floor(w / 4)), step = w / bins, base = h - 18, top = 16;
  const at = (i) => Math.floor((i * bins) / total);
  const counts = new Array(bins).fill(0), worst = new Array(bins).fill(-1);
  const byId = new Map(state.frames.map((f, i) => [f.frame_id, i]));
  state.frames.forEach((f, i) => { counts[at(i)] = Math.max(counts[at(i)], f.detections.length); });
  for (const a of state.alerts) for (const id of a.evidence_frame_ids) {
    const b = at(byId.get(id)); worst[b] = Math.max(worst[b], SEVERITY.indexOf(a.severity));
  }
  const peak = Math.max(1, ...counts), cursor = at(state.idx);
  counts.forEach((c, b) => {
    const barH = c ? Math.max(3, (c / peak) * (base - top - 4)) : 1;
    ctx.fillStyle = b <= cursor ? "#a7b0ae" : "#4a5458";
    ctx.fillRect(b * step, base - barH, Math.max(1, step - (step > 6 ? 2 : 0.5)), barH);
    if (worst[b] >= 0) { ctx.fillStyle = SEV_COLOR[SEVERITY[worst[b]]]; ctx.fillRect(b * step, 4, Math.max(2, step - (step > 6 ? 2 : 0)), 6); }
  });
  ctx.fillStyle = "#eceee9";
  ctx.fillRect(cursor * step + step / 2 - 1, 0, 2, base);
  // Label each stretch spent in one place, wherever the label fits.
  ctx.font = "13px Barlow, sans-serif"; ctx.textBaseline = "alphabetic"; ctx.fillStyle = "#a7b0ae";
  let freeFrom = 0;
  state.frames.forEach((f, i) => {
    if (i && state.frames[i - 1].zone === f.zone) return;
    const x = at(i) * step, text = `${f.ts.slice(11, 16)} ${place(f.zone)}`, tw = ctx.measureText(text).width;
    if (x >= freeFrom && x + tw <= w) { ctx.fillText(text, x, h - 3); freeFrom = x + tw + 16; }
  });
}

/* ---------- Playback ---------- */

function setPlaying(on) {
  state.playing = on && state.frames.length > 0;
  if (state.playing) state.started = true;
  clearInterval(state.timer);
  if (state.playing) {
    if (state.idx >= state.frames.length - 1) state.idx = 0;
    state.focus = null;
    // Text frames have no video clock, so a timer steps them; long patrols step faster.
    const stepMs = Math.max(60, Math.min(1400, 90000 / state.frames.length));
    state.timer = setInterval(() => { if (!frame()?.media) advance(); }, stepMs / state.speed);
  } else {
    video.pause();
    // Boxes are exact at tracked moments and estimated in between, so a paused picture rests on a tracked one.
    const clip = state.clips[frame()?.media?.clip];
    if (clip && video.readyState >= 1) video.currentTime = Math.round(video.currentTime * clip.fps) / clip.fps + 0.001;
  }
  showFrame(state.idx, { seek: state.playing });
  if (state.playing) requestAnimationFrame(tick);
}

function advance() {
  if (state.idx >= state.frames.length - 1) return setPlaying(false);
  showFrame(state.idx + 1);
}

function tick() {
  if (!state.playing) return;
  const f = frame();
  if (f?.media && !video.seeking && video.readyState >= 2) {
    const next = state.frames[state.idx + 1];
    if (next?.media?.clip === f.media.clip && video.currentTime >= next.media.t) showFrame(state.idx + 1, { seek: false });
    else drawOverlay();
  }
  requestAnimationFrame(tick);
}

function jumpTo(frameId, alert = null) {
  const i = state.frames.findIndex((f) => f.frame_id === frameId);
  if (i < 0) return;
  state.focus = alert;
  state.started = true;
  state.idx = i;
  setPlaying(false);
  showFrame(i);
  const box = $("view").getBoundingClientRect();
  if (box.top < 0 || box.bottom > innerHeight) $("view").scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

video.addEventListener("ended", () => { if (state.playing) advance(); });
video.addEventListener("seeked", drawOverlay);
video.addEventListener("loadeddata", drawOverlay);
$("still").addEventListener("load", drawOverlay);
$("play-toggle").onclick = () => setPlaying(!state.playing);
$("big-play").onclick = () => setPlaying(true);
$("step-back").onclick = () => { setPlaying(false); showFrame(state.idx - 1); };
$("step-next").onclick = () => { setPlaying(false); showFrame(state.idx + 1); };
$("speed").onchange = (e) => { state.speed = Number(e.target.value); if (state.playing) setPlaying(true); };
$("scrubber").oninput = (e) => { state.focus = null; state.started = true; showFrame(Number(e.target.value)); };
$("scrubber").onpointermove = (e) => {
  if (!state.frames.length) return;
  const rect = e.target.getBoundingClientRect(), share = Math.min(0.9999, Math.max(0, (e.clientX - rect.left) / rect.width));
  const f = state.frames[Math.floor(share * state.frames.length)];
  const alerts = activeAlerts(f).map((a) => `${a.severity}: ${ruleName(a.rule_id)}`).join(", ");
  $("tip").hidden = false;
  $("tip").innerHTML = `<b>${esc(clock(f.ts))} ${esc(place(f.zone))}</b>${esc(f.caption || "Empty frame")}${alerts ? `<br>${esc(alerts)}` : ""}`;
  $("tip").style.left = `${Math.min(rect.width - 260, Math.max(0, share * rect.width - 130))}px`;
};
$("scrubber").onpointerleave = () => { $("tip").hidden = true; };
addEventListener("resize", () => { drawOverlay(); drawTimeline(); });

/* ---------- Alerts, events, entities ---------- */

const cite = (id, label) => `<button type="button" class="cite" data-frame="${Number(id)}">${esc(label ?? `Frame ${id}`)}</button>`;

function alertCard(a) {
  const ids = a.evidence_frame_ids;
  return `<article class="alert s-${esc(a.severity)}" data-alert="${Number(a.id)}">
    <div class="alert-top"><span class="sev">${esc(a.severity)}</span><span>${esc(ruleName(a.rule_id))}${a.status === "closed" ? ", closed" : ""}</span><time>${esc(clock(a.ts))}</time></div>
    <p class="what">${esc(a.explanation)}</p>
    <p class="do"><b>Do:</b> ${esc(a.recommended_action)}</p>
    <details><summary>Why this severity, and drone task</summary><p>${esc(a.why_not_higher)}</p><p>Drone: ${esc(a.drone_task)}</p></details>
    <div class="cites">${cite(ids[0], ids.length > 1 ? "Show first frame" : "Show frame")}${ids.length > 1 ? cite(ids[Math.floor(ids.length / 2)], "Middle") + cite(ids.at(-1), "Last") : ""}<span class="note">${plural(ids.length, "frame")} of evidence</span></div>
  </article>`;
}

function renderAlerts() {
  const sorted = [...state.alerts].sort((a, b) => SEVERITY.indexOf(b.severity) - SEVERITY.indexOf(a.severity) || a.ts_epoch - b.ts_epoch);
  const open = state.alerts.filter((a) => a.status === "open").length;
  $("alerts-count").textContent = state.alerts.length ? `${open} open, ${state.alerts.length - open} closed` : "";
  $("alerts-list").innerHTML = sorted.map(alertCard).join("") || `<p class="empty">Nothing on this patrol needed attention.</p>`;
}

function markLiveAlerts(f) {
  for (const card of $("alerts-list").children) {
    const a = state.alerts.find((x) => x.id === Number(card.dataset.alert));
    const live = Boolean(a?.evidence_frame_ids.includes(f.frame_id));
    // While playing, bring a newly raised alert into view without scrolling the page.
    if (live && state.playing && !card.classList.contains("live")) $("alerts-list").scrollTop = card.offsetTop - $("alerts-list").offsetTop;
    card.classList.toggle("live", live);
  }
}

function renderEvents() {
  const limit = $("sync-events").checked && frame() ? new Set(state.frames.slice(0, state.idx + 1).map((f) => f.frame_id)) : null;
  const rows = state.events.filter((e) => !limit || limit.has(e.frame_id));
  $("events-list").innerHTML = rows.slice(0, 600).map((e) =>
    `<li><button type="button" data-frame="${Number(e.frame_id)}"><span>${esc(clock(e.ts))}</span><span>Frame ${Number(e.frame_id)}</span>${esc(e.text)}</button></li>`).join("")
    || `<li class="empty">Nothing logged yet.</li>`;
}
$("sync-events").onchange = renderEvents;

function renderEntities() {
  // The largest sighting of each object makes the clearest picture.
  const best = new Map();
  for (const f of state.frames) for (const d of f.detections) {
    if (!d.box) continue;
    const area = (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]);
    if (area > (best.get(d.entity_id)?.area ?? 0)) best.set(d.entity_id, { area, box: d.box, frame: f });
  }
  const types = [...new Set(state.entities.map((e) => e.canonical_type))];
  if (!types.includes(state.entityType)) state.entityType = "";
  $("entity-types").innerHTML = ["", ...types].map((t) => `<button type="button" data-type="${esc(t)}" aria-pressed="${t === state.entityType}">${t ? esc(t[0].toUpperCase() + t.slice(1)) : "All"}</button>`).join("");
  const alerted = new Set(state.alerts.flatMap((a) => a.subject_ids));
  const rank = (e) => (e.visits.length > 1) * 4 + alerted.has(e.entity_id) * 2 + Math.min(1, (best.get(e.entity_id)?.area ?? 0) * 5);
  const list = state.entities.filter((e) => !state.entityType || e.canonical_type === state.entityType).sort((a, b) => rank(b) - rank(a));
  const shown = list.slice(0, 48);
  $("entities-count").textContent = best.size
    ? `Showing ${shown.length} of ${list.length} tracks. An object the camera loses and finds again counts as a new track.`
    : `${list.length} remembered.`;
  $("entities-list").innerHTML = shown.map((e) => {
    const b = best.get(e.entity_id), thumb = stillOf(b?.frame);
    let crop = "";
    if (thumb) {
      const [x1, y1, x2, y2] = b.box, bw = x2 - x1, bh = y2 - y1, zoom = Math.min(1 / bw, 1 / (bh * 0.94)) * 0.9;
      const px = zoom <= 1 ? 50 : ((x1 + bw / 2) * zoom - 0.5) / (zoom - 1) * 100;
      const size = zoom * 100;
      crop = `<div class="crop" style="background-image:url('${esc(thumb)}');background-size:${size}% auto;background-position:${px}% ${Math.max(0, Math.min(100, ((y1 + bh / 2) - 0.12) / 0.76 * 100))}%"></div>`;
    }
    const visits = e.visits.length > 1 ? `${e.visits.length} visits: ${e.visits.map((v) => v.enter_ts.slice(11, 16)).join(", ")}` : `Seen ${e.first_seen_ts.slice(11, 16)}, ${place(e.last_zone)}`;
    const dwell = e.dwell_current_zone_s >= 1 ? `In view ${Math.round(e.dwell_current_zone_s)} s` : "Seen in one frame";
    const same = e.maybe_same_as ? `<br>May be the same as ${esc(e.maybe_same_as)}` : "";
    return `<button type="button" class="entity" data-frame="${Number(b?.frame.frame_id ?? e.frame_ids[0])}">${crop}<div><b>${esc(e.label)}</b>${esc(visits)}<br><small>${dwell}${e.is_familiar ? ", familiar" : ""}${same}</small></div></button>`;
  }).join("") || `<p class="empty">No people or vehicles remembered yet.</p>`;
}
$("entity-types").onclick = (e) => { const b = e.target.closest("[data-type]"); if (b) { state.entityType = b.dataset.type; renderEntities(); } };

// Any element with data-frame jumps the replay there; inside an alert it also highlights the alert's objects.
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-frame]");
  if (!target) return;
  const card = target.closest("[data-alert]");
  jumpTo(Number(target.dataset.frame), card ? state.alerts.find((a) => a.id === Number(card.dataset.alert)) : null);
});

/* ---------- Tabs ---------- */

const tabs = [...document.querySelectorAll('[role="tab"]')];
function openTab(tab) {
  for (const t of tabs) {
    t.setAttribute("aria-selected", t === tab);
    t.tabIndex = t === tab ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = t !== tab;
  }
  if (tab.id === "tab-index" && !$("query-results").children.length) runSearch();
  if (tab.id === "tab-measured") loadMeasured();
}
tabs.forEach((t, i) => {
  t.onclick = () => openTab(t);
  t.onkeydown = (e) => {
    const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (move) { const next = tabs[(i + move + tabs.length) % tabs.length]; next.focus(); openTab(next); }
  };
});

/* ---------- Ask ---------- */

const SUGGESTIONS = {
  real_patrol: ["What objects were in the video?", "Show all truck events", "What should I do right now?", "How many people were at the car park?", "What happened after midnight?"],
  your_video: ["What objects were in the video?", "What should I do right now?", "Show all truck events", "How many people were seen?"],
  repeat_vehicle: ["How many times did the blue Ford F150 enter?", "Show all truck events", "What objects were in the video?"],
  default: ["What objects were in the video?", "Why did alerts fire?", "What should I do right now?", "What happened after midnight?"],
};
function renderSuggestions() {
  $("chat-suggestions").innerHTML = (SUGGESTIONS[state.scenario] ?? SUGGESTIONS.default).map((q) => `<button type="button">${esc(q)}</button>`).join("");
}
$("chat-suggestions").onclick = (e) => { if (e.target.tagName === "BUTTON") ask(e.target.textContent); };
$("chat-form").onsubmit = (e) => { e.preventDefault(); ask($("chat-input").value); $("chat-input").value = ""; };

const INTENT = { actions: "recommended actions", alerts: "alerts", visits: "visits", summary: "a summary", objects: "objects", search: "matching frames" };
function howFound(res) {
  const p = res.plan, parts = [];
  if (p.color) parts.push(p.color);
  if (p.types.length) parts.push(p.types.join(" or "));
  if (p.zone) parts.push(place(p.zone));
  if (p.minutes) parts.push(p.minutes.map((m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`).join(" to "));
  return `Looked up ${INTENT[p.intent]}${parts.length ? ` for ${parts.join(", ")}` : ""}. ${res.mode === "gemini" ? "Worded by Gemini from database facts." : "Answered from the database, no language model."}`;
}

async function ask(question) {
  if (!question.trim()) return;
  const turn = document.createElement("div");
  turn.className = "turn";
  turn.innerHTML = `<p class="q">${esc(question)}</p><p class="a">Looking that up…</p>`;
  $("chat-log").append(turn);
  while ($("chat-log").children.length > 6) $("chat-log").firstChild.remove();
  try {
    const res = await api("/chat", { question });
    const ids = res.cited_frame_ids;
    turn.querySelector(".a").textContent = res.answer;
    turn.insertAdjacentHTML("beforeend", `${ids.length ? `<div class="cites">${ids.slice(0, 8).map((id) => cite(id)).join("")}</div>` : ""}<p class="how">${esc(howFound(res))}</p>`);
  } catch (err) {
    turn.querySelector(".a").innerHTML = `<span class="error">${esc(err.message)}</span>`;
  }
}

/* ---------- Frame index ---------- */

async function runSearch() {
  const params = new URLSearchParams({ k: "24" });
  const add = (name, id) => { if ($(id).value.trim()) params.set(name, $(id).value.trim()); };
  add("q", "query-input"); add("type", "query-type"); add("zone", "query-zone");
  const [start, end] = [$("query-start").value, $("query-end").value];
  if (start || end) { params.set("start", start || "2000-01-01T00:00:00"); params.set("end", end || "2100-01-01T00:00:00"); }
  try {
    const res = await api(`/query?${params}`);
    $("query-count").textContent = res.total_matches ? `${plural(res.total_matches, "frame")} of ${state.frames.length} match${res.total_matches > res.count ? `; showing the first ${res.count}` : ""}.` : "";
    $("query-results").innerHTML = res.frames.map((f) => {
      const src = stillOf(f);
      return `<button type="button" class="frame" data-frame="${Number(f.frame_id)}">${src ? `<img src="${esc(src)}" alt="" loading="lazy">` : ""}<div><b>${esc(clock(f.ts))}</b> <small>${esc(place(f.zone))}, frame ${Number(f.frame_id)}</small><br>${esc(f.caption || "Empty frame")}</div></button>`;
    }).join("") || `<p class="empty">No frame matches. Try fewer filters.</p>`;
  } catch (err) { $("query-count").innerHTML = `<span class="error">${esc(err.message)}</span>`; }
}
$("query-form").onsubmit = (e) => { e.preventDefault(); runSearch(); };
$("query-clear").onclick = () => { $("query-form").reset(); runSearch(); };

/* ---------- Test it yourself ---------- */

const PRESETS = [
  ["Midnight intruder", "Person in dark hoodie loitering near main gate.", "main_gate", "2026-12-19T00:15:00"],
  ["Same person at noon", "Person in delivery uniform standing near main gate.", "main_gate", "2026-12-19T12:00:00"],
  ["Smoke at the garage", "Heavy smoke near garage.", "garage", "2026-12-19T03:20:00"],
  ["Camera and GPS disagree", "Blue pickup truck parked at loading dock.", "main_gate", "2026-12-19T10:00:00"],
];
$("presets").innerHTML = PRESETS.map(([name], i) => `<button type="button" data-preset="${i}">${esc(name)}</button>`).join("");
$("presets").onclick = (e) => {
  const p = PRESETS[e.target.dataset.preset];
  if (p) [$("inj-text").value, $("inj-zone").value, $("inj-ts").value] = p.slice(1);
};
const flight = () => ({
  ts: $("inj-ts").value, zone: $("inj-zone").value, alt_m: Number($("inj-alt").value) || 0,
  battery_pct: Number($("inj-bat").value) || 0, gps_ok: $("inj-gps").checked,
});

const PROVIDER = { gemini: "Described by Gemini.", yolo_tracker: "Found by the on-board YOLO detector.", deterministic_fallback: "Read by the rule-based parser." };
function showReaction(res, picture) {
  const boxes = (res.boxes ?? []).map((d) => {
    const [x1, y1, x2, y2] = d.box.map((v) => v * 100);
    return `<i class="${d.canonical_type === "person" ? "person" : ""}" title="${esc(d.canonical_type)}" style="left:${x1}%;top:${y1}%;width:${x2 - x1}%;height:${y2 - y1}%"></i>`;
  }).join("");
  $("inject-result").innerHTML = `${picture ? `<div class="shot"><img src="${esc(picture)}" alt="Your picture with detected objects outlined">${boxes}</div>` : ""}
    <p><b>${esc(res.frame.caption || "Empty frame")}</b></p><p class="note">${PROVIDER[res.provider_mode] ?? ""} ${plural(res.frame.detections.length, "object")} added to memory as frame ${Number(res.frame.frame_id)}.</p>
    ${res.frame_alerts.map(alertCard).join("") || `<p class="note">No alert: nothing here breaks a rule at this time and place.</p>`}`;
}

async function busy(button, message, work) {
  $("inject-status").textContent = message;
  button.disabled = true;
  try { await work(); $("inject-status").textContent = ""; }
  catch (err) { $("inject-status").innerHTML = `<span class="error">${esc(err.message)}</span>`; }
  finally { button.disabled = false; }
}
async function refreshTo(frameId) {
  setPlaying(false);
  await loadAll({ keepIndex: true });
  showFrame(state.frames.findIndex((f) => f.frame_id === frameId));
  $("query-results").innerHTML = "";
}

$("inject-form").onsubmit = (e) => {
  e.preventDefault();
  busy(e.submitter, "Running the pipeline…", async () => {
    if (!$("inj-text").value.trim()) throw new Error("Describe what the drone sees first.");
    const res = await api("/frames/inject", { ...flight(), frame_text: $("inj-text").value });
    await refreshTo(res.frame.frame_id);
    showReaction(res);
  });
};
$("pick-media").onclick = () => $("media-upload").click();
$("media-upload").onchange = (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (file) busy($("pick-media"), `Reading ${file.name}…`, () => analyseFile(file));
};
$("reset-memory").onclick = (e) => busy(e.target, "Clearing…", async () => { await api("/reset", {}); state.uploads = {}; await loadAll(); });

/** Shrink in the browser, so uploads stay small and originals never leave the device. */
function toJpeg(source, width, height, limit = 1280) {
  const scale = Math.min(1, limit / Math.max(width, height)), canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale); canvas.height = Math.round(height * scale);
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", 0.85);
}

async function analyseFile(file) {
  const url = URL.createObjectURL(file);
  try {
    const picture = await imageStill(url);
    const res = await api("/frames/inject-image", { ...flight(), image_b64: picture.split(",")[1], mime_type: "image/jpeg" });
    state.uploads[res.frame.frame_id] = picture;
    showReaction(res, picture);
    await refreshTo(res.frame.frame_id);
  } finally { URL.revokeObjectURL(url); }
}
async function imageStill(url) {
  const img = new Image();
  img.src = url;
  try { await img.decode(); } catch { throw new Error("That picture could not be opened. Use a JPEG, PNG or WebP."); }
  return toJpeg(img, img.naturalWidth, img.naturalHeight);
}

/* ---------- Rules and results ---------- */

const CLIP_NAMES = { gate: "Main gate", carpark: "Car park", night: "Access road, night" };
async function loadMeasured() {
  if ($("rules-table").children.length) return;
  const [{ rules, business_hours: hours }, r] = await Promise.all([api("/rules"), fetch("/static/results.json").then((x) => x.json())]);
  $("rules-table").innerHTML = `<thead><tr><th>Rule</th><th>Fires when</th><th>Starts at</th><th>Recommended action</th></tr></thead><tbody>${rules.map((s) =>
    `<tr><td>${esc(ruleName(s.id))}</td><td>${esc(s.description)}</td><td class="s-${esc(s.base_severity)}"><span class="sev">${esc(s.base_severity)}</span></td><td>${esc(s.recommendation.replaceAll("{zone}", "the zone").replaceAll("{mentioned_zone}", "the seen zone"))}</td></tr>`).join("")}</tbody>`;
  const max = Math.max(...r.tracking.map((t) => t.none));
  const bar = (name, value, best) => `<span>${name}</span><i class="${best ? "best" : ""}" style="width:${(value / max) * 100}%"></i><span>${value}</span>`;
  $("results").innerHTML = `
    <div><h3>Following objects while the drone moves</h3><p>Times an object was mistaken for a new one. Lower is better. Modelling the ground as a plane (homography) won on every clip.</p>
      <div class="bars">${r.tracking.map((t) => `<h4>${CLIP_NAMES[t.clip]}</h4>${bar("No correction", t.none)}${bar("Affine", t.affine)}${bar("Homography", t.homography, true)}`).join("")}</div></div>
    <div><h3>Alerts from the same real footage</h3><p class="big"><span>${r.alerts.per_object}</span> → ${r.alerts.rolled_up}</p><p>One alert per vehicle flooded the operator, so the agent raises one alert per situation instead.</p>
      <h3 style="margin-top:28px">Text scenarios</h3><p>Across ${r.scenarios.scenarios} labelled scenarios: alert recall ${r.scenarios.alert_recall.toFixed(2)}, precision ${r.scenarios.alert_precision.toFixed(2)}, search recall ${r.scenarios.query_recall_at_k.toFixed(2)}, and ${r.scenarios.benign_high_fp} false high alerts on harmless days (${hours.start_hour}:00 to ${hours.end_hour}:00 is business hours).</p></div>
    <div><h3>Which detector to run</h3><p>F1 score against VisDrone's human labels, averaged over the three clips. The patrol uses the most accurate; uploads and video scans use the fastest.</p>
      <div class="scroll"><table><thead><tr><th>Model, input</th><th class="num">Vehicles</th><th class="num">People</th><th class="num">CPU ms</th></tr></thead><tbody>${r.detectors.map((d) =>
        `<tr><td>${esc(d.model.replace("26n-det-fp32-", "YOLO26 nano, ").replace("26s-det-fp32-", "YOLO26 small, "))}</td><td class="num">${d.f1_vehicle.toFixed(2)}</td><td class="num">${d.f1_person.toFixed(2)}</td><td class="num">${d.ms}</td></tr>`).join("")}</tbody></table></div></div>`;
}

/* ---------- Start ---------- */

$("scenario-select").onchange = async (e) => {
  if (!e.target.value) return;
  setPlaying(false);
  $("summary-banner").textContent = "Replaying the patrol through the agent…";
  const own = e.target.value === OWN_VIDEO;
  activeSession = own ? videoSession : sessionId;
  try {
    if (!own) await api("/replay", { scenario: e.target.value });
    else if ((await api("/healthz")).active_scenario !== OWN_VIDEO) {
      state.video = null;
      throw new Error("The server restarted and forgot your video. Scan it again.");
    }
    Object.assign(state, { uploads: {}, started: false });
    $("chat-log").innerHTML = ""; $("query-results").innerHTML = "";
    await loadAll();
    if (!$("panel-index").hidden) runSearch();
    if (!frame()?.media) setPlaying(true);
  } catch (err) { $("summary-banner").textContent = err.message; }
};

loadAll()
  .then(() => { if (!matchMedia("(prefers-reduced-motion: reduce)").matches) setPlaying(true); })
  .catch((err) => { $("summary-banner").textContent = `The agent did not answer: ${err.message}`; });
