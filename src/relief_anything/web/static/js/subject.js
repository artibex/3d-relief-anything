// "Cut out subject": start the model for a photo, show progress, apply and undo it.
import * as api from "./api.js";
import { announce, byId, errorText } from "./dom.js";
import { codeText, t } from "./i18n.js";
// The chosen background and the current upload.
import { model } from "./state.js";

const POLL_MS = 1000; // the server is asked about once a second
const ACTIVE = new Set(["queued", "running"]);
// The buttons share one place, the texts another one below.
const BUTTONS = ["subject-start", "subject-cancel", "subject-back"];
const TEXTS = ["subject-hint", "subject-progress", "subject-active", "subject-note"];

let available = false; // the server has the model
let pixels = false; // drawings (SVG) have no photo background
let uploadId = null; // upload the box belongs to
let run = null; // {started, position} while the model works
let note = null; // {warning}, {key} or {error}: why nothing changed
let ready = false; // a cut-out is stored for this upload
let previous = "auto"; // background before the cut-out
let timer = 0;
let apply = () => {}; // (background) => set the control value

// The server may forget the feature only after a restart.
export const setSubjectAvailable = (flag) => { available = flag; };

const shown = () => available && pixels && model.upload !== null;
const inUse = () => model.values.background === "subject";

// Only one of the stacked elements is visible; the others keep the room.
function reveal(ids, chosen) {
  ids.forEach((id) => byId(id).classList.toggle("off", id !== chosen));
}

// Warnings and failures are translated by their code.
function noteText() {
  if (!note) return "";
  if (note.error) return errorText({ code: note.error });
  // The server names the reason by a code.
  if (note.warning) return codeText("warning", note.warning);
  // Anything else is an ordinary text key.
  return t(note.key);
}

// Seconds since the button was pressed, or the place in the queue.
function progressText() {
  if (!run) return "";
  if (run.position) return t("subject_queued", { position: run.position });
  // Counted in the browser, so it moves even when an answer is late.
  const seconds = Math.round((Date.now() - run.started) / 1000);
  return t("subject_running", { seconds });
}

// The select offers "subject" only while a stored cut-out exists.
function renderOption() {
  const select = byId("background");
  const option = select.querySelector("option[value=subject]");
  // The offer exists only after a run.
  if (ready && !option) {
    // Added once; the list itself is rebuilt with the language.
    select.append(new Option(t("background_subject"), "subject"));
  } else if (option) {
    // Gone with the upload, renamed with the language.
    if (!ready) option.remove();
    else option.textContent = t("background_subject");
  }
  select.value = model.values.background;
}

// Start, cancel or the way back.
const activeButton = () => {
  if (run) return "subject-cancel";
  return inUse() ? "subject-back" : "subject-start";
};

// A running model beats an old note, a note beats the standing texts.
const activeText = () => {
  if (run) return "subject-progress";
  if (note) return "subject-note";
  // Nothing happened yet: say what it does.
  return inUse() ? "subject-active" : "subject-hint";
};

// Called whenever the controls are redrawn.
export function renderSubject() {
  byId("subject-box").hidden = !shown();
  renderOption();
  // A hidden box needs no texts.
  if (!shown()) return;
  // Texts first, so the visible one is never empty.
  byId("subject-note").textContent = noteText();
  byId("subject-progress").textContent = progressText();
  reveal(BUTTONS, activeButton());
  // The other texts keep the room.
  reveal(TEXTS, activeText());
}

// The focus must not vanish together with the button that held it.
function keepFocus(action) {
  const focused = byId("subject-box").contains(document.activeElement);
  action();
  // The visible button may be another one now.
  renderSubject();
  // Somebody working elsewhere is not pulled back.
  if (!focused) return;
  byId("subject-box").querySelector("button:not(.off)")?.focus({ preventScroll: true });
}

// Stop polling and forget the run.
function endRun() {
  clearTimeout(timer);
  run = null;
}

// Say why the run did not work; the model stays as it was.
function fail(error) {
  // The general sentence about time limits speaks of sizes and colours.
  const code = error.code === "time_limit" ? "subject_time_limit" : error.code;
  keepFocus(() => {
    endRun();
    // Unknown failures get the general text.
    note = { error: code ?? "internal_error" };
  });
  announce(noteText());
}

