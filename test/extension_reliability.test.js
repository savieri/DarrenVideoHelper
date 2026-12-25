const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

function event() {
  return {
    listener: null,
    addListener(listener) {
      this.listener = listener;
    }
  };
}

function loadBackground(options = {}) {
  const storage = { downloadHistory: [] };
  const sessionStorage = options.sessionStorage || {};
  const tabs = options.tabs || [{ id: 1, url: "https://site.test/a", title: "A" }];
  const chrome = {
    alarms: { onAlarm: event(), entries: new Map(),
      async create(name, value) { this.entries.set(name, value); },
      async clear(name) { this.entries.delete(name); }
    },
    commands: { onCommand: event() },
    runtime: {
      getManifest: () => ({ version_name: "1.2.4" }),
      lastError: null,
      onInstalled: event(),
      onMessage: event(),
      reload() {},
      sendMessage() {},
      connectNative() {
        throw new Error("not used in unit tests");
      }
    },
    scripting: { executeScript: async () => [] },
    storage: {
      session: {
        async get() { await options.sessionGet?.(); return structuredClone(sessionStorage); },
        async set(values) { Object.assign(sessionStorage, structuredClone(values)); },
        async remove(keys) { for (const key of [keys].flat()) delete sessionStorage[key]; }
      },
      local: {
        async get(defaults) { return { ...defaults, ...storage }; },
        async set(values) { Object.assign(storage, values); }
      },
      sync: {
        async get(defaults) { return { ...defaults }; },
        async set() {}
      }
    },
    tabs: {
      onRemoved: event(),
      onUpdated: event(),
      async get(tabId) { return tabs.find((tab) => tab.id === tabId) || { id: tabId, url: "https://site.test/a", title: "A" }; },
      async query() { return tabs; }
    },
    webNavigation: {
      onBeforeNavigate: event(),
      onErrorOccurred: event(),
      async getFrame({ tabId }) { return { documentId: tabs.find((tab) => tab.id === tabId)?.documentId || "" }; },
      onCommitted: event(),
      onHistoryStateUpdated: event(),
      onReferenceFragmentUpdated: event()
    },
    webRequest: {
      onBeforeRequest: event(),
      onBeforeSendHeaders: event(),
      onHeadersReceived: event()
    }
  };
  const context = vm.createContext({
    AbortController,
    TextEncoder,
    TextDecoder,
    URL,
    chrome,
    console: { info() {}, error() {}, log() {} },
    crypto: webcrypto,
    fetch: async () => ({
      ok: false,
      headers: { get: () => null },
      text: async () => ""
    }),
    setTimeout,
    clearTimeout
  });
  const source = fs.readFileSync(path.join(__dirname, "../extension/background.js"), "utf8");
  vm.runInContext(source, context, { filename: "background.js" });
  return { context, storage, sessionStorage, chrome, tabs };
}

function evaluate(context, expression) {
  return vm.runInContext(expression, context);
}


function nativePort() {
  return { sent: [], onMessage: event(), onDisconnect: event(),
    postMessage(value) { this.sent.push(value); },
    disconnect() { this.disconnected = true; this.onDisconnect.listener?.(); } };
}
async function nativeHarness() {
  const h = loadBackground();
  await evaluate(h.context, "jobsReady");
  evaluate(h.context, 'queuePaused = true; jobs.set("job-test", { id: "job-test", status: "queued", payload: { action: "download", url: "https://media.test/input.mp4" }, logs: [] })');
  const port = nativePort();
  h.chrome.runtime.connectNative = () => port;
  await evaluate(h.context, 'startNativeJob(jobs.get("job-test"), { maxConcurrent: 2 })');
  return { ...h, port };
}
const build = "darren-v1.2.4-cache.1";

test("download waits for a matching build handshake on the same native port", async () => {
  const h = await nativeHarness();
  assert.deepEqual(h.port.sent.map(x => x.action), ["ping"]);
  assert.equal(evaluate(h.context, 'jobs.get("job-test").nativeDispatched'), false);
  await h.port.onMessage.listener({ type: "pong", jobId: "job-test", buildId: build, ok: true,
    version: "1.2.4", sourceHash: "abc", toolVersions: { ffmpeg: "fixture" } });
  assert.deepEqual(h.port.sent.map(x => x.action), ["ping", "download"]);
  assert.equal(h.port.sent[1].extensionBuildId, build);
  assert.equal(evaluate(h.context, 'jobs.get("job-test").nativeBuild.sourceHash'), "abc");
  await h.port.onMessage.listener({ type: "complete", jobId: "job-test" });
});

test("old and mismatched hosts fail before any media request is dispatched", async () => {
  for (const pong of [{ version: "1.2.1-beta.18" }, { buildId: "other-build" }]) {
    const h = await nativeHarness();
    await h.port.onMessage.listener({ type: "pong", jobId: "job-test", ...pong });
    assert.deepEqual(h.port.sent.map(x => x.action), ["ping"]);
    assert.equal(evaluate(h.context, 'jobs.get("job-test").errorCode'), "BUILD_MISMATCH");
    assert.match(evaluate(h.context, 'jobs.get("job-test").error'), /v1\.2\.4.*缓存会保留/);
    assert.equal(h.port.disconnected, true);
  }
});

