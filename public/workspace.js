"use strict";

const projectPicker = byId("project-select");
const saveDestination = byId("save-project");
const saveForm = byId("save-footage");
const saveLength = byId("save-length");
const inPoint = byId("in-point");
const outPoint = byId("out-point");
const previewDialog = byId("workspace-preview");
const previewVideo = byId("workspace-video");
let workspaceData = { saved: [], projects: [] };
let workspaceVersion = "";
let selectedProject = localStorage.getItem("afterimage-project") || "";
let saveContext = null;
let exportPolling = false;
let previewStop = null;
let timelinePreview = [];
let timelinePosition = -1;
let draftProject = "";

function workspaceStatus(message) {
  const status = byId("workspace-status");
  status.textContent = message;
  status.hidden = !message;
}

function saveStatus(message) {
  const status = byId("save-status");
  status.textContent = message;
  status.hidden = !message;
}

function actionButton(label, action, disabled = false) {
  const button = element("button", "secondary", label);
  button.type = "button";
  button.disabled = disabled;
  button.addEventListener("click", action);
  return button;
}

function linked(label, address, className = "") {
  const link = element("a", className, label);
  link.href = address;
  if (address.startsWith("https://")) {
    link.target = "_blank";
    link.rel = "noopener";
  }
  return link;
}

function projectOptions(select, addLibrary) {
  const prior = select.value;
  const options = workspaceData.projects.map(project => {
    const option = element("option", "", project.name);
    option.value = project.id;
    return option;
  });
  if (addLibrary) {
    const option = element("option", "", "Library only");
    option.value = "";
    options.unshift(option);
  }
  select.replaceChildren(...options);
  if ([...select.options].some(option => option.value === prior)) select.value = prior;
}

async function refreshWorkspace(force = false) {
  const data = await request("/api/workspace");
  const version = JSON.stringify(data);
  if (force || workspaceVersion !== version) {
    workspaceVersion = version;
    workspaceData = data;
    renderWorkspace();
  }
  if (!exportPolling && data.projects.some(project => project.exports.some(job => job.state === "running"))) {
    exportPolling = true;
    scheduleExportPoll();
  }
  return data;
}

function scheduleExportPoll() {
  setTimeout(async () => {
    try {
      const data = await refreshWorkspace();
      if (data.projects.some(project => project.exports.some(job => job.state === "running"))) {
        scheduleExportPoll();
        return;
      }
    } catch (problem) {
      workspaceStatus(problem.message);
    }
    exportPolling = false;
  }, 1500);
}

function savedRange(clip) {
  if (clip.end === null) return `Full source · ${clock(clip.reel.duration)}`;
  return `${clock(clip.start, true)}–${clock(clip.end, true)}`;
}

function showWorkspaceVideo(title, label, source, poster, end, start = 0) {
  previewStop = end;
  byId("workspace-preview-title").textContent = title;
  byId("preview-label").textContent = label;
  if (poster) previewVideo.poster = poster;
  else previewVideo.removeAttribute("poster");
  previewVideo.src = start ? `${source}#t=${start}` : source;
  previewDialog.showModal();
}

function nextPreview() {
  const clip = timelinePreview[++timelinePosition];
  if (!clip) {
    timelinePreview = [];
    previewVideo.pause();
    return;
  }
  previewStop = clip.end;
  byId("preview-label").textContent = `Clip ${timelinePosition + 1} of ${timelinePreview.length} · ${clip.reel.title}`;
  previewVideo.src = `${clip.reel.preview}#t=${clip.start}`;
  previewVideo.play().catch(() => {});
}

function previewTimeline(project, clips) {
  showWorkspaceVideo(project.name, "Rough cut", clips[0].reel.preview, "", clips[0].end, clips[0].start);
  timelinePreview = clips;
  timelinePosition = -1;
  nextPreview();
}

previewVideo.addEventListener("timeupdate", () => {
  if (previewStop === null || previewVideo.currentTime < previewStop) return;
  if (timelinePreview.length) nextPreview();
  else previewVideo.pause();
});
previewVideo.addEventListener("ended", () => {
  if (timelinePreview.length) nextPreview();
});
previewDialog.addEventListener("close", () => {
  timelinePreview = [];
  previewVideo.pause();
  previewVideo.removeAttribute("src");
  previewVideo.load();
});

function previewSaved(clip) {
  showWorkspaceVideo(clip.reel.title, savedRange(clip), clip.reel.preview, clip.reel.poster, clip.end, clip.start);
}

