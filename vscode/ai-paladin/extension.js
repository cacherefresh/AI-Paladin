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
 * Honest scope: the webview is a renderer inside VS Code's process tree. It
 * speaks only to loopback, but the router's guard has no visibility into
 * it, and VS Code itself is not inside the perimeter. The router and VS
 * Code must run on the same machine (not Remote-SSH, WSL or a browser
 * editor). See docs/ROADMAP.md section 5.
 */

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const vscode = require("vscode");

const OFFLINE_POLL_MS = 10000;   // back off when the router is down
const REQUEST_TIMEOUT_MS = 1500; // loopback; if it is slow, it is wedged

const PROPOSED_SCHEME = "ai-paladin-proposed";

let statusItem = null;
let panel = null;
let sideView = null;
const proposals = new Map();   // id -> proposal from the router
let timer = null;
let disposed = false;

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
  render(state);
  schedule(state ? onlinePollMs() : OFFLINE_POLL_MS);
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
      : "**Guard NOT verified — the sovereign posture is unavailable.**"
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

  if (state.sealed) {
    statusItem.text = "$(shield) AI-Paladin: SEALED";
    statusItem.backgroundColor = new vscode.ThemeColor(
      "statusBarItem.warningBackground"
    );
    statusItem.color = undefined;
    statusItem.tooltip = md(
      ["**Perimeter sealed** — posture `" + mode + "`",
       "Every destination that is not this machine is refused at the socket,"
       + " DNS included. BIG-AI is not declined; it is unreachable."]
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
function consoleHtml(url, embed) {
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
  const src = ${JSON.stringify(url)} + (EMBED
    ? "/?embed=vscode&parent=" + encodeURIComponent(location.origin) : "/");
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
  else if (msg.type === "ready") sendWorkspace(webview);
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
    view.webview.html = consoleHtml(endpoint(), true);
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
  if (sideView) sideView.webview.html = consoleHtml(endpoint(), true);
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

  tick();
}

function deactivate() {
  disposed = true;
  if (timer) clearTimeout(timer);
  timer = null;
}

module.exports = {
  activate, deactivate,
  // for test/extension.test.js only
  _test: { locate, reviewEdit, sha256, consoleHtml, proposals },
};
