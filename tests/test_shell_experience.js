"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const shell = vm.createContext({});
const app = fs.readFileSync(path.join(__dirname, '..', "web/app.js"), "utf8");
vm.runInContext(app.slice(app.indexOf("function workspaceCategory("), app.indexOf("let workspaceFilter")), shell);

assert.equal(shell.workspaceCategory("portrait.PNG"), "media");
assert.equal(shell.workspaceCategory("print.3mf"), "cad");
assert.equal(shell.workspaceCategory("print-log.csv"), "docs");
assert.equal(shell.shellPrimaryView("library"), "files");
assert.equal(shell.shellPrimaryView("chat"), "chat");
const steps = shell.shellTimeline(["Queued", "Step 1 of 2 · Read file", "Step 2 of 2 · Save a copy"]);
assert.equal(JSON.stringify(steps), JSON.stringify([
  {index: 1, total: 2, label: "Read file"},
  {index: 2, total: 2, label: "Save a copy"},
]));
