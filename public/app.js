"use strict";

const archives = { prelinger: "Prelinger", archive: "Internet Archive", loc: "Library of Congress", nasa: "NASA", commons: "Wikimedia Commons" };
const byId = id => document.getElementById(id);
const form = byId("search-form");
const prompt = byId("prompt");
const submit = byId("submit-search");
const cards = byId("cards");
const dialog = byId("clip-dialog");
const video = byId("video");
const sort = byId("sort");
let currentJob = "";
let searchGeneration = 0;
let requestCounter = 0;
let matches = [];
let returnFocus = null;
let cardVersion = "";
let lastSearch = null;
let nextPage = null;
let clipEnd = null;
const displayedCards = new Map();

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clock(seconds, precise = false) {
  const milliseconds = Math.max(0, Math.round(seconds * 1000));
  const value = Math.floor(milliseconds / 1000);
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor(value / 60) % 60;
  const suffix = precise ? `.${String(milliseconds % 1000).padStart(3, "0")}` : "";
  const secs = String(value % 60).padStart(2, "0") + suffix;
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

function error(message) {
  byId("error").textContent = message;
  byId("error").hidden = !message;
}

async function request(path, body, timeout = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  let response, data;
  try {
    // Give repeated requests distinct URLs in embedded browsers as well as standard caches.
    const url = new URL(path, location.origin);
    url.searchParams.set("_request", `${Date.now()}-${++requestCounter}`);
    response = await fetch(url, {
      signal: controller.signal,
      cache: "no-store",
      ...(body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {}),
    });
    data = await response.json();
  } catch (problem) {
    if (controller.signal.aborted) throw new Error("The local server took too long to respond. You can try again.");
    throw problem;
  } finally {
    clearTimeout(timer);
  }
  if (!response.ok) {
    const problem = new Error(data.error || "The search service could not complete that request.");
    problem.status = response.status;
    throw problem;
  }
  return data;
}

function nearDuplicate(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let changed = 0;
  for (let index = 0; index < a.length; index++) {
    let bits = parseInt(a[index], 16) ^ parseInt(b[index], 16);
    while (bits) { bits &= bits - 1; changed++; }
    if (changed > 3) return false;
  }
  return true;
}

function matchingReels(view = "direct") {
  const bestDirect = matches.reduce((best, clip) => clip.moments.reduce(
    (score, moment) => moment.lane === "direct" ? Math.max(score, moment.score) : score, best), 0);
  const directFloor = Math.max(43, bestDirect - 13);
  const seen = [];
  return [...matches].sort((a, b) => b.score - a.score).flatMap(clip => {
    let moments = view === "all" ? clip.moments : clip.moments.filter(moment =>
      moment.lane === view && (view !== "direct" || (clip.sequence ? moment.position < 10 : moment.score >= directFloor)));
    if (view === "direct" && !clip.sequence) {
      moments = moments.filter(moment => !seen.some(prior => nearDuplicate(moment.fingerprint, prior)));
      seen.push(...moments.map(moment => moment.fingerprint).filter(Boolean));
    }
    return moments.length ? [{ ...clip, moments, score: moments[0].score }] : [];
  });
}

function renderCards() {
  const mode = sort.value;
  const visible = matchingReels(byId("match-view").value);
  const sorted = [...visible].sort((a, b) => {
    if (mode === "date") return (b.date || "").localeCompare(a.date || "") || b.score - a.score;
    if (mode === "title") return a.title.localeCompare(b.title);
    if (a.sequence && b.sequence && byId("match-view").value === "direct")
      return Math.min(...a.moments.map(m => m.position)) - Math.min(...b.moments.map(m => m.position));
    return b.score - a.score || b.sampled - a.sampled;
  });
  const job = currentJob;
  const version = JSON.stringify([job, sorted.map(clip => [
    clip.id, clip.indexing ?? false, clip.moments.map(moment => [moment.key, moment.score, moment.clip_start, moment.clip_end]),
  ])]);
  if (version === cardVersion) return;
  cardVersion = version;

  const visibleIds = new Set(sorted.map(clip => clip.id));
  for (const [id, entry] of displayedCards) {
    if (!visibleIds.has(id)) {
      entry.node.remove();
      displayedCards.delete(id);
    }
  }
  sorted.forEach((clip, position) => {
    const signature = JSON.stringify([job, clip.indexing, clip.moments.map(moment =>
      [moment.key, moment.score, moment.clip_start, moment.clip_end])]);
    let entry = displayedCards.get(clip.id);
    if (!entry || entry.signature !== signature) {
      const node = resultCard(clip, job);
      if (entry) {
        node.querySelector("details").open = entry.node.querySelector("details").open;
        entry.node.replaceWith(node);
      }
      entry = { node, signature };
      displayedCards.set(clip.id, entry);
    }
    if (cards.children[position] !== entry.node) cards.insertBefore(entry.node, cards.children[position] || null);
  });
}

function resultCard(clip, job) {
  const best = clip.moments[0];
  const card = element("article", "card");
  const head = element("button", "card-hero");
  head.type = "button";
  const still = element("img", "still");
  still.src = best.still;
  still.alt = "";
  still.loading = "lazy";
  still.width = 384;
  still.height = 216;
  const score = element("span", "score", `${clip.score} VIBE`);
  score.title = `Vibe score ${clip.score} out of 100, based on footage frames`;
  const copy = element("span", "card-copy");
  const title = element("span", "card-title", clip.title);
  const meta = element("span", "card-meta");
  meta.append(element("strong", "", `Best at ${clock(best.seek, true)}`));
  if (clip.date) meta.append(element("span", "", clip.date));
  if (clip.discovered) meta.append(element("span", "", "Found in live search"));
  if (clip.indexing) meta.append(element("span", "", "Still scanning"));
  copy.append(element("span", "archive-label", archives[clip.source]), title, meta);
  head.append(still, score, copy);
  head.addEventListener("click", () => openClip(clip, head, best, job));
  const details = element("details", "reel-clips");
  const count = clip.moments.length;
  details.append(element("summary", "", `${count} ${count === 1 ? "clip" : "clips"} from this reel`));
  const panels = element("div", "reel-clip-grid");
  for (const moment of clip.moments) panels.append(clipTile(clip, moment, job));
  details.append(panels);
  details.open = true;
  card.append(head, details);
  return card;
}

function clipTile(clip, moment, job) {
  const tile = element("div", "clip-tile");
  const play = element("button", "clip-tile-play");
  play.type = "button";
  const still = element("img");
  still.src = moment.still;
  still.loading = "lazy";
  still.alt = "";
  const duration = Math.round((moment.clip_end - moment.clip_start) * 10) / 10;
  const time = element("span", "", `▶ ${clock(moment.clip_start)}–${clock(moment.clip_end)} · ${duration}s`);
  play.title = `Preview ${clock(moment.clip_start, true)}–${clock(moment.clip_end, true)}`;
  play.append(still, time, element("span", "tile-match", `${clip.sequence && moment.lane === "supporting" ? "Supporting" : "Match"} at ${clock(moment.seek, true)}`));
  if (moment.evidence_frames >= 2) play.title += ` · Evidence in ${moment.evidence_frames} nearby frames`;
  play.addEventListener("click", () => openClip(clip, play, moment, job));
  const actions = element("div", "clip-tile-actions");
  const save = element("button", "secondary", "Save");
  const download = element("button", "secondary", "↓ MP4");
  save.type = download.type = "button";
  save.title = "Save this clip to the selected library or project";
  download.title = "Download this clip as an MP4";
  save.addEventListener("click", () => saveHighlight(clip, moment, job, save));
  download.addEventListener("click", () => downloadHighlight(clip, moment, job, download));
  actions.append(save, download);
  tile.append(play, actions);
  return tile;
}

function renderStatus(data) {
  matches = data.results;
  nextPage = data.next_page;
  renderCards();
  byId("clip-tools").hidden = !matches.length;
  const records = Object.values(data.sources).reduce((total, entry) => total + (entry.count || 0), 0);
  const status = byId("progress");
  status.hidden = false;
  if (data.state === "done") {
    const good = matchingReels();
    const count = good.reduce((sum, clip) => sum + clip.moments.length, 0);
    const extra = matches.some(c => c.moments.some(m => m.position >= 10));
    const detail = data.sequence ? ` · ${matchingReels("supporting").reduce((n,c) => n+c.moments.length,0)} supporting${extra ? " · Select All clips for more" : ""}` : "";
    status.textContent = `${data.cancelled ? "Time-limited scan · " : ""}${count} direct ${count === 1 ? "clip" : "clips"} across ${good.length} ${good.length === 1 ? "reel" : "reels"} · ${data.shots.toLocaleString()} shots searched${detail}`;
  } else {
    status.textContent = data.candidates
      ? `${data.stage} · ${data.processed}/${data.candidates} new reels processed`
      : `${data.stage}${data.indexed ? ` · ${data.indexed} reels ranked` : ""}`;
  }
  if (data.terms.length) {
    status.textContent += ` · ${records.toLocaleString()} catalog records`;
    if (data.state !== "running") status.textContent += ` · ${data.checked || 0} new reels analyzed`;
  }
  byId("sort-control").hidden = !matches.length;
  byId("search-more").hidden = data.state !== "done" || !nextPage;
  if (data.remaining) byId("search-more").textContent = `Check more videos · ${data.remaining.toLocaleString()} records left`;
  byId("stop-search").hidden = data.state !== "running";
  const sourceStatus = byId("source-status");
  sourceStatus.hidden = false;
  sourceStatus.replaceChildren(...Object.entries(data.sources).map(([key, entry]) => {
    const n = (entry.count || 0).toLocaleString();
    const state = { searching: `${n} · searching`, done: `${n} records`, partial: `${n} · partial`, error: "unavailable", cache: "index only" };
    const tag = element("span", "", `${archives[key]} · ${state[entry.state]}`);
    tag.dataset.state = entry.state;
    tag.title = entry.message || `${entry.pages || 0} catalog result pages`;
    return tag;
  }));
  const details = byId("issues");
  const failures = Object.entries(data.sources).flatMap(([key, entry]) => entry.message ? [`${archives[key]}: ${entry.message}`] : []);
  const messages = [
    ...(data.terms.length ? [`Catalog terms: ${data.terms.join(" · ")}`] : []),
    ...(data.indexed ? [`Searched ${data.indexed} previously indexed reels.`] : []),
    ...Object.values(data.reels).map(reelProgress),
    ...(data.remaining ? [`${data.remaining.toLocaleString()} ranked catalog records left to check for playable footage.`] : []),
    ...failures, ...data.issues,
  ];
  details.hidden = !messages.length;
  details.querySelector("ul").replaceChildren(...messages.map(message => element("li", "", message)));
  const empty = byId("empty");
  empty.hidden = !!matchingReels(byId("match-view").value).length || data.state === "running";
  if (data.state === "error") {
    empty.textContent = data.issues.at(-1) || "The visual search stopped.";
  } else {
    empty.textContent = data.sequence && !matches.length ? "No shots passed the sequence check. Try a broader prompt or switch off verification." : matches.length
      ? "No clips in this match group. Try another group or search more reels."
      : "No archive shots could be scored. Check the search details or try another subject.";
  }
}

async function poll(job) {
  let failures = 0;
  while (job === currentJob) {
    try {
      const data = await request(`/api/search/${job}`);
      if (job !== currentJob) return;
      renderStatus(data);
      failures = 0;
      if (data.state !== "running") return;
    } catch (problem) {
      if (job !== currentJob) return;
      if (problem.status === 404 || ++failures >= 3) throw problem;
    }
    await new Promise(resolve => setTimeout(resolve, 1100));
  }
}

async function runSearch(parameters, append = false) {
  if (submit.disabled) return;
  if (!parameters.sources.length) return error("Select at least one collection.");
  if (!parameters.query.trim()) return error("Describe the footage you want to see.");
  error("");
  const previousJob = currentJob;
  const generation = ++searchGeneration;
  currentJob = "";
  submit.disabled = true;
  submit.firstChild.textContent = "Starting ";
  byId("examples").hidden = true;
  byId("empty").hidden = true;
  byId("issues").hidden = true;
  byId("source-status").hidden = true;
  byId("progress").hidden = false;
  byId("progress").textContent = parameters.indexed_only ? "Searching indexed shots" : "Searching live catalogs";
  byId("search-more").hidden = true;
  byId("clip-feedback").hidden = true;
  if (!append) {
    byId("sort-control").hidden = true;
    matches = [];
    byId("clip-tools").hidden = true;
    byId("match-view").value = "direct";
    renderCards();
  }
  try {
    const started = append ? await request("/api/search/more", {job: previousJob})
      : await request("/api/search", parameters);
    if (generation !== searchGeneration) return;
    lastSearch = parameters;
    sessionStorage.setItem("afterimage-search", JSON.stringify(parameters));
    currentJob = started.id;
    sessionStorage.setItem("afterimage-job", currentJob);
    submit.disabled = false;
    submit.firstChild.textContent = "Search again ";
    await poll(currentJob);
  } catch (problem) {
    if (generation !== searchGeneration) return;
    error(problem.message);
    byId("progress").hidden = true;
    if (append) currentJob = previousJob;
    if (!matches.length) byId("examples").hidden = false;
  } finally {
    if (generation === searchGeneration) {
      submit.disabled = false;
      submit.firstChild.textContent = "Search footage ";
      byId("stop-search").hidden = true;
      refreshLibrary();
    }
  }
}

prompt.addEventListener("input", () => {
  // Example prompts can set hidden catalog hints. Never reuse them for a different search.
  if (lastSearch && prompt.value !== lastSearch.query && byId("terms").value === lastSearch.terms)
    byId("terms").value = "";
});
byId("scope").addEventListener("change", () => {
  byId("scope-note").textContent = byId("scope").value === "local"
    ? "Only previously indexed shots will be searched. No live catalog requests."
    : "Search the selected archives for this prompt and analyze matching footage.";
});
form.addEventListener("submit", event => {
  event.preventDefault();
  runSearch({
    query: prompt.value, terms: byId("terms").value, avoid: byId("avoid").value,
    sequence: byId("sequence").checked, deep: byId("deep").checked, indexed_only: byId("scope").value === "local", sources: selectedSources(), page: 1,
  });
});
byId("search-more").addEventListener("click", () => {
  if (lastSearch && nextPage) runSearch(lastSearch, true);
});

byId("stop-search").addEventListener("click", async () => {
  try {
    await request("/api/search/stop", { job: currentJob });
    byId("stop-search").hidden = true;
  } catch (problem) {
    error(problem.message);
  }
});

sort.addEventListener("change", renderCards);
byId("match-view").addEventListener("change", () => {
  renderCards();
  byId("empty").hidden = !!matchingReels(byId("match-view").value).length;
});
document.querySelectorAll("[data-query]").forEach(button => {
  button.addEventListener("click", () => {
    prompt.value = button.dataset.query;
    byId("terms").value = button.dataset.terms;
    form.requestSubmit();
  });
});

function sizeLabel(file) {
  const dimensions = file.width && file.height ? `${file.width} × ${file.height}` : "Resolution unlisted";
  const extension = file.name.split(".").at(-1)?.toUpperCase() || "VIDEO";
  const size = file.size ? ` · ${(file.size / 1e6).toLocaleString(undefined, { maximumFractionDigits: 1 })} MB` : "";
  return `${extension} · ${dimensions}${size}`;
}

function fileLink(file, index, clip, job) {
  const row = element("div", "file");
  const label = file.original ? "Original file" : (index === 0 ? "Best listed file" : "Other version");
  const link = element("a", "", `↓ Download ${label.toLowerCase()}`);
  link.href = file.url;
  link.target = "_blank";
  link.rel = "noopener";
  link.download = file.name;
  link.title = "Opens the archive file. If it plays in a new tab, use the browser’s Save As command.";
  const info = element("small", "", sizeLabel(file));
  const name = element("small", "", decodeName(file.name));
  row.append(link, info, name);
  if (!(file.width && file.height)) {
    const check = element("button", "", "Check resolution");
    check.type = "button";
    check.addEventListener("click", async () => {
      check.disabled = true;
      check.textContent = "Checking…";
      try {
        Object.assign(file, await request("/api/resolution", { job, clip: clip.id, index }));
        info.textContent = sizeLabel(file);
        check.remove();
      } catch (problem) {
        check.disabled = false;
        check.textContent = "Retry resolution check";
        info.textContent = problem.message;
      }
    });
    row.append(check);
  }
  return row;
}

function decodeName(name) {
  try { return decodeURIComponent(name); }
  catch { return name; }
}

function openClip(clip, card, selected = clip.moments[0], job = currentJob) {
  returnFocus = card;
  byId("clip-title").textContent = clip.title;
  byId("clip-source").textContent = `${archives[clip.source]} · ${clip.shot_count} indexed shots · ${clip.sampled} frames`;
  byId("record").href = clip.page;
  byId("rights").textContent = clip.rights || "See the archive record for rights information.";
  byId("rights-link").href = clip.rights_url;
  byId("rights-link").hidden = clip.rights_url === clip.page;
  byId("description").textContent = clip.description;
  byId("playback-error").hidden = true;
  clipEnd = selected.clip_end;
  video.poster = selected.still;
  video.src = `${clip.preview}#t=${selected.clip_start}`;
  const matchButton = byId("play-match");
  matchButton.hidden = false;
  matchButton.textContent = `Play match at ${clock(selected.seek, true)}`;
  matchButton.onclick = () => {
    video.currentTime = selected.seek;
    clipEnd = selected.clip_end;
    video.play().catch(() => { byId("playback-error").hidden = false; });
  };
  const files = byId("files");
  files.replaceChildren(...clip.files.map((file, index) => fileLink(file, index, clip, job)));
  if (!clip.files.length) files.append(element("p", "", "The archive provides streaming access for this item."));
  byId("moments").replaceChildren(...clip.moments.map(moment => {
    const button = element("button", "moment");
    button.type = "button";
    const contact = element("span", "contact");
    for (const frame of moment.frames) {
      const still = element("img");
      still.src = frame.url;
      still.alt = `Frame at ${clock(frame.time, true)}`;
      contact.append(still);
    }
    const line = element("span", "moment-text", `▶ ${clock(moment.seek, true)} · ${moment.score} vibe`);
    if (moment.cues.length) line.append(element("small", "", moment.cues.join(" · ")));
    const range = element("span", "moment-range", `Shot ${clock(moment.shot_start, true)}–${clock(moment.shot_end, true)}`);
    button.append(contact, line, range);
    if (moment.evidence_window && moment.evidence_frames > 0) {
      const [start, end] = moment.evidence_window;
      button.append(element("span", "moment-range",
        `Evidence near match · ${clock(start, true)}–${clock(end, true)}`));
    }
    button.addEventListener("click", () => {
      byId("playback-error").hidden = true;
      video.currentTime = moment.seek;
      clipEnd = moment.clip_end;
      chooseMoment(moment);
      matchButton.textContent = `Play match at ${clock(moment.seek, true)}`;
      matchButton.onclick = () => button.click();
      video.play().catch(() => { byId("playback-error").hidden = false; });
    });
    return button;
  }));
  dialog.showModal();
  prepareSave(clip, job, selected);
}

video.addEventListener("timeupdate", () => {
  if (clipEnd !== null && video.currentTime >= clipEnd && !video.paused) video.pause();
});
video.addEventListener("error", () => {
  if (dialog.open) byId("playback-error").hidden = false;
});
dialog.addEventListener("close", () => {
  video.pause();
  video.removeAttribute("src");
  video.load();
  const next = document.activeElement;
  if (returnFocus?.isConnected) returnFocus.focus({ preventScroll: true });
  else if (!next || next === document.body) byId("results-title").scrollIntoView({ block: "nearest" });
});

const priorJob = sessionStorage.getItem("afterimage-job");
if (priorJob) {
  try {
    lastSearch = JSON.parse(sessionStorage.getItem("afterimage-search"));
    if (lastSearch) {
      byId("sequence").checked = !!lastSearch.sequence;
      // A restored result should never force the next prompt into offline mode.
      prompt.value = lastSearch.query;
      byId("terms").value = lastSearch.terms;
      byId("avoid").value = lastSearch.avoid;
    }
  } catch (_) {}
  currentJob = priorJob;
  poll(priorJob).catch(() => {
    if (currentJob === priorJob) {
      currentJob = "";
      sessionStorage.removeItem("afterimage-job");
    }
  });
}


function selectedSources() {
  return [...form.querySelectorAll("[name=source]:checked")].map(input => input.value);
}

function reelProgress(reel) {
  const percent = reel.duration ? ` · ${Math.min(100, Math.floor(100 * reel.seconds / reel.duration))}%` : "";
  return `${reel.title} · indexed through ${clock(reel.seconds)}${percent}`;
}

async function refreshLibrary() {
  try {
    const data = Object.values(await request("/api/index"));
    const reels = data.reduce((total, source) => total + source.reels, 0);
    const shots = data.reduce((total, source) => total + source.shots, 0);
    byId("library-count").textContent = `${reels.toLocaleString()} reels · ${shots.toLocaleString()} shots`;
  } catch (_) {
    byId("library-count").textContent = "";
  }
}

function setIndexBusy(busy) {
  byId("library").querySelectorAll("button").forEach(button => { button.disabled = busy; });
}

async function watchIndex(job) {
  const status = byId("index-status");
  const details = byId("index-details");
  while (true) {
    const data = await request(`/api/search/${job}`);
    status.hidden = false;
    const progress = data.candidates ? ` · ${data.processed}/${data.candidates} reels checked` : "";
    status.textContent = `${data.stage}${progress} · ${data.shots.toLocaleString()} shots`;
    const messages = [
      ...Object.values(data.reels).map(reelProgress),
      ...data.completed.map(reel => `${reel.title} · ${reel.shots} indexed shots`),
      ...Object.entries(data.sources).flatMap(([source, entry]) => entry.message ? [`${archives[source]}: ${entry.message}`] : []),
      ...data.issues,
    ];
    details.hidden = !messages.length;
    details.replaceChildren(...messages.map(message => element("li", "", message)));
    if (data.state !== "running") return;
    await new Promise(resolve => setTimeout(resolve, 1500));
  }
}

async function startIndex(mode) {
  const status = byId("index-status");
  status.hidden = false;
  status.textContent = "Finding reels to index";
  byId("index-details").hidden = true;
  setIndexBusy(true);
  try {
    const { id } = await request("/api/index", { mode, sources: selectedSources(), links: byId("reel-links").value });
    sessionStorage.setItem("afterimage-import", id);
    await watchIndex(id);
  } catch (problem) {
    status.textContent = problem.message;
  } finally {
    sessionStorage.removeItem("afterimage-import");
    setIndexBusy(false);
    refreshLibrary();
  }
}

byId("browse-index").addEventListener("click", () => startIndex("catalog"));
byId("previous-index").addEventListener("click", () => startIndex("previous"));
byId("link-index").addEventListener("submit", event => {
  event.preventDefault();
  startIndex("links");
});
const priorImport = sessionStorage.getItem("afterimage-import");
if (priorImport) {
  byId("library").open = true;
  setIndexBusy(true);
  watchIndex(priorImport).catch(() => {}).finally(() => {
    sessionStorage.removeItem("afterimage-import");
    setIndexBusy(false);
    refreshLibrary();
  });
}
refreshLibrary();


async function backgroundIndex(sources) {
  const list = byId("crawl-status");
  try {
    const state = await request("/api/crawl", sources === undefined ? undefined : {sources});
    list.replaceChildren(...Object.entries(state).map(([source, row]) => element(
      "li", "", `${archives[source]} · ${row.exhausted ? "Catalog traversed" : row.enabled ? "Background indexing on" : "Paused"} · ${row.checked} reels checked${row.deferred ? ` · ${row.deferred} deferred` : ""}${row.message ? ` · ${row.message}` : ""}`
    )));
    if (sources !== undefined) refreshLibrary();
  } catch (problem) {
    if (sources !== undefined) list.replaceChildren(element("li", "", problem.message));
  }
}
byId("start-crawl").addEventListener("click", () => {
  const sources = selectedSources();
  if (sources.length) backgroundIndex(sources);
});
byId("pause-crawl").addEventListener("click", () => backgroundIndex([]));
backgroundIndex();
setInterval(() => {
  if (byId("library").open && !document.hidden) {
    backgroundIndex();
    refreshLibrary();
  }
}, 10000);


async function semanticStatus(settings) {
  try {
    const state = await request("/api/semantic", settings);
    byId("semantic-status").textContent = `${state.shots} shots from ${state.media} videos${state.archive_reels ? ` · ${state.archive_reels} archive reels available for indexing` : ""} · ${state.current || (state.enabled ? "Background indexing on" : "Background indexing paused")}${state.failed ? ` · ${state.failed} deferred` : ""}`;
    byId("semantic-index").disabled = state.enabled && !state.failed;
    byId("semantic-index").textContent = state.failed ? "Start indexing and retry deferred reels" : "Start archive shot indexing";
    byId("semantic-pause").disabled = !state.enabled;
  } catch (problem) {
    byId("semantic-status").textContent = problem.message;
  }
}

byId("semantic-index").addEventListener("click", () => semanticStatus({enabled:true,retry:true}));
byId("semantic-pause").addEventListener("click", () => semanticStatus({enabled:false}));
byId("semantic-panel").addEventListener("toggle", () => {
  if (byId("semantic-panel").open) semanticStatus();
});
setInterval(() => {
  if (byId("semantic-panel").open && !document.hidden) semanticStatus();
}, 10000);

byId("semantic-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  const result = byId("semantic-results");
  button.disabled = true;
  result.textContent = "Searching local shot vectors…";
  try {
    const data = await request("/search", {query:byId("semantic-prompt").value,limit:20}, 120000);
    const rows = data.results.map(shot => {
      const row = element("div", "saved-row");
      row.append(element("strong", "", shot.title || shot.media_id),
                 element("div", "progress", `${clock(shot.start_time,true)}–${clock(shot.end_time,true)} · Match frame ${clock(shot.keyframe_timestamp,true)} · ${shot.score.toFixed(3)} similarity`));
      if (shot.source_page && shot.file_path.startsWith("https://")) {
        const open = element("a", "jump", "Open source at match ↗");
        open.href = `${shot.file_path}#t=${shot.keyframe_timestamp}`;
        open.target = "_blank";
        open.rel = "noopener";
        row.append(open);
      }
      return row;
    });
    result.replaceChildren(...rows);
    if (!rows.length) result.textContent = "No SigLIP shots are indexed yet.";
  } catch (problem) {
    result.textContent = problem.message;
  } finally {
    button.disabled = false;
  }
});
