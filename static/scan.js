"use strict";
/* Scan the visitor's own video: cut it into frames here, let the server detect and track, then replay the result.
   The video file itself never leaves the browser. Uses helpers from app.js. */

const SCAN_FPS = 5;        // the tracker was measured at this rate
const MAX_SAMPLES = 300;   // same limit as the server
const MAX_MINUTES = 10;
const scan = { file: null, url: "", duration: 0, running: false, stop: false, reader: null };

const within = (promise, seconds, message) => Promise.race([
  promise, new Promise((_, fail) => setTimeout(() => fail(new Error(message)), seconds * 1000)),
]);

/** Open the file in a hidden player and return it once a frame can be drawn. */
async function openVideo(url) {
  const v = document.createElement("video");
  Object.assign(v, { muted: true, playsInline: true, preload: "auto", src: url });
  const problem = "This browser cannot read that video. Convert it to MP4 (H.264) and try again.";
  await within(new Promise((ok, fail) => { v.onloadeddata = ok; v.onerror = () => fail(new Error(problem)); }), 30, problem);
  if (!v.videoWidth) throw new Error(problem);
  if (!Number.isFinite(v.duration) || v.duration <= 0) throw new Error("That video does not state its length. Convert it to MP4 and try again.");
  return v;
}

async function seekTo(v, t) {
  if (Math.abs(v.currentTime - t) < 0.001 && v.readyState >= 2) return;
  const arrived = new Promise((ok) => { v.onseeked = ok; });
  v.currentTime = t;
  await within(arrived, 20, "The video stopped responding while it was being read.");
}

/** Five frames a second, or fewer when a long video would pass the limit. */
function samplingPlan(duration) {
  const seconds = Math.min(duration, MAX_MINUTES * 60);
  const fps = Math.min(SCAN_FPS, Math.round((MAX_SAMPLES / seconds) * 1000) / 1000);
  return { fps, count: Math.min(MAX_SAMPLES, Math.max(1, Math.floor(seconds * fps))) };
}

function paintBoxes(picture, boxes) {
  const canvas = $("scan-preview"), ctx = canvas.getContext("2d");
  canvas.width = picture.width; canvas.height = picture.height;
  ctx.drawImage(picture, 0, 0);
  ctx.strokeStyle = "#eceee9"; ctx.lineWidth = Math.max(1.5, canvas.width / 640);
  for (const { canonical_type: type, box: [x1, y1, x2, y2] } of boxes) {
    ctx.setLineDash(type === "person" ? [4, 2] : []);
    ctx.strokeRect(x1 * canvas.width, y1 * canvas.height, (x2 - x1) * canvas.width, (y2 - y1) * canvas.height);
  }
}

function still(v, limit) {
  const scale = Math.min(1, limit / Math.max(v.videoWidth, v.videoHeight)), canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(v.videoWidth * scale)); canvas.height = Math.max(1, Math.round(v.videoHeight * scale));
  canvas.getContext("2d").drawImage(v, 0, 0, canvas.width, canvas.height);
  return canvas;
}

async function runScan() {
  const v = scan.reader, { fps, count } = samplingPlan(scan.duration), stills = new Map();
  const { clip } = await api("/scan/start", { fps }, videoSession);
  const every = Math.max(1, Math.round(fps)), started = performance.now();
  const send = async (n, picture) => {
    const { boxes } = await api("/scan/frame", { n, image_b64: picture.toDataURL("image/jpeg", 0.85).split(",")[1] }, videoSession);
    paintBoxes(picture, boxes);
    const done = n + 1, left = Math.round(((performance.now() - started) / done) * (count - done) / 1000);
    $("scan-bar").value = done / count;
    $("scan-status").textContent = `Frame ${done} of ${count}, ${plural(boxes.length, "object")} in view. ${left > 1 ? `About ${left > 90 ? `${Math.round(left / 60)} min` : `${left} s`} left.` : ""}`;
  };
  let sending = Promise.resolve(), scanned = 0;
  for (let n = 0; n < count && !scan.stop; n++) {
    // Read the next frame while the server works on the last one.
    const [picture] = await Promise.all([seekTo(v, Math.min(n / fps + 0.001, v.duration - 0.001)).then(() => still(v, 960)), sending]);
    if (n % every === 0) stills.set(n, still(v, 480).toDataURL("image/jpeg", 0.72));
    sending = send(n, picture);
    sending.catch(() => {}); // reported by the await on the next turn or below
    scanned = n + 1;
  }
  await sending;
  return { clip, stills, fps, scanned, partial: scanned < count || scan.duration > MAX_MINUTES * 60 };
}