function clipLabel(clip) {
  const body = element("div", "saved-copy");
  body.append(element("strong", "", clip.reel.title),
              element("span", "saved-range", `${archives[clip.reel.source] || "Archive"} · ${savedRange(clip)}`));
  return body;
}

function savedRow(clip, project) {
  const row = element("article", "saved-row");
  const copy = clipLabel(clip);
  const actions = element("div", "saved-actions");
  actions.append(actionButton("Preview", () => previewSaved(clip)), linked("Source ↗", clip.reel.page));
  const original = clip.reel.files?.find(file => file.original);
  if (original) actions.append(linked("Original file ↗", original.url));
  if (project) {
    actions.append(actionButton("Add to open project", event => updateProjectItem(project.id, clip.id, "add", event.currentTarget),
                               project.items.includes(clip.id)));
  }
  row.append(copy, actions);
  return row;
}

function renderWorkspace() {
  const projects = workspaceData.projects;
  if (!projects.some(project => project.id === selectedProject)) selectedProject = projects[0]?.id || "";
  const active = projects.find(project => project.id === selectedProject);
  projectOptions(projectPicker, false);
  projectPicker.value = selectedProject;
  projectOptions(saveDestination, true);
  projectOptions(byId("clip-destination"), true);
  byId("project-picker").hidden = !projects.length;

  const list = byId("saved-list");
  list.replaceChildren(...workspaceData.saved.map(clip => savedRow(clip, active)));
  if (!workspaceData.saved.length) {
    list.append(element("p", "empty", "Open a search result to save a full source or a selected range."));
  }

  const board = byId("project-board");
  board.replaceChildren();
  if (!active) {
    board.append(element("p", "empty", "Create a project to collect and arrange saved footage."));
    return;
  }
  const items = new Map(workspaceData.saved.map(clip => [clip.id, clip]));
  if (!active.items.length) {
    board.append(element("p", "empty", "Add footage from the library or directly from a search result."));
  } else {
    const timeline = element("ol", "timeline");
    active.items.forEach((id, index) => {
      const clip = items.get(id);
      if (!clip) return;
      const row = element("li", "timeline-row");
      const actions = element("div", "saved-actions");
      actions.append(actionButton("Preview", () => previewSaved(clip)));
      for (const [label, action, disabled] of [
        ["Move up", "up", index === 0], ["Move down", "down", index === active.items.length - 1],
        ["Remove", "remove", false],
      ]) {
        const button = actionButton(label, event => updateProjectItem(active.id, id, action, event.currentTarget), disabled);
        button.setAttribute("aria-label", `${label} ${clip.reel.title}`);
        actions.append(button);
      }
      if (active.labels?.[id]) row.append(element("span", "beat-label", active.labels[id]));
      row.append(clipLabel(clip), actions, trimEditor(active, clip));
      timeline.append(row);
    });
    board.append(timeline);
  }

  const controls = element("div", "project-tools");
  const clips = active.items.map(id => items.get(id)).filter(Boolean);
  if (clips.length) {
    const length = clips.reduce((sum, clip) => sum + (clip.end ?? clip.reel.duration) - clip.start, 0);
    board.append(element("p", "progress", `${clips.length} clips · ${clock(length, true)}`));
    controls.append(actionButton("Preview cut", () => previewTimeline(active, clips)));
  }
  const saveProject = linked("Download project file ↓", `/api/project/${active.id}/file`, "secondary");
  const order = element("select", "assembly-order");
  order.setAttribute("aria-label", "Assembly order");
  for (const [value, label] of [["project", "Project order"], ["vibe", "Highest vibe first"]]) {
    const option = element("option", "", label);
    option.value = value;
    order.append(option);
  }
  const rendering = projects.some(project => project.exports.some(job => job.state === "running"));
  controls.append(saveProject, order, actionButton("Assemble silent MP4",
    event => exportProject(active.id, order.value, event.currentTarget), !active.items.length || rendering));
  board.append(controls);
  if (active.exports.length) {
    const heading = element("h4", "", "Project videos");
    const outputs = element("ul", "export-list");
    for (const job of active.exports) {
      const row = element("li", "", job.state === "running" ? `${job.message} · ${job.processed}/${job.total}` : job.message);
      if (job.state === "done") {
        const controls = element("div", "saved-actions");
        controls.append(actionButton("Play video", () => showWorkspaceVideo(active.name, "Project video", job.url, "", null)),
                        linked("Download MP4 ↓", `${job.url}?download=1`));
        row.append(controls);
      }
      outputs.append(row);
    }
    board.append(heading, outputs);
  }
}

