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
                diffs: 0, warnings: [], applied: 0 };

const vscode = {
  workspace: {
    get isTrusted() { return state.trusted; },
    get workspaceFolders() { return state.folders; },
    getConfiguration: () => ({ get: () => undefined }),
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
    showInformationMessage: async () => state.choice,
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
    vscode.window.showInformationMessage = async () => state.choice;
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
};

(async () => {
  let failed = 0;
  for (const [name, fn] of Object.entries(tests)) {
    try { await fn(); console.log("ok   " + name); }
    catch (err) { failed++; console.log("FAIL " + name + "\n     " + (err && err.stack || err)); }
  }
  console.log(failed ? failed + " failed" : Object.keys(tests).length + " passed");
  process.exit(failed ? 1 : 0);
})();