// A finished run either changes the background or says why it did not.
function finish(status) {
  const reason = status.warnings[0];
  keepFocus(() => {
    // No further status requests.
    endRun();
    ready = true;
    note = reason ? { warning: reason } : null;
  });
  // A reason means: nothing was cut out.
  if (reason) {
    // The original is used, so nothing has to be computed again.
    announce(noteText());
    return;
  }
  announce(t("subject_done"));
  // Chosen in the list meanwhile.
  if (inUse()) return;
  // Remembered for the way back.
  previous = model.values.background;
  keepFocus(() => apply("subject"));
}

// The run was stopped, here or elsewhere.
function showCancelled() {
  keepFocus(() => {
    endRun();
    // Shown where the progress was.
    note = { key: "subject_cancelled" };
  });
}

// Act on what the server says about the run.
function follow(status) {
  if (status.state === "done") {
    finish(status);
  // The server sends the code of the failure.
  } else if (status.state === "failed") {
    fail({ code: status.error });
  } else if (!ACTIVE.has(status.state)) {
    // Also when a restart lost the run.
    showCancelled();
  } else {
    // Still waiting or working: ask again shortly.
    run = { ...run, position: status.queue_position };
    renderSubject();
    timer = setTimeout(poll, POLL_MS);
  }
}

// One status request of the running cut-out.
async function poll() {
  const asked = uploadId;
  try {
    // The only way the page learns about progress.
    const status = await api.subjectStatus(asked);
    // Another picture or a cancel arrived meanwhile.
    if (asked === uploadId && run) follow(status);
  } catch (error) {
    if (asked !== uploadId || !run) return;
    // A short network hiccup must not lose a run that goes on.
    if (error.code === "network" || error.code === "rate_limited") {
      timer = setTimeout(poll, POLL_MS * 3);
    } else fail(error);
  }
}

// The button was pressed: ask the server to run the model.
async function start() {
  if (run) return;
  const asked = uploadId;
  // The page shows the run before the server answered.
  keepFocus(() => {
    run = { started: Date.now(), position: 0 };
    note = null;
  });
  // Spoken once; the counting seconds stay silent.
  announce(t("subject_started"));
  try {
    const status = await api.startSubject(asked);
    // A new picture was chosen meanwhile.
    if (asked !== uploadId) return;
    // Cancelled before the server had answered: stop what has just begun.
    if (!run) {
      if (ACTIVE.has(status.state)) await api.cancelSubject(asked);
      return;
    }
    // A stored cut-out is done at once.
    follow(status);
  } catch (error) {
    if (asked === uploadId) fail(error);
  }
}

// The page reacts at once; the server ends the process meanwhile.
async function cancel() {
  const asked = uploadId;
  showCancelled();
  // Screen readers hear it at once.
  announce(t("subject_cancelled"));
  // A refused cancel only means that the run has ended by itself.
  await api.cancelSubject(asked).catch(() => {});
}

// Back to the background that was chosen before the cut-out.
function back() {
  note = null;
  keepFocus(() => apply(previous));
}

// A new picture: forget the old run and end its process on the server.
export function openSubject(upload, file) {
  closeSubject();
  uploadId = upload.id;
  // The type of the chosen file tells drawings from photos.
  pixels = !(file.type === "image/svg+xml" || /\.svg$/i.test(file.name));
  renderSubject();
}

// Nothing of the old picture may reach the next one.
export function closeSubject() {
  if (run) api.cancelSubject(uploadId).catch(() => {});
  endRun();
  // Late answers no longer match.
  uploadId = null;
  note = null;
  ready = false;
  // The next picture starts from automatic.
  previous = "auto";
}

// Wiring, once.
export function setUpSubject(applyBackground) {
  apply = applyBackground;
  byId("subject-start").addEventListener("click", start);
  // Each button has one job.
  byId("subject-cancel").addEventListener("click", cancel);
  byId("subject-back").addEventListener("click", back);
}