projectPicker.addEventListener("change", () => {
  selectedProject = projectPicker.value;
  localStorage.setItem("afterimage-project", selectedProject);
  workspaceStatus("");
  renderWorkspace();
});

byId("create-project").addEventListener("submit", async event => {
  event.preventDefault();
  const name = byId("project-name");
  const button = event.submitter;
  button.disabled = true;
  try {
    const project = await request("/api/project", { name: name.value });
    selectedProject = project.id;
    localStorage.setItem("afterimage-project", selectedProject);
    name.value = "";
    await refreshWorkspace(true);
    workspaceStatus("Project created.");
  } catch (problem) {
    workspaceStatus(problem.message);
  } finally {
    button.disabled = false;
  }
});

async function updateProjectItem(project, saved, action, button) {
  button.disabled = true;
  try {
    await request("/api/project/item", { project, saved, action });
    await refreshWorkspace(true);
    workspaceStatus({add: "Added to project.", remove: "Removed from project.", up: "Project order updated.", down: "Project order updated."}[action]);
  } catch (problem) {
    button.disabled = false;
    workspaceStatus(problem.message);
  }
}

async function exportProject(project, order, button) {
  button.disabled = true;
  try {
    await request("/api/project/export", { project, order });
    workspaceStatus("");
    await refreshWorkspace(true);
  } catch (problem) {
    button.disabled = false;
    workspaceStatus(problem.message);
  }
}

function chooseMoment(moment) {
  const duration = saveContext?.clip.duration ?? moment.end;
  if (saveContext && (moment.clip_start < Number(inPoint.min) || moment.clip_end > Number(outPoint.max))) {
    setTrimView(0, duration);
  }
  inPoint.value = moment.clip_start;
  outPoint.value = Math.min(duration, Math.max(moment.clip_start + .04, moment.clip_end)).toFixed(3);
  clipEnd = Number(outPoint.value);
  paintTrim();
}

function updateSaveControls() {
  const full = saveLength.value === "full";
  byId("trim-fields").hidden = full;
  clipEnd = full ? null : outPoint.valueAsNumber;
  inPoint.disabled = full;
  outPoint.disabled = full;
  byId("save-clip").textContent = saveDestination.value ? "Save to project" : "Save to library";
}

function prepareSave(clip, job, moment = clip.moments[0]) {
  saveContext = { clip, job, frames: null };
  saveStatus("");
  saveLength.value = "range";
  saveDestination.value = "";
  setTrimView(0, clip.duration);
  chooseMoment(moment);
  updateSaveControls();
}

saveLength.addEventListener("change", updateSaveControls);
saveDestination.addEventListener("change", updateSaveControls);
function setTrimView(start, end) {
  for (const input of [inPoint, outPoint]) {
    input.min = start;
    input.max = end;
  }
  byId("trim-zoom").textContent = start === 0 && end === saveContext.clip.duration
    ? "Zoom to selection" : "Show full reel";
  const track = byId("trim-stills");
  const context = saveContext;
  track.replaceChildren();
  context.frames ??= request("/api/filmstrip", {job: context.job, clip: context.clip.id})
    .then(data => data.frames);
  context.frames.then(frames => {
    if (saveContext !== context || Number(inPoint.min) !== start || Number(inPoint.max) !== end) return;
    if (!frames.length) {
      track.textContent = "Thumbnails are still being indexed";
      return;
    }
    const thumbnails = Array.from({length: 12}, (_, index) => {
      const position = start + (end - start) * (index + .5) / 12;
      const frame = frames.reduce((best, candidate) =>
        Math.abs(candidate.time - position) < Math.abs(best.time - position) ? candidate : best);
      const thumb = element("button", "trim-still");
      thumb.type = "button";
      thumb.setAttribute("aria-label", `Seek to ${clock(position, true)}`);
      const img = element("img");
      img.src = frame.url;
      img.alt = "";
      thumb.append(img);
      thumb.addEventListener("click", () => { video.pause(); video.currentTime = position; });
      return thumb;
    });
    track.replaceChildren(...thumbnails);
  }).catch(() => {
    if (saveContext === context) {
      context.frames = null;
      track.textContent = "Thumbnails unavailable";
    }
  });
}