/** Place the scanned footage at the chosen zone and time, then show it like any other patrol. */
async function placeVideo(result) {
  const placed = await api("/scan/finish", { zone: $("scan-zone").value, ts: $("scan-ts").value }, videoSession);
  if (result) {
    if (state.video) URL.revokeObjectURL(state.video.url);
    state.video = { clip: result.clip, url: scan.url, title: scan.file.name.length > 28 ? `${scan.file.name.slice(0, 25)}…` : scan.file.name, stills: result.stills };
    state.video.scope = `${placed.scanned} frames scanned at ${Number(result.fps.toFixed(1))} per second${result.partial ? ", not the whole video" : ""}`;
    scan.url = "";
  }
  state.clips[placed.clip] = placed.overlay;
  state.video.about = `${state.video.scope}. Zone and time are the ones you chose.`;
  activeSession = videoSession;
  Object.assign(state, { uploads: {}, started: false });
  $("chat-log").innerHTML = ""; $("query-results").innerHTML = "";
  await loadAll();
  if (!$("panel-index").hidden) runSearch();
}

function refreshScanDialog() {
  const placing = Boolean(state.video) && !scan.file; // a finished scan is open for a new zone or time
  $("drop").hidden = scan.running;
  $("scan-progress").hidden = !scan.running;
  $("scan-preview").hidden = !scan.running;
  $("scan-stop").hidden = !scan.running;
  $("scan-close").hidden = scan.running;
  $("scan-go").hidden = scan.running;
  $("scan-go").disabled = !scan.file && !placing;
  $("scan-go").textContent = placing ? "Apply place and time" : "Start scan";
  $("scan-pick").textContent = placing ? "Scan another video" : scan.file ? "Choose another" : "Choose a video";
  $("scan-title").textContent = placing ? "Your video" : "Scan a video";
  if (!scan.file) $("scan-file").textContent = placing ? `Scanned: ${state.video.title}` : "or drop one here. MP4 or WebM, filmed from above for best results.";
}

async function chooseVideo(file) {
  $("scan-error").textContent = "";
  if (scan.url) URL.revokeObjectURL(scan.url);
  Object.assign(scan, { file: null, url: URL.createObjectURL(file) });
  $("scan-file").textContent = `Opening ${file.name}…`;
  try {
    scan.reader = await openVideo(scan.url);
    Object.assign(scan, { file, duration: scan.reader.duration });
    const { fps, count } = samplingPlan(scan.duration), minutes = scan.duration / 60;
    const length = scan.duration < 90 ? `${Math.round(scan.duration)} s` : `${minutes.toFixed(1)} min`;
    $("scan-file").textContent = `${file.name}, ${length}. ${plural(count, "frame")} will be scanned.`
      + (minutes > MAX_MINUTES ? ` Only the first ${MAX_MINUTES} minutes are used.` : "")
      + (fps < 2.5 ? " Long videos are sampled thinly, so the same object may be counted more than once. Two minutes or less works best." : "");
  } catch (err) {
    URL.revokeObjectURL(scan.url); scan.url = "";
    refreshScanDialog();
    $("scan-error").textContent = err.message;
    return;
  }
  refreshScanDialog();
}

$("open-scan").onclick = () => { setPlaying(false); $("scan-error").textContent = ""; refreshScanDialog(); $("scan").showModal(); };
$("scan-pick").onclick = () => $("scan-input").click();
$("scan-input").onchange = (e) => { const file = e.target.files[0]; e.target.value = ""; if (file) chooseVideo(file); };
$("scan-stop").onclick = () => { scan.stop = true; $("scan-stop").disabled = true; };
$("scan-close").onclick = () => $("scan").close();
$("scan").oncancel = (e) => { if (scan.running) e.preventDefault(); }; // Escape must not hide a running scan
for (const [name, over] of [["dragover", true], ["dragleave", false], ["drop", false]]) {
  $("drop").addEventListener(name, (e) => { e.preventDefault(); $("drop").classList.toggle("over", over); if (name === "drop" && e.dataTransfer.files[0]) chooseVideo(e.dataTransfer.files[0]); });
}

$("scan-form").onsubmit = async (e) => {
  e.preventDefault();
  $("scan-error").textContent = "";
  try {
    let result = null;
    if (scan.file) {
      Object.assign(scan, { running: true, stop: false });
      $("scan-stop").disabled = false; $("scan-bar").value = 0; $("scan-status").textContent = "Starting…";
      refreshScanDialog();
      result = await runScan();
    }
    $("scan-status").textContent = "Running memory and rules…";
    await placeVideo(result);
    scan.file = null;
    $("scan").close();
    setPlaying(true);
  } catch (err) {
    $("scan-error").textContent = err.message;
  } finally {
    scan.running = false;
    refreshScanDialog();
  }
};
