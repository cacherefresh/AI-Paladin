/*
 * The extension's edit handling, run against a stand-in for the `vscode`
 * module. No editor is needed:   node test/extension.test.js
 *
 * What is checked: a file is written only after Accept, and never when the
 * path is outside the open folder, the file changed since the proposal, the
 * workspace is untrusted, or the person rejected or dismissed the prompt.
 */
"use strict";
const assert = require("assert");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");
const Module = require("module");

const state = { trusted: true, folders: [], choice: "Accept", dirty: false,
                diffs: 0, warnings: [], applied: 0, cfg: {}, sent: [],
                asked: [] };

const vscode = {
  workspace: {
    get isTrusted() { return state.trusted; },
    get workspaceFolders() { return state.folders; },
    getConfiguration: () => ({ get: (k) => state.cfg[k] }),
    openTextDocument: async (uri) => {
      const text = fs.existsSync(uri.fsPath) ? fs.readFileSync(uri.fsPath, "utf8") : "";
      const lines = text.split("\n");
      return { isDirty: state.dirty, lineCount: lines.length,
               lineAt: (i) => ({ range: { end: { line: i, character: lines[i].length } } }),
               save: async () => true };
    },
    applyEdit: async (edit) => {
      state.applied++;
      for (const op of edit.ops) {
        if (op.kind === "create") {
          if (fs.existsSync(op.uri.fsPath)) return false;
          fs.mkdirSync(path.dirname(op.uri.fsPath), { recursive: true });
          fs.writeFileSync(op.uri.fsPath, "");
        } else fs.writeFileSync(op.uri.fsPath, op.text);
      }
      return true;
    },
  },
  window: {
    terminals: [],
    createTerminal: (o) => ({ name: o.name, cwd: o.cwd, show() {},
      sendText(text) { state.sent.push({ text, cwd: o.cwd }); } }),
    showInformationMessage: async (...a) => { state.asked.push(a); return state.choice; },
    showWarningMessage: async (m) => { state.warnings.push(m); },
  },
  commands: { executeCommand: async (c) => { if (c === "vscode.diff") state.diffs++; } },
  Uri: { file: (p) => ({ scheme: "file", fsPath: p, path: p }),
         from: (o) => o, parse: (s) => ({ toString: () => s }) },
  Range: function (a, b) { this.start = a; this.end = b; },
  Position: function (l, c) { this.line = l; this.character = c; },
  WorkspaceEdit: function () {
    this.ops = [];
    this.replace = (uri, range, text) => this.ops.push({ kind: "replace", uri, text });
    this.insert = (uri, pos, text) => this.ops.push({ kind: "replace", uri, text });
    this.createFile = (uri) => this.ops.push({ kind: "create", uri });
  },
  MarkdownString: function () {},
  ThemeColor: function () {},
};

const load = Module._load;
Module._load = function (request) {
  return request === "vscode" ? vscode : load.apply(this, arguments);
};
const ext = require("../extension.js")._test;

const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const SRC = "def add(a, b):\n    return a - b\n";
const NEW = "def add(a, b):\n    return a + b\n";

function project() {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "aip-ext-")));
  fs.mkdirSync(path.join(root, "pkg"));
  fs.writeFileSync(path.join(root, "pkg", "calc.py"), SRC);
  state.folders = [{ uri: { scheme: "file", fsPath: root } }];
  Object.assign(state, { trusted: true, choice: "Accept", dirty: false,
                         diffs: 0, warnings: [], applied: 0 });
  ext.proposals.clear();
  return root;
}

let n = 0;
function proposal(root, over) {
  return Object.assign({ id: "t-e" + (++n), root, path: "pkg/calc.py",
    new_file: false, before_sha256: sha(SRC), after: NEW, added: 1, removed: 1 }, over);
}

async function run(p) {
  const sent = [];
  await ext.reviewEdit({ postMessage: (m) => sent.push(m) }, p);
  return sent[0];
}

const read = (root) => fs.readFileSync(path.join(root, "pkg", "calc.py"), "utf8");