function paintTrim() {
  const start = inPoint.valueAsNumber;
  const end = outPoint.valueAsNumber;
  const left = Number(inPoint.min);
  const span = Number(inPoint.max) - left || 1;
  const band = byId("trim-band");
  band.style.left = `${100 * (start - left) / span}%`;
  band.style.right = `${100 * (1 - (end - left) / span)}%`;
  inPoint.setAttribute("aria-valuetext", clock(start, true));
  outPoint.setAttribute("aria-valuetext", clock(end, true));
  byId("trim-label").textContent = `${clock(start, true)} – ${clock(end, true)} · ${(end - start).toFixed(2)}s`;
}
for (const input of [inPoint, outPoint]) {
  input.addEventListener("input", () => {
    if (input === inPoint) inPoint.value = Math.min(inPoint.valueAsNumber, outPoint.valueAsNumber - .04);
    else outPoint.value = Math.max(outPoint.valueAsNumber, inPoint.valueAsNumber + .04);
    clipEnd = outPoint.valueAsNumber;
    video.pause();
    video.currentTime = input.valueAsNumber;
    paintTrim();
  });
}
byId("trim-zoom").addEventListener("click", () => {
  if (!saveContext) return;
  const start = inPoint.valueAsNumber, end = outPoint.valueAsNumber;
  const full = Number(inPoint.min) === 0 && Number(inPoint.max) === saveContext.clip.duration;
  const padding = Math.max(2, (end-start)*.4);
  setTrimView(full ? Math.max(0,start-padding) : 0,
              full ? Math.min(saveContext.clip.duration,end+padding) : saveContext.clip.duration);
  inPoint.value = start;
  outPoint.value = end;
  paintTrim();
});
byId("trim-preview").addEventListener("click", () => {
  video.currentTime = inPoint.valueAsNumber;
  clipEnd = outPoint.valueAsNumber;
  video.play().catch(() => {});
});
byId("trim-download").addEventListener("click", event => {
  if (!saveContext) return;
  downloadHighlight(saveContext.clip, {clip_start: inPoint.valueAsNumber, clip_end: outPoint.valueAsNumber},
                    saveContext.job, event.currentTarget, true);
});
saveForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (!saveContext) return;
  const { clip, job } = saveContext;
  const button = byId("save-clip");
  const project = saveDestination.value;
  button.disabled = true;
  try {
    await request("/api/library", {
      clip: clip.id, job, project, full: saveLength.value === "full",
      start: inPoint.valueAsNumber, end: outPoint.valueAsNumber,
    });
    if (project) {
      selectedProject = project;
      localStorage.setItem("afterimage-project", project);
    }
    await refreshWorkspace(true);
    saveStatus(project ? "Saved to the library and project." : "Saved to the library.");
  } catch (problem) {
    saveStatus(problem.message);
  } finally {
    button.disabled = false;
  }
});

refreshWorkspace().catch(problem => workspaceStatus(problem.message));

function trimEditor(project, clip) {
  const details = element("details", "timeline-trim");
  details.append(element("summary", "", "Edit trim"));
  const form = element("form", "timeline-trim-form");
  for (const [labelText, value, name] of [
    ["Start (sec)", clip.start, "start"], ["End (sec)", clip.end ?? clip.reel.duration, "end"],
  ]) {
    const label = element("label", "", labelText);
    const input = element("input");
    input.name = name;
    input.type = "number";
    input.step = ".001";
    input.min = "0";
    input.max = clip.reel.duration;
    input.required = true;
    input.value = Number(value.toFixed(3));
    label.append(input);
    form.append(label);
  }
  const save = element("button", "secondary", "Update trim");
  save.type = "submit";
  form.append(save);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    save.disabled = true;
    try {
      await request("/api/project/trim", {
        project: project.id, saved: clip.id,
        start: form.elements.start.valueAsNumber, end: form.elements.end.valueAsNumber,
      });
      await refreshWorkspace(true);
      workspaceStatus("Trim updated.");
    } catch (problem) {
      workspaceStatus(problem.message);
      save.disabled = false;
    }
  });
  details.append(form);
  return details;
}

function highlightRequest(clip, moment, job) {
  return { clip: clip.id, job, start: moment.clip_start, end: moment.clip_end };
}

