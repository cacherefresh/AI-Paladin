/*
 * AI-Paladin for VS Code: the posture in the status bar, the console as a
 * side-bar chat, and reviewed edits.
 *
 * This extension is a CLIENT. Routing, the keyword gate, the model-origin
 * rule and the egress guard all live in the router's OS process; nothing
 * here decides what may leave the machine, and the extension has no command
 * that changes the posture. Every piece of logic moved out here would be
 * logic outside the perimeter, so the client stays as thin as it can.
 *
 * THE ONE THING IT DOES TO YOUR FILES: apply an edit the on-prem model
 * proposed, and only when a person presses Accept on that edit's diff.
 *   - The router never writes a file. It sends a proposal: a path, the
 *     SHA-256 of the file it was made against, and the proposed content.
 *   - Before showing the diff, and again before applying, this extension
 *     checks the path is inside the open workspace folder and the file on
 *     disk still has that SHA-256. If not, nothing is applied.
 *   - Reject, closing the prompt, an untrusted workspace or any failed
 *     check all leave the file untouched. The outcome is reported back to
 *     the router's audit log.
 *
 * GETTING STARTED. When the router is not running, the side bar offers to
 * install it and start it. Both run a command in a VS Code terminal, as the
 * person, where they can read it: never sudo, and only after a click (the
 * install also asks first, showing the exact command, because it downloads
 * the package). The commands come from this extension or from machine-level
 * settings; a workspace cannot set them. Ollama and the models are set up
 * afterwards by the router's own setup page, behind the router's checks.
 *
 * Honest scope: the webview is a renderer inside VS Code's process tree. It
 * speaks only to loopback, but the router's guard has no visibility into
 * it, and VS Code itself is not inside the perimeter. The router and VS
 * Code must run on the same machine (not Remote-SSH, WSL or a browser
 * editor). See docs/ROADMAP.md section 5.
 */

const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");
const vscode = require("vscode");

const OFFLINE_POLL_MS = 10000;   // back off when the router is down
const WAITING_POLL_MS = 1500;    // just after Install or Start was pressed
const TERMINAL_NAME = "AI-Paladin";
const WALKTHROUGH = "cacherefresh.ai-paladin#aiPaladin.start";
const WELCOME_TAB = "AI-Paladin Welcome";
const WELCOME_TITLE = "Get Started with AI-Paladin";
const WELCOME_SUBTITLE =
  "(A product of \u2102ache \u211defresh - \ud83d\udd4aPeaceOnEarth(POE)\ud83d\udc26\u200d\u2b1b)";
const WELCOME_LEAD = "From a fresh install to an on-prem chat in four steps. "
  + "Nothing is downloaded without your say-so, and nothing needs sudo.";
const REQUEST_TIMEOUT_MS = 1500; // loopback; if it is slow, it is wedged

const PROPOSED_SCHEME = "ai-paladin-proposed";

let statusItem = null;
let panel = null;
let welcome = null;            // the "AI-Paladin Welcome" tab, when open
let sideView = null;
const proposals = new Map();   // id -> proposal from the router
let timer = null;
let disposed = false;
let online = null;             // last known: is the router answering?
let foundKey = null;           // last known: where the router program is
let waitingUntil = 0;          // poll quickly until then
let wantSetup = false;         // "Set up" was asked for: show the setup page
let setupPassed = false;       // the person went on to the chat this session
let vulnState = null;          // last /api/vulns answer, for the status bar
let vulnAt = 0;                // when it was read
const VULN_POLL_MS = 10000;
let lastAlertId = null;        // null until the first answer: no old news

// ---------------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------------

function cfg() {
  return vscode.workspace.getConfiguration("aiPaladin");
}

function endpoint() {
  const raw = cfg().get("endpoint") || "http://127.0.0.1:8722";
  return String(raw).replace(/\/+$/, "");
}

function onlinePollMs() {
  return Math.max(1, Number(cfg().get("pollSeconds") || 2)) * 1000;
}

// ---------------------------------------------------------------------------
// Posture polling
// ---------------------------------------------------------------------------