const tests = {
  async "accept applies the proposal and reports it"() {
    const root = project();
    const out = await run(proposal(root));
    assert.strictEqual(out.outcome, "accepted");
    assert.strictEqual(read(root), NEW);
    assert.strictEqual(state.diffs, 1);
  },
  async "reject and dismiss change nothing"() {
    for (const choice of ["Reject", undefined]) {
      const root = project();
      state.choice = choice;
      const out = await run(proposal(root));
      assert.strictEqual(out.outcome, "rejected");
      assert.strictEqual(read(root), SRC);
      assert.strictEqual(state.applied, 0);
    }
  },
  async "a file changed since the proposal is not touched"() {
    const root = project();
    fs.writeFileSync(path.join(root, "pkg", "calc.py"), SRC + "# edited\n");
    const out = await run(proposal(root));
    assert.strictEqual(out.outcome, "failed");
    assert.ok(/changed/.test(out.detail));
    assert.strictEqual(state.diffs, 0);
    assert.strictEqual(state.applied, 0);
  },
  async "a file changed while the diff was open is not touched"() {
    const root = project();
    vscode.window.showInformationMessage = async () => {
      fs.writeFileSync(path.join(root, "pkg", "calc.py"), SRC + "# raced\n");
      return "Accept";
    };
    const out = await run(proposal(root));
    vscode.window.showInformationMessage = async (...a) => { state.asked.push(a); return state.choice; };
    assert.strictEqual(out.outcome, "failed");
    assert.strictEqual(read(root), SRC + "# raced\n");
    assert.strictEqual(state.applied, 0);
  },
  async "unsaved changes block the edit"() {
    const root = project();
    state.dirty = true;
    const out = await run(proposal(root));
    assert.strictEqual(out.outcome, "failed");
    assert.strictEqual(read(root), SRC);
  },
  async "paths outside the open folder are refused"() {
    const root = project();
    const outside = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "aip-out-")));
    fs.writeFileSync(path.join(outside, "x.py"), SRC);
    fs.symlinkSync(outside, path.join(root, "link"));
    for (const p of ["../x.py", path.join(outside, "x.py"), "link/x.py", "", "pkg/../.."]) {
      const out = await run(proposal(root, { path: p }));
      assert.strictEqual(out.outcome, "failed", p);
    }
    assert.strictEqual(fs.readFileSync(path.join(outside, "x.py"), "utf8"), SRC);
    assert.strictEqual(state.applied, 0);
  },
  async "a proposal for another folder is refused"() {
    const root = project();
    const other = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "aip-other-")));
    const out = await run(proposal(root, { root: other }));
    assert.strictEqual(out.outcome, "failed");
    assert.strictEqual(read(root), SRC);
  },
  async "an untrusted workspace applies nothing"() {
    const root = project();
    state.trusted = false;
    const out = await run(proposal(root));
    assert.strictEqual(out.outcome, "failed");
    assert.ok(/trusted/.test(out.detail));
    assert.strictEqual(read(root), SRC);
  },
  async "a new file is created only on accept, never over an existing one"() {
    let root = project();
    let out = await run(proposal(root, { path: "pkg/new.py", new_file: true,
                                         before_sha256: "", after: "X = 1\n" }));
    assert.strictEqual(out.outcome, "accepted");
    assert.strictEqual(fs.readFileSync(path.join(root, "pkg", "new.py"), "utf8"), "X = 1\n");
    root = project();
    out = await run(proposal(root, { new_file: true, before_sha256: "" }));
    assert.strictEqual(out.outcome, "failed");
    assert.strictEqual(read(root), SRC);
  },
  async "the chat relays only to and from the router's origin"() {
    const html = ext.consoleHtml("http://127.0.0.1:8722", true);
    assert.ok(html.includes("frame-src http://127.0.0.1:8722"));
    assert.ok(html.includes('e.origin === ROUTER'));
    assert.ok(html.includes("embed=vscode&parent="));
    assert.ok(!/https?:\/\/(?!127\.0\.0\.1)/.test(html), "no other host in the page");
  },
  async "install runs nothing until the person confirms the exact command"() {
    fresh();
    const cmd = ext.installCommand();
    assert.ok(cmd.includes("python3 -m venv"));
    assert.ok(cmd.includes(path.join("ai-paladin", "venv")));
    assert.ok(cmd.endsWith("install ai-paladin"));
    assert.ok(!/sudo/.test(cmd));
    for (const choice of [undefined, "Cancel"]) {
      state.choice = choice;
      assert.strictEqual(await ext.installRouter(), false);
    }
    assert.strictEqual(state.sent.length, 0);
    const shown = state.asked[0];
    assert.strictEqual(shown[1].modal, true);
    assert.ok(shown[1].detail.includes(cmd), "the modal shows the command");
    state.choice = "Run in terminal";
    assert.strictEqual(await ext.installRouter(), true);
    assert.deepStrictEqual(state.sent, [{ text: cmd, cwd: os.homedir() }]);
  },
  async "install and start use machine settings when given"() {
    fresh();
    state.cfg = { installCommand: "pipx install ai-paladin",
                  command: "/opt/venv/bin/ai-paladin" };
    assert.strictEqual(ext.installCommand(), "pipx install ai-paladin");
    assert.deepStrictEqual(ext.findRouter(),
                           { bin: "/opt/venv/bin/ai-paladin", how: "setting" });
    assert.strictEqual(await ext.startRouter(), true);
    assert.strictEqual(state.sent[0].text, "/opt/venv/bin/ai-paladin --no-window");
    assert.strictEqual(state.sent[0].cwd, os.homedir(), "not the workspace folder");
  },
  async "start finds the router Install put in place, and quotes its path"() {
    fresh();
    const data = fs.mkdtempSync(path.join(os.tmpdir(), "aip d'ata-"));
    process.env.XDG_DATA_HOME = data;
    process.env.PATH = "";
    assert.strictEqual(ext.findRouter(), null);
    state.choice = undefined;
    assert.strictEqual(await ext.startRouter(), false, "nothing to start");
    assert.strictEqual(state.sent.length, 0);
    const bin = path.join(data, "ai-paladin", "venv", "bin");
    fs.mkdirSync(bin, { recursive: true });
    fs.writeFileSync(path.join(bin, "ai-paladin"), "#!/bin/sh\n", { mode: 0o755 });
    assert.strictEqual(ext.findRouter().how, "managed");
    assert.strictEqual(await ext.startRouter(), true);
    assert.strictEqual(state.sent[0].text,
                       ext.q(path.join(bin, "ai-paladin")) + " --no-window");
    assert.ok(state.sent[0].text.includes("'\\''"), "the quote in the path is escaped");
  },
  async "the getting-started page loads nothing and escapes what it shows"() {
    const html = ext.startHtml(null, "echo <b>&\"x\"");
    assert.ok(html.includes("default-src 'none'"));
    assert.ok(!/<iframe|https?:\/\//.test(html), "no frame and no address");
    assert.ok(html.includes("echo &lt;b&gt;&amp;&quot;x&quot;"));
    assert.ok(html.includes('id="install"'));
    const t = html.indexOf("Get Started with AI-Paladin");
    const sub = html.indexOf(ext.WELCOME_SUBTITLE);
    assert.ok(t > 0 && sub > t && sub < html.indexOf("The router is not running"),
              "the subtitle sits just under the heading");
    const found = ext.startHtml({ bin: "/x/ai-paladin", how: "path" }, "c");
    assert.ok(!found.includes('id="install"'));
    assert.ok(found.includes("/x/ai-paladin"));
  },
  async "the welcome tab has its name, the subtitle before the lead, and loads nothing"() {
    assert.strictEqual(ext.WELCOME_TAB, "AI-Paladin Welcome");
    assert.strictEqual(ext.WELCOME_SUBTITLE,
      "(A product of ℂache ℝefresh - 🕊PeaceOnEarth(POE)🐦‍⬛)");
    const html = ext.welcomeHtml(null, "the <command>", false);
    const title = html.indexOf("Get Started with AI-Paladin");
    const sub = html.indexOf(ext.WELCOME_SUBTITLE);
    const lead = html.indexOf("From a fresh install");
    assert.ok(title > 0 && title < sub && sub < lead);
    assert.ok(html.includes("the &lt;command&gt;"));
    assert.ok(html.includes("default-src 'none'"));
    assert.ok(!/<iframe|https?:\/\//.test(html));
    const up = ext.welcomeHtml({ bin: "/x/ai-paladin", how: "path" }, "c", true);
    assert.ok(!up.includes('id="install"') && !up.includes('id="start"'));
    assert.ok(up.includes("The router is running."));
  },
  async "the status bar names both scores, in words, and says what the scan does not do"() {
    const v = { chip: { label: "CVE 9.8 critical", band: "critical" },
                chip_label: "CVE 9.8 critical \u00b7 system 7.5 high",
                settings: { enabled: true }, query_allowed: true };
    const s = ext.vulnSummary(v);
    assert.strictEqual(s.text, "CVE 9.8 critical");        // project only
    assert.ok(/critical/.test(s.lines[0]) && /system 7\.5 high/.test(s.lines[0]));
    assert.ok(s.lines.some((l) => /does not block an install/.test(l)));
    const sealed = ext.vulnSummary(Object.assign({}, v, {
      query_allowed: false, query_why: "off-grid: not refreshed" }));
    assert.ok(sealed.lines.some((l) => /Nothing is sent/.test(l) && /off-grid/.test(l)));
    const off = ext.vulnSummary(Object.assign({}, v, { settings: { enabled: false } }));
    assert.ok(off.lines.some((l) => /switched off/.test(l)));
    // an older router, or no answer: nothing is added, and nothing is invented
    assert.deepStrictEqual(ext.vulnSummary(null), { text: "", lines: [] });
    assert.deepStrictEqual(ext.vulnSummary({}), { text: "", lines: [] });
  },
  async "a new 'just got worse' alert pops up once, and old news does not"() {
    state.warnings = [];
    const a1 = { id: "k1@t1", title: "Vulnerabilities just got worse: 9.8 critical, was 6.1 medium",
                 body: "lodash 4.17.20 just arrived." };
    // the alert already there when the extension first looks is not shown
    assert.strictEqual(ext.alertFor({ last_alert: a1 }), "");
    assert.strictEqual(ext.alertFor({ last_alert: a1 }), "");
    const a2 = { id: "k2@t2", title: "Vulnerabilities just got worse: 10.0 critical, was 9.8 critical",
                 body: "left-pad 1.0.0 just arrived." };
    const shown = ext.alertFor({ last_alert: a2 });
    assert.ok(/just got worse: 10\.0 critical/.test(shown) && /left-pad/.test(shown));
    assert.strictEqual(ext.alertFor({ last_alert: a2 }), "");   // once
    assert.strictEqual(ext.alertFor({ last_alert: null }), ""); // nothing to say
    assert.strictEqual(state.warnings.length, 1);
  },
  async "the side bar can frame the setup page from the router only"() {
    const html = ext.consoleHtml("http://127.0.0.1:8722", true, "setup");
    assert.ok(html.includes('"http://127.0.0.1:8722/setup"'));
    assert.ok(html.includes("frame-src http://127.0.0.1:8722"));
    assert.ok(!/https?:\/\/(?!127\.0\.0\.1)/.test(html));
  },
};

const ENV = { PATH: process.env.PATH, XDG: process.env.XDG_DATA_HOME };
function fresh() {
  Object.assign(state, { cfg: {}, sent: [], asked: [], choice: undefined });
  process.env.PATH = "";
  process.env.XDG_DATA_HOME = fs.mkdtempSync(path.join(os.tmpdir(), "aip-data-"));
}

(async () => {
  let failed = 0;
  for (const [name, fn] of Object.entries(tests)) {
    try { await fn(); console.log("ok   " + name); }
    catch (err) { failed++; console.log("FAIL " + name + "\n     " + (err && err.stack || err)); }
  }
  console.log(failed ? failed + " failed" : Object.keys(tests).length + " passed");
  process.exit(failed ? 1 : 0);
})();