async function saveHighlight(clip, moment, job, button) {
  button.disabled = true;
  const project = byId("clip-destination").value;
  try {
    await request("/api/library", { ...highlightRequest(clip, moment, job), project });
    if (project) {
      selectedProject = project;
      localStorage.setItem("afterimage-project", project);
    }
    await refreshWorkspace(true);
    button.textContent = project ? "Added" : "Saved";
    byId("clip-feedback").textContent = project ? "Clip added to the selected project." : "Clip saved to the library.";
    byId("clip-feedback").hidden = false;
  } catch (problem) {
    button.textContent = "Retry";
    button.title = problem.message;
    error(problem.message);
  } finally {
    button.disabled = false;
  }
}

async function downloadHighlight(clip, moment, job, button, keepButton = false) {
  button.disabled = true;
  button.textContent = "Preparing…";
  try {
    const { id } = await request("/api/clip", highlightRequest(clip, moment, job));
    let render;
    do {
      render = await request(`/api/clip/${id}`);
      if (render.state === "running") await new Promise(resolve => setTimeout(resolve, 900));
    } while (render.state === "running");
    if (render.state === "error") throw new Error(render.message);
    const link = linked("↓ MP4", `${render.url}?download=clip`, "secondary");
    link.download = `afterimage-clip-${id.slice(0, 8)}.mp4`;
    if (keepButton) {
      button.after(link);
      link.click();
      link.remove();
      button.textContent = "Download trim ↓";
    } else {
      button.replaceWith(link);
      link.click();
    }
  } catch (problem) {
    button.textContent = keepButton ? "Retry download" : "Retry MP4";
    if (keepButton) saveStatus(problem.message);
    else error(problem.message);
  } finally {
    button.disabled = false;
  }
}

const draftForm = byId("draft-form");
const draftButton = draftForm.querySelector("[type=submit]");
const draftStatus = byId("draft-status");
const draftDetails = byId("draft-details");
const openDraft = byId("open-draft");

async function watchDraft(id) {
  while (true) {
    const data = await request(`/api/search/${id}`);
    const progress = data.candidates ? ` · ${data.processed}/${data.candidates} reels checked` : "";
    draftStatus.textContent = data.project
      ? `Rough cut ready · ${data.draft_clips} clips · ${clock(data.draft_seconds, true)}`
      : data.stage + progress;
    const lines = data.project
      ? (data.missing || []).map(beat => `No strong footage found for: ${beat}`)
      : [...Object.values(data.reels).map(reelProgress), ...data.issues].slice(0, 8);
    draftDetails.hidden = !lines.length;
    draftDetails.replaceChildren(...lines.map(line => element("li", "", line)));
    if (data.state !== "running") {
      if (data.project) {
        draftProject = data.project;
        openDraft.hidden = false;
        await refreshWorkspace(true);
      } else if (!data.issues.length) {
        draftDetails.hidden = false;
        draftDetails.append(element("li", "", "Try naming the subjects you want on screen or build more shot coverage."));
      }
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 1200));
  }
}

draftForm.addEventListener("submit", async event => {
  event.preventDefault();
  draftButton.disabled = true;
  draftStatus.hidden = false;
  draftStatus.textContent = "Planning the edit";
  draftDetails.hidden = true;
  openDraft.hidden = true;
  try {
    const { id } = await request("/api/draft", {
      brief: byId("draft-brief").value, name: byId("draft-name").value,
      duration: byId("draft-duration").valueAsNumber, sources: selectedSources(),
      indexed_only: byId("scope").value === "local",
    });
    sessionStorage.setItem("afterimage-draft", id);
    await watchDraft(id);
  } catch (problem) {
    draftStatus.textContent = problem.message;
  } finally {
    sessionStorage.removeItem("afterimage-draft");
    draftButton.disabled = false;
  }
});

const priorDraft = sessionStorage.getItem("afterimage-draft");
if (priorDraft) {
  byId("draft-panel").open = true;
  draftStatus.hidden = false;
  draftButton.disabled = true;
  watchDraft(priorDraft).catch(problem => { draftStatus.textContent = problem.message; }).finally(() => {
    sessionStorage.removeItem("afterimage-draft");
    draftButton.disabled = false;
  });
}
byId("draft-nav").addEventListener("click", () => { byId("draft-panel").open = true; });
openDraft.addEventListener("click", () => {
  selectedProject = draftProject;
  localStorage.setItem("afterimage-project", draftProject);
  renderWorkspace();
  byId("workspace").scrollIntoView({ behavior: "smooth", block: "start" });
});

if (location.hash === "#draft-panel") byId("draft-panel").open = true;