async function readPosture() {
  const res = await fetch(endpoint() + "/api/posture", {
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!res.ok) throw new Error("router returned HTTP " + res.status);
  return res.json();
}

// The vulnerability scan's two scores (project, system), read from the
// router. This extension only shows them: it does not scan, and it cannot
// change a setting. A read sends nothing off this machine.
async function readVulns() {
  const res = await fetch(endpoint() + "/api/vulns", {
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
  });
  if (!res.ok) throw new Error("router returned HTTP " + res.status);
  return res.json();
}

// What the status bar adds beside the posture, and its tooltip lines.
// Always words (the band is named), never colour alone.
function vulnSummary(v) {
  if (!v || !v.chip || !v.chip_label) return { text: "", lines: [] };
  const lines = ["Known vulnerabilities: **" + v.chip_label + "**"
    + " (the highest score among open findings; project, then system)."
    + " The status bar shows the project part."];
  if (v.settings && v.settings.enabled === false) {
    lines.push("The vulnerability scan is switched off.");
  } else if (v.query_allowed === false) {
    lines.push("Nothing is sent to the vulnerability database in this posture"
      + " (" + v.query_why + "); these are the last stored results.");
  }
  lines.push("_The scan logs and reports. v0.5.0 does not block an install._");
  // Beside the posture: the project summary only. The system summary is
  // in this tooltip and in the console's Vulnerabilities panel.
  return { text: v.chip.label || v.chip_label, lines: lines };
}

// "A package that just arrived made things worse": the router raises it,
// and this shows it in the editor even when the side bar is closed. The
// alert that was already there when the extension first looked is not
// shown again. Returns the message shown, or "".
function alertFor(v) {
  const a = v && v.last_alert;
  const id = a && a.id ? String(a.id) : "";
  const first = lastAlertId === null;
  const changed = id !== (lastAlertId || "");
  lastAlertId = id;
  if (first || !changed || !id) return "";
  const text = "AI-Paladin: " + a.title + ". " + a.body;
  vscode.window.showWarningMessage(text);
  return text;
}

function schedule(ms) {
  if (disposed) return;
  if (timer) clearTimeout(timer);
  timer = setTimeout(tick, ms);
}

async function tick() {
  let state = null;
  try {
    state = await readPosture();
  } catch (err) {
    state = null;
  }
  if (!state) {
    vulnState = null;
    vulnAt = 0;
  } else if (Date.now() - vulnAt > VULN_POLL_MS) {
    vulnAt = Date.now();
    try {
      vulnState = await readVulns();
      alertFor(vulnState);
    } catch (err) {
      vulnState = null;      // an older router: the posture is still shown
    }
  }
  render(state);
  // The side bar follows the router: getting started while it is down, the
  // setup page or the chat once it answers.
  const found = findRouter();
  const key = found ? found.bin : "";
  if (online !== !!state || (!state && key !== foundKey)) {
    online = !!state;
    foundKey = key;
    showSide();
    showWelcome();
  }
  schedule(state ? onlinePollMs()
    : Date.now() < waitingUntil ? WAITING_POLL_MS : OFFLINE_POLL_MS);
}

// ---------------------------------------------------------------------------
// Getting started: install and start the router, in a terminal, on a click
// ---------------------------------------------------------------------------

// Single-quote for a POSIX shell.
function q(text) {
  return "'" + String(text).replace(/'/g, "'\\''") + "'";
}

// Where "Install" puts the router: its own virtual environment in the user's
// data folder. No sudo, and it works where the system Python refuses a plain
// `pip install` (Ubuntu 23.04 and later).
function managedVenv() {
  const data = process.env.XDG_DATA_HOME
    || path.join(os.homedir(), ".local", "share");
  return path.join(data, "ai-paladin", "venv");
}

function isProgram(file) {
  try {
    fs.accessSync(file, fs.constants.X_OK);
    return fs.statSync(file).isFile();
  } catch (err) {
    return false;
  }
}

// The router program: { bin, how } or null. A setting wins, then the folder
// Install uses, then PATH.
function findRouter() {
  const custom = String(cfg().get("command") || "").trim();
  if (custom) return { bin: custom, how: "setting" };
  const managed = path.join(managedVenv(), "bin", "ai-paladin");
  if (isProgram(managed)) return { bin: managed, how: "managed" };
  const dirs = String(process.env.PATH || "").split(path.delimiter);
  for (const dir of dirs) {
    if (dir && isProgram(path.join(dir, "ai-paladin"))) {
      return { bin: path.join(dir, "ai-paladin"), how: "path" };
    }
  }
  return null;
}

function installCommand() {
  const custom = String(cfg().get("installCommand") || "").trim();
  if (custom) return custom;
  const venv = managedVenv();
  return "python3 -m venv " + q(venv) + " && "
    + q(path.join(venv, "bin", "pip")) + " install ai-paladin";
}

function startCommand(found) {
  // --no-window: the setup page is shown in the side bar instead.
  return (found.how === "setting" ? found.bin : q(found.bin)) + " --no-window";
}

function terminal() {
  const open = (vscode.window.terminals || []).find(function (t) {
    return t.name === TERMINAL_NAME;
  });
  // The home folder, not the workspace: nothing in an opened project should
  // be in the way of these commands.
  return open || vscode.window.createTerminal({ name: TERMINAL_NAME,
                                                cwd: os.homedir() });
}

function runInTerminal(command) {
  const t = terminal();
  t.show(true);
  t.sendText(command, true);
}

async function installRouter() {
  const found = findRouter();
  if (found) {
    const go = await vscode.window.showInformationMessage(
      "AI-Paladin is already installed (" + found.bin + ").", "Start it");
    if (go === "Start it") return startRouter();
    return false;
  }
  const command = installCommand();
  const choice = await vscode.window.showInformationMessage(
    "Install the AI-Paladin router?",
    { modal: true,
      detail: "This runs in a terminal, as you, without sudo:\n\n" + command
        + "\n\nIt downloads the ai-paladin package from PyPI into its own "
        + "folder. Ollama and the models are not part of this step; the "
        + "router asks about each of those separately." },
    "Run in terminal");
  if (choice !== "Run in terminal") return false;
  runInTerminal(command);
  waitingUntil = Date.now() + 5 * 60 * 1000;
  schedule(WAITING_POLL_MS);
  return true;
}

async function startRouter() {
  if (online) {
    vscode.window.showInformationMessage("AI-Paladin is already running.");
    return false;
  }
  const found = findRouter();
  if (!found) {
    const go = await vscode.window.showInformationMessage(
      "The AI-Paladin router was not found on this machine.", "Install it");
    if (go === "Install it") return installRouter();
    return false;
  }
  runInTerminal(startCommand(found));
  waitingUntil = Date.now() + 60 * 1000;
  schedule(WAITING_POLL_MS);
  return true;
}

async function setupNeeds() {
  try {
    const res = await fetch(endpoint() + "/api/setup", {
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) return [];
    const body = await res.json();
    return Array.isArray(body.needs) ? body.needs : [];
  } catch (err) {
    return [];
  }
}

// What the side bar shows: getting started, the setup page, or the chat.
async function showSide() {
  if (!sideView) return;
  const view = sideView;
  if (!online) {
    view.webview.html = startHtml(findRouter(), installCommand());
    return;
  }
  // Setup is offered by itself until the person has moved on to the chat;
  // after that only when asked for, so it never takes the chat away.
  const setup = wantSetup
    || (!setupPassed && (await setupNeeds()).length > 0);
  wantSetup = false;
  if (sideView === view) {
    view.webview.html = consoleHtml(endpoint(), true, setup ? "setup" : "");
  }
}

// The "AI-Paladin Welcome" tab: the same four steps as the side bar, as an
// editor tab of our own. VS Code's built-in Welcome page cannot be renamed
// by an extension, so the first-run page is this one.
function welcomeHtml(found, command, running) {
  const csp = "default-src 'none'; style-src 'unsafe-inline'; "
    + "script-src 'unsafe-inline'";
  const tick = '<span class="ok">&#10003;</span> ';
  const where = found
    ? "<p>" + tick + "Found: <code>" + esc(found.bin) + "</code></p>"
    : '<p class="dim">Install runs this in a terminal, as you, with no sudo, '
      + "after you confirm:</p><pre>" + esc(command) + "</pre>";
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<style>
  body{margin:0;padding:28px 32px;line-height:1.55;max-width:760px;
    background:var(--vscode-editor-background);color:var(--vscode-foreground);
    font-family:var(--vscode-font-family);font-size:var(--vscode-font-size)}
  h1{font-size:1.9em;font-weight:600;margin:0}
  .sub{font-size:1.05em;margin:4px 0 10px;
    color:var(--vscode-textLink-foreground)}
  .lead{opacity:.85;margin:0 0 18px}
  h2{font-size:1.1em;margin:0 0 4px}
  .step{border:1px solid var(--vscode-panel-border);border-radius:6px;
    padding:12px 14px;margin:10px 0}
  .n{display:inline-block;min-width:1.6em;font-weight:700}
  .dim{opacity:.8} .ok{color:var(--vscode-testing-iconPassed,#3fb950)}
  p{margin:4px 0}
  pre,code{font-family:var(--vscode-editor-font-family);font-size:.92em}
  pre{white-space:pre-wrap;word-break:break-all;margin:6px 0;padding:6px 8px;
    background:var(--vscode-textCodeBlock-background);border-radius:4px}
  button{font:inherit;padding:5px 14px;border:0;border-radius:3px;cursor:pointer;
    margin-top:6px;background:var(--vscode-button-background);
    color:var(--vscode-button-foreground)}
  button:hover{background:var(--vscode-button-hoverBackground)}
  button.alt{background:var(--vscode-button-secondaryBackground);
    color:var(--vscode-button-secondaryForeground)}
</style>
</head>
<body>
  <h1>${esc(WELCOME_TITLE)}</h1>
  <p class="sub">${esc(WELCOME_SUBTITLE)}</p>
  <p class="lead">${esc(WELCOME_LEAD)}</p>
  <div class="step">
    <h2><span class="n">1</span>Install the router</h2>
    ${where}
    ${found ? "" : '<button id="install">Install&hellip;</button>'}
  </div>
  <div class="step">
    <h2><span class="n">2</span>Start it</h2>
    ${running
      ? "<p>" + tick + "The router is running.</p>"
      : '<p class="dim">Runs <code>ai-paladin --no-window</code> in a terminal '
        + "you can see. Stop it there with Ctrl+C.</p>"
        + '<button id="start"' + (found ? "" : ' class="alt"')
        + ">Start AI-Paladin</button>"}
  </div>
  <div class="step">
    <h2><span class="n">3</span>Set up Ollama and the models</h2>
    <p class="dim">The router checks this machine, recommends a model for each
    bot, and asks before each download. No sudo.</p>
    <button id="setup" class="${running ? "" : "alt"}">Open setup</button>
  </div>
  <div class="step">
    <h2><span class="n">4</span>Chat, and review edits</h2>
    <p class="dim">Ask from the side bar. A change the on-prem model proposes
    opens as a diff; a file changes only when you press Accept.</p>
    <button id="chat" class="${running ? "" : "alt"}">Open the chat</button>
  </div>
<script>
  const vs = acquireVsCodeApi();
  function on(id, type){
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", function(){ vs.postMessage({type: type}); });
  }
  on("install", "install"); on("start", "start");
  on("setup", "setup"); on("chat", "chat");
</script>
</body>
</html>`;
}

function showWelcome() {
  if (welcome) {
    welcome.webview.html = welcomeHtml(findRouter(), installCommand(), !!online);
  }
}

function openWelcome() {
  if (welcome) return welcome.reveal();
  welcome = vscode.window.createWebviewPanel(
    "aiPaladin.welcome", WELCOME_TAB, vscode.ViewColumn.Active,
    { enableScripts: true });
  welcome.webview.onDidReceiveMessage(function (msg) {
    if (!msg) return;
    if (msg.type === "install") installRouter();
    else if (msg.type === "start") startRouter();
    else if (msg.type === "setup") openSetup();
    else if (msg.type === "chat") focusChat();
  });
  welcome.onDidDispose(function () { welcome = null; });
  showWelcome();
}

function esc(text) {
  return String(text).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
             "'": "&#39;" }[c];
  });
}

// The side bar while the router is not answering. No frame, no network.
function startHtml(found, command) {
  const csp = "default-src 'none'; style-src 'unsafe-inline'; "
    + "script-src 'unsafe-inline'";
  const where = found
    ? '<p class="ok">&#10003; Found: <code>' + esc(found.bin) + "</code></p>"
    : '<p class="dim">Not found on this machine yet. Install runs this in a '
      + "terminal, as you, with no sudo, after you confirm:</p><pre>"
      + esc(command) + "</pre>";
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<style>
  body{margin:0;padding:14px 16px;line-height:1.5;
    background:var(--vscode-sideBar-background);color:var(--vscode-foreground);
    font-family:var(--vscode-font-family);font-size:var(--vscode-font-size)}
  h2{font-size:1.15em;margin:0 0 2px}
  .sub{margin:0 0 8px;color:var(--vscode-textLink-foreground)}
  h3{font-size:1em;margin:0 0 4px}
  .step{border:1px solid var(--vscode-panel-border);border-radius:6px;
    padding:10px 12px;margin:10px 0}
  .n{display:inline-block;min-width:1.5em;font-weight:700}
  .dim{opacity:.8} .ok{color:var(--vscode-testing-iconPassed,#3fb950)}
  p{margin:4px 0}
  pre,code{font-family:var(--vscode-editor-font-family);font-size:.92em}
  pre{white-space:pre-wrap;word-break:break-all;margin:6px 0;padding:6px 8px;
    background:var(--vscode-textCodeBlock-background);border-radius:4px}
  button{font:inherit;padding:4px 12px;border:0;border-radius:3px;cursor:pointer;
    margin-top:6px;background:var(--vscode-button-background);
    color:var(--vscode-button-foreground)}
  button:hover{background:var(--vscode-button-hoverBackground)}
  button.alt{background:var(--vscode-button-secondaryBackground);
    color:var(--vscode-button-secondaryForeground)}
</style>
</head>
<body>
  <h2>${esc(WELCOME_TITLE)}</h2>
  <p class="sub">${esc(WELCOME_SUBTITLE)}</p>
  <p class="dim">The router is not running on this machine. This side bar is
  its window: the router does the work and the enforcing.</p>
  <div class="step">
    <h3><span class="n">1</span>Install the router</h3>
    ${where}
    ${found ? "" : '<button id="install">Install&hellip;</button>'}
  </div>
  <div class="step">
    <h3><span class="n">2</span>Start it</h3>
    <p class="dim">Runs <code>ai-paladin --no-window</code> in a terminal you
    can see. Stop it there with Ctrl+C.</p>
    <button id="start" ${found ? "" : 'class="alt"'}>Start AI-Paladin</button>
  </div>
  <div class="step">
    <h3><span class="n">3</span>Set up Ollama and the models</h3>
    <p class="dim">Opens here by itself once the router is running: it checks
    this machine, recommends a model for each bot, and asks before each
    download. No sudo.</p>
  </div>
  <div class="step">
    <h3><span class="n">4</span>Chat</h3>
    <p class="dim">The chat replaces this page when everything is ready.</p>
  </div>
  <p><button class="alt" id="retry">Check again</button></p>
  <p class="dim">Already running somewhere else on this machine? See the
  <code>aiPaladin.endpoint</code> setting.</p>
<script>
  const vs = acquireVsCodeApi();
  function on(id, type){
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", function(){ vs.postMessage({type: type}); });
  }
  on("install", "install"); on("start", "start"); on("retry", "retry");
</script>
</body>
</html>`;
}

// ---------------------------------------------------------------------------
// Status bar
// ---------------------------------------------------------------------------

function md(lines) {
  const t = new vscode.MarkdownString(lines.join("\n\n"));
  t.isTrusted = false;
  return t;
}

function render(state) {
  if (!statusItem) return;

  if (!state) {
    if (!cfg().get("showWhenOffline")) return statusItem.hide();
    statusItem.text = "$(circle-slash) AI-Paladin";
    statusItem.backgroundColor = undefined;
    statusItem.color = new vscode.ThemeColor("descriptionForeground");
    statusItem.tooltip = md([
      "**AI-Paladin — router not reachable**",
      "No posture is being enforced from this editor's point of view, because"
      + " there is nothing answering at `" + endpoint() + "`.",
      "Start it with `ai-paladin` in a terminal (`ai-paladin setup` first on a"
      + " new machine).",
    ]);
    return statusItem.show();
  }

  const guard = state.guard || {};
  const scope = guard.scope || "loopback only";
  const blocks = Number(guard.blocks || 0);
  const mode = state.mode || "unknown";

  const detail = [];
  detail.push("Scope: `" + scope + "`");
  detail.push(
    guard.verified
      ? "Guard verified by self-test at boot."
      : "**Guard NOT verified: the off-grid and sovereign postures are unavailable.**"
      + " The router refuses to enter a posture it could not prove it enforces."
  );
  if (blocks) {
    detail.push(
      blocks + " outbound attempt" + (blocks === 1 ? "" : "s") + " refused."
    );
  }
  if (state.lock_mode) {
    detail.push("Pinned to `" + state.lock_mode + "` by `defaults.lock_mode`.");
  }
  detail.push(
    "_Covers the router process only — this editor is not inside the guard._"
  );
  const vuln = vulnSummary(vulnState);
  vuln.lines.forEach(function (line) { detail.push(line); });

  // Postures, most restrictive first: off-grid > sovereign > slow > fast >
  // superfast. This extension only shows them; it cannot change one.
  if (state.sealed) {
    statusItem.text = "$(shield) AI-Paladin: OFF-GRID";
    statusItem.backgroundColor = new vscode.ThemeColor(
      "statusBarItem.warningBackground"
    );
    statusItem.color = undefined;
    statusItem.tooltip = md(
      ["**Off-grid, perimeter sealed**, posture `" + mode + "`",
       "Every destination that is not this machine is refused at the socket,"
       + " DNS included. BIG-AI is not declined; it is unreachable."]
        .concat(detail)
    );
  } else if (state.bigai_blocked) {
    statusItem.text = "$(shield) AI-Paladin: SOVEREIGN";
    statusItem.backgroundColor = new vscode.ThemeColor(
      "statusBarItem.warningBackground"
    );
    statusItem.color = undefined;
    statusItem.tooltip = md(
      ["**Sovereign, BIG-AI blocked**, posture `" + mode + "`",
       "BIG-AI is refused. The on-prem model's internet access applies, only"
       + " to the hosts on `internet_access.allow_domains` (none when the list"
       + " is empty)."]
        .concat(detail)
    );
  } else if (guard.verified === false) {
    statusItem.text = "$(warning) AI-Paladin: guard unverified";
    statusItem.backgroundColor = new vscode.ThemeColor(
      "statusBarItem.errorBackground"
    );
    statusItem.color = undefined;
    statusItem.tooltip = md(
      ["**Egress guard failed its self-test**"].concat(detail)
    );
  } else {
    statusItem.text = "$(shield) AI-Paladin: " + mode;
    statusItem.backgroundColor = undefined;
    statusItem.color = undefined;
    statusItem.tooltip = md(
      ["**Posture `" + mode + "`** — egress is available",
       "Protected IP is still pinned on-prem by the rules engine in every"
       + " posture; that invariant does not depend on this one."]
        .concat(detail)
    );
  }
  if (vuln.text) statusItem.text += "  $(bug) " + vuln.text;
  statusItem.show();
}

// ---------------------------------------------------------------------------
// Console panel
// ---------------------------------------------------------------------------

function routerOrigin() {
  try {
    return new URL(endpoint()).origin;
  } catch (err) {
    return endpoint();
  }
}

// `embed`: the side-bar chat. The console is loaded in its compact mode and
// messages are relayed between it and this extension. The relay only passes
// on a message that came from the router's own origin, and only posts to
// that origin.
function consoleHtml(url, embed, page) {
  const at = page === "setup" ? "/setup" : "/";
  const origin = routerOrigin();
  const csp = [
    "default-src 'none'",
    "style-src 'unsafe-inline'",
    "script-src 'unsafe-inline'",
    "frame-src " + origin,
  ].join("; ");

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<style>
  html,body{height:100%;margin:0;padding:0;
    background:var(--vscode-editor-background);
    color:var(--vscode-foreground);
    font-family:var(--vscode-font-family);font-size:var(--vscode-font-size)}
  body{display:flex;flex-direction:column}
  .bar{flex:none;display:flex;align-items:center;gap:10px;
    padding:6px 10px;border-bottom:1px solid var(--vscode-panel-border);
    font-size:12px}
  .bar .u{font-family:var(--vscode-editor-font-family);opacity:.75}
  .bar .sp{margin-left:auto}
  button{font:inherit;padding:3px 10px;border:0;border-radius:3px;cursor:pointer;
    background:var(--vscode-button-background);
    color:var(--vscode-button-foreground)}
  button:hover{background:var(--vscode-button-hoverBackground)}
  iframe{flex:1 1 auto;width:100%;border:0;background:#0b1219}
  .fallback{padding:18px 20px;max-width:60ch;line-height:1.55}
  .fallback code{font-family:var(--vscode-editor-font-family)}
</style>
</head>
<body>
  <div class="bar" ${embed ? 'style="display:none"' : ""}>
    <span class="u">${origin}</span>
    <span class="sp"></span>
    <button id="ext">Open in browser</button>
  </div>
  <iframe id="f" title="AI-Paladin console"></iframe>
  <div class="fallback" id="fb" style="display:none">
    <p><strong>The AI-Paladin console did not load here.</strong></p>
    <p>Either the router is not running, or this editor would not embed a
    local page. Start the router with <code>ai-paladin</code> in a terminal
    (<code>ai-paladin setup</code> first on a new machine), then reload this
    view.</p>
    <p>The router itself is unaffected, and its posture is still shown in the
    status bar. You can also open <code>${url}</code> in a browser.</p>
    <p><button id="ext2">Open in browser</button>
       <button id="retry">Try again</button></p>
  </div>
<script>
  const vs = acquireVsCodeApi();
  const ROUTER = ${JSON.stringify(origin)};
  const EMBED = ${embed ? "true" : "false"};
  const f = document.getElementById("f");
  const src = ${JSON.stringify(url + at)} + (EMBED
    ? "?embed=vscode&parent=" + encodeURIComponent(location.origin) : "");
  function ext(){ vs.postMessage({ type: "openExternal" }); }
  document.getElementById("ext").addEventListener("click", ext);
  document.getElementById("ext2").addEventListener("click", ext);
  document.getElementById("retry").addEventListener("click", load);

  // Relay. Console -> extension: only from the router's origin.
  // Extension -> console: only to the router's origin.
  window.addEventListener("message", function (e) {
    if (e.source === f.contentWindow) {
      if (e.origin === ROUTER && e.data && typeof e.data.type === "string") {
        if (e.data.type === "ready") loaded = true;
        vs.postMessage(e.data);
      }
    } else if (e.origin.indexOf("vscode-webview://") === 0 && f.contentWindow
               && e.data) {
      f.contentWindow.postMessage(e.data, ROUTER);   // from the extension
    }
  });

  // If the frame has not painted shortly after load, surface the escape hatch
  // rather than leaving a blank panel with no explanation.
  var loaded = false;
  f.addEventListener("load", function(){ if (!EMBED) loaded = true; });
  function load(){
    loaded = false;
    f.style.display = ""; document.getElementById("fb").style.display = "none";
    f.src = src;
    setTimeout(function(){
      if (!loaded) {
        f.style.display = "none";
        document.getElementById("fb").style.display = "block";
      }
    }, 5000);
  }
  load();
</script>
</body>
</html>`;
}

// ---------------------------------------------------------------------------
// Workspace and reviewed edits
// ---------------------------------------------------------------------------

function sha256(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function real(p) {
  try {
    return fs.realpathSync(p);
  } catch (err) {
    return path.resolve(p);
  }
}

// The single local folder this window may register and edit, or null.
function workspaceRoot() {
  if (!vscode.workspace.isTrusted) return null;
  const folders = (vscode.workspace.workspaceFolders || []).filter(function (f) {
    return f.uri.scheme === "file";
  });
  return folders.length ? real(folders[0].uri.fsPath) : null;
}

function post(webview, msg) {
  if (webview) webview.postMessage(msg);
}

function sendWorkspace(webview) {
  const root = workspaceRoot();
  if (root) post(webview, { type: "workspace", root: root });
}

// Resolve a proposal's target. Returns { file } or { error }.
function locate(p) {
  const root = workspaceRoot();
  if (!root) {
    return { error: vscode.workspace.isTrusted
      ? "no local folder is open in this window"
      : "this workspace is not trusted" };
  }
  if (typeof p.root !== "string" || real(p.root) !== root) {
    return { error: "the proposal is for a different folder than the one open here" };
  }
  if (typeof p.path !== "string" || !p.path || path.isAbsolute(p.path)) {
    return { error: "the proposal has no usable path" };
  }
  const file = path.resolve(root, p.path);
  const rel = path.relative(root, file);
  if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
    return { error: "the path is outside the open folder" };
  }
  const exists = fs.existsSync(file);
  if (exists) {
    // A symlink must not carry the write somewhere else.
    const realRel = path.relative(root, real(file));
    if (realRel.startsWith("..") || path.isAbsolute(realRel)) {
      return { error: "the path leads outside the open folder" };
    }
    if (p.new_file) return { error: "the file already exists" };
    let bytes;
    try {
      bytes = fs.readFileSync(file);
    } catch (err) {
      return { error: "the file could not be read" };
    }
    if (sha256(bytes) !== p.before_sha256) {
      return { error: "the file has changed since the edit was proposed" };
    }
  } else if (!p.new_file) {
    return { error: "the file no longer exists" };
  }
  return { file: file, rel: rel, exists: exists };
}

function report(webview, id, outcome, detail) {
  proposals.delete(id);
  post(webview, { type: "edit.result", id: id, outcome: outcome,
                  detail: detail || "" });
}

async function reviewEdit(webview, p) {
  if (!p || typeof p.id !== "string" || typeof p.after !== "string") return;
  if (proposals.has(p.id)) return;            // already on screen
  const at = locate(p);
  if (at.error) {
    report(webview, p.id, "failed", at.error);
    vscode.window.showWarningMessage(
      "AI-Paladin: a proposed edit was not shown — " + at.error + ".");
    return;
  }
  proposals.set(p.id, p);

  const right = vscode.Uri.from({ scheme: PROPOSED_SCHEME,
                                  path: "/" + p.id + "/" + at.rel });
  const left = at.exists
    ? vscode.Uri.file(at.file)
    : vscode.Uri.from({ scheme: PROPOSED_SCHEME, path: "/empty/" + at.rel });
  await vscode.commands.executeCommand(
    "vscode.diff", left, right,
    "AI-Paladin proposes: " + at.rel + (at.exists ? "" : " (new file)"),
    { preview: true });

  const choice = await vscode.window.showInformationMessage(
    "AI-Paladin proposes a change to " + at.rel + " (+" + (p.added || 0)
      + " −" + (p.removed || 0) + "). Nothing is written unless you accept.",
    "Accept", "Reject");

  if (choice !== "Accept") {
    return report(webview, p.id, "rejected",
                  choice === "Reject" ? "" : "dismissed");
  }

  // Everything is checked again: time has passed since the diff opened.
  const now = locate(p);
  if (now.error) {
    report(webview, p.id, "failed", now.error);
    vscode.window.showWarningMessage(
      "AI-Paladin: the edit was not applied — " + now.error + ".");
    return;
  }
  const uri = vscode.Uri.file(now.file);
  const edit = new vscode.WorkspaceEdit();
  try {
    if (now.exists) {
      const doc = await vscode.workspace.openTextDocument(uri);
      if (doc.isDirty) {
        report(webview, p.id, "failed", "the file has unsaved changes");
        vscode.window.showWarningMessage(
          "AI-Paladin: " + now.rel + " has unsaved changes, so the edit was "
          + "not applied. Save or revert it and ask again.");
        return;
      }
      const end = doc.lineAt(doc.lineCount - 1).range.end;
      edit.replace(uri, new vscode.Range(new vscode.Position(0, 0), end), p.after);
    } else {
      edit.createFile(uri, { overwrite: false, ignoreIfExists: false });
      edit.insert(uri, new vscode.Position(0, 0), p.after);
    }
    const ok = await vscode.workspace.applyEdit(edit);
    if (!ok) throw new Error("the editor refused the edit");
    const doc = await vscode.workspace.openTextDocument(uri);
    await doc.save();
  } catch (err) {
    report(webview, p.id, "failed", String(err && err.message || err));
    vscode.window.showWarningMessage(
      "AI-Paladin: the edit to " + now.rel + " could not be applied.");
    return;
  }
  report(webview, p.id, "accepted", "");
}

function onMessage(webview, msg) {
  if (!msg || typeof msg.type !== "string") return;
  if (msg.type === "openExternal") openInBrowser();
  else if (msg.type === "ready") {
    if (msg.page !== "setup") { setupPassed = true; sendWorkspace(webview); }
  }
  else if (msg.type === "install") installRouter();
  else if (msg.type === "start") startRouter();
  else if (msg.type === "retry") { online = null; schedule(0); }
  else if (msg.type === "edit.proposed") reviewEdit(webview, msg);
}

// The proposed side of a diff: read-only, served from memory.
const proposedProvider = {
  provideTextDocumentContent: function (uri) {
    const parts = uri.path.split("/");       // "", id, ...rel
    const p = proposals.get(parts[1]);
    return p ? p.after : "";
  },
};

// The side-bar chat.
const chatProvider = {
  resolveWebviewView: function (view) {
    sideView = view;
    view.webview.options = { enableScripts: true };
    if (online === null) view.webview.html = consoleHtml(endpoint(), true);
    else showSide();
    view.webview.onDidReceiveMessage(function (msg) {
      onMessage(view.webview, msg);
    });
    view.onDidDispose(function () {
      if (sideView === view) sideView = null;
    });
  },
};

function openConsole() {
  const url = endpoint();
  if (panel) {
    panel.reveal(vscode.ViewColumn.Beside);
    return;
  }
  panel = vscode.window.createWebviewPanel(
    "aiPaladin.console",
    "AI-Paladin",
    vscode.ViewColumn.Beside,
    { enableScripts: true, retainContextWhenHidden: true }
  );
  panel.webview.html = consoleHtml(url, false);
  panel.webview.onDidReceiveMessage(function (msg) {
    if (msg && msg.type === "openExternal") openInBrowser();
  });
  panel.onDidDispose(function () {
    panel = null;
  });
}

function openInBrowser() {
  vscode.env.openExternal(vscode.Uri.parse(endpoint()));
}

function focusChat() {
  vscode.commands.executeCommand("aiPaladin.chat.focus");
}

function reloadChat() {
  online = null;       // decide again what the side bar shows
  schedule(0);
}

function openSetup() {
  wantSetup = true;
  focusChat();
  online = null;
  schedule(0);
}

// VS Code's own walkthrough page (its tab is always named "Welcome").
function openWalkthrough() {
  vscode.commands.executeCommand("workbench.action.openWalkthrough",
                                 WALKTHROUGH, false);
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------

function activate(context) {
  disposed = false;

  statusItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Left,
    100
  );
  statusItem.command = "aiPaladin.focusChat";
  statusItem.name = "AI-Paladin";
  context.subscriptions.push(statusItem);

  context.subscriptions.push(
    vscode.commands.registerCommand("aiPaladin.openConsole", openConsole),
    vscode.commands.registerCommand("aiPaladin.openInBrowser", openInBrowser),
    vscode.commands.registerCommand("aiPaladin.focusChat", focusChat),
    vscode.commands.registerCommand("aiPaladin.reloadChat", reloadChat),
    vscode.commands.registerCommand("aiPaladin.installRouter", installRouter),
    vscode.commands.registerCommand("aiPaladin.startRouter", startRouter),
    vscode.commands.registerCommand("aiPaladin.openSetup", openSetup),
    vscode.commands.registerCommand("aiPaladin.getStarted", openWelcome),
    vscode.commands.registerCommand("aiPaladin.openWalkthrough", openWalkthrough),
    vscode.window.registerWebviewViewProvider("aiPaladin.chat", chatProvider, {
      webviewOptions: { retainContextWhenHidden: true },
    }),
    vscode.workspace.registerTextDocumentContentProvider(
      PROPOSED_SCHEME, proposedProvider),
    // A folder that becomes trusted, or changes, is (re)registered.
    vscode.workspace.onDidGrantWorkspaceTrust(function () {
      if (sideView) sendWorkspace(sideView.webview);
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(function () {
      if (sideView) sendWorkspace(sideView.webview);
    }),
    vscode.workspace.onDidChangeConfiguration(function (e) {
      if (e.affectsConfiguration("aiPaladin")) { schedule(0); reloadChat(); }
    }),
    { dispose: function () {
        disposed = true;
        if (timer) clearTimeout(timer);
        timer = null;
      } }
  );

  // The first time the extension runs and no router answers, open the
  // "AI-Paladin Welcome" tab once. Never again after that; the command stays available.
  tick().then(function () {
    if (!online && !context.globalState.get("aiPaladin.welcomed")) {
      context.globalState.update("aiPaladin.welcomed", true);
      openWelcome();
    }
  });
}

function deactivate() {
  disposed = true;
  if (timer) clearTimeout(timer);
  timer = null;
}

module.exports = {
  activate, deactivate,
  // for test/extension.test.js only
  _test: { locate, reviewEdit, sha256, consoleHtml, proposals, installRouter,
           startRouter, installCommand, startCommand, findRouter, startHtml,
           welcomeHtml, managedVenv, q, WELCOME_TAB, WELCOME_SUBTITLE,
           vulnSummary, alertFor },
};