test("stages remain distinct and failures retain real exit and redacted tool evidence", async () => {
  const h = await nativeHarness();
  await h.port.onMessage.listener({ type: "pong", jobId: "job-test", buildId: build });
  for (const stage of ["preflight", "downloading", "merging", "validating", "publishing"]) {
    await h.port.onMessage.listener({ type: "progress", jobId: "job-test", stage });
    assert.equal(evaluate(h.context, 'jobs.get("job-test").status'), stage);
    assert.equal(evaluate(h.context, 'jobs.get("job-test").stage'), stage);
  }
  await h.port.onMessage.listener({ type: "failed", jobId: "job-test", stage: "validating", exitCode: 7,
    command: ["ffprobe", "https://media.test/input.mp4?token=private"], stderr: "corrupt packet", exceptionStack: "fixture stack" });
  assert.equal(evaluate(h.context, 'jobs.get("job-test").status'), "failed");
  assert.equal(evaluate(h.context, 'jobs.get("job-test").stageExitCodes.validating'), 7);
  assert.equal(evaluate(h.context, 'jobs.get("job-test").toolDiagnostics.at(-1).stderr'), "corrupt packet");
  assert.doesNotMatch(evaluate(h.context, 'JSON.stringify(jobs.get("job-test").toolDiagnostics)'), /private/);
});

test("validating and publishing jobs consume queue slots", async () => {
  const h = loadBackground(); await evaluate(h.context, "jobsReady");
  evaluate(h.context, `queuePaused = false; jobs.set("a", {id:"a",status:"validating"});
    jobs.set("b", {id:"b",status:"publishing"});
    jobs.set("queued", {id:"queued",status:"queued",payload:{action:"download"}});`);
  let launches = 0; h.chrome.runtime.connectNative = () => { launches++; return nativePort(); };
  await evaluate(h.context, "processQueue()");
  assert.equal(launches, 0);
  assert.equal(evaluate(h.context, 'jobs.get("queued").status'), "queued");
});

test("cancelling during handshake never dispatches a later pong", async () => {
  const h = await nativeHarness();
  evaluate(h.context, 'cancelJob("job-test")');
  await h.port.onMessage.listener({ type: "pong", jobId: "job-test", buildId: build });
  assert.deepEqual(h.port.sent.map(x => x.action), ["ping"]);
  assert.equal(evaluate(h.context, 'jobs.get("job-test").status'), "cancelled");
});


test("late errors and progress from an older native attempt cannot alter a completed retry", async () => {
  const h = await nativeHarness();
  const old = h.port;
  evaluate(h.context, 'runningPorts.delete("job-test"); jobs.get("job-test").status = "queued"');
  const next = nativePort(); h.chrome.runtime.connectNative = () => next;
  await evaluate(h.context, 'startNativeJob(jobs.get("job-test"), {})');
  await next.onMessage.listener({ type: "pong", jobId: "job-test", buildId: build });
  await next.onMessage.listener({ type: "completed", jobId: "job-test", outputPath: "/fixture/output.mp4" });
  await old.onMessage.listener({ type: "pong", jobId: "job-test", buildId: build });
  await old.onMessage.listener({ type: "failed", jobId: "job-test", error: "stale failure" });
  await next.onMessage.listener({ type: "progress", jobId: "job-test", stage: "merging" });
  assert.equal(evaluate(h.context, 'jobs.get("job-test").status'), "completed");
  old.disconnect();
});

test("export includes per-stage native evidence and redacts credentials", async () => {
  const h = loadBackground(); await evaluate(h.context, "jobsReady");
  evaluate(h.context, `queuePaused=true; jobs.set("diag", {id:"diag",status:"failed",payload:{url:"https://media.test/a?token=hidden"},
    nativeBuild:{buildId:"${build}",sourceHash:"source"},stage:"validating",stageExitCodes:{merging:0}})`);
  const port = nativePort(); h.chrome.runtime.connectNative = () => port;
  port.postMessage = () => queueMicrotask(() => port.onMessage.listener({ type:"job_diagnostics",jobId:"diag",done:true,
    data:JSON.stringify({event:"tool_exit",stage:"validating",exitCode:9,command:["ffprobe","https://media.test/a?token=hidden"],stderr:"truncated",authorization:"Bearer private"})+"\n" }));
  const data = await evaluate(h.context, 'exportJobDiagnostics("diag")');
  assert.equal(data.extensionBuild, build);
  assert.equal(data.nativeBuild.sourceHash, "source");
  assert.equal(data.stageExitCodes.merging, 0);
  assert.equal(data.stageExitCodes.validating, 9);
  assert.equal(data.nativeLog[0].stderr, "truncated");
  assert.doesNotMatch(JSON.stringify(data), /hidden|Bearer private/);
});

test("popup names each post-download stage independently", () => {
  const source = fs.readFileSync(path.join(__dirname, "../extension/popup.js"), "utf8");
  const start = source.indexOf("function jobStatus(job)");
  const end = source.indexOf("function jobLine(job)", start);
  const popup = vm.createContext({}); vm.runInContext(source.slice(start,end), popup);
  for (const [stage,label] of Object.entries({preflight:"检查输入与空间",merging:"合并中",validating:"验证中",publishing:"发布成品中"})) {
    assert.equal(vm.runInContext(`jobStatus({status:"${stage}",stage:"${stage}"})`,popup),label);
  }
  assert.equal(vm.runInContext('jobStatus({status:"completed",stage:"publishing"})',popup),"Completed");
});


test("worker preflight and queued-merge aliases preserve a useful stage", () => {
  const h = loadBackground();
  assert.equal(evaluate(h.context, 'processingStage("input_check")'), "preflight");
  assert.equal(evaluate(h.context, 'processingStage("merge_queued")'), "merging");
  assert.equal(evaluate(h.context, 'nativeDiagnosticPatch({stage:"downloading"}, {stage:"postprocess_failed",postprocess:{failedStage:"validating"}}).stage'), "validating");
});
