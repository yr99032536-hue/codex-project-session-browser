const {app, ipcMain} = require("electron");
const fs = require("node:fs");

if (process.env.CODEX_NUMBERING_LAB !== "1" ||
    process.execPath !== "/mnt/app/ChatGPT" || process.env.CODEX_HOME !== "/mnt/codex-home") {
  throw new Error("This instrumentation only runs inside the isolated numbering lab");
}
fs.writeFileSync("/mnt/instrumentation-loaded.json", JSON.stringify({pid:process.pid,execPath:process.execPath}));
process.on("exit", code => fs.writeFileSync("/mnt/process-exit.json", JSON.stringify({code})));
for (const event of ["before-quit", "will-quit", "quit", "window-all-closed"]) {
  app.on(event, () => fs.appendFileSync("/mnt/lifecycle.log", event + "\n"));
}

ipcMain.handle("cnpb:read-index", event => {
  const url = new URL(event.senderFrame.url);
  const trusted = url.protocol === "app:" && url.hostname === "-" ||
    url.protocol === "file:" && url.pathname.startsWith("/mnt/app/resources/app.asar/webview/");
  if (event.senderFrame !== event.sender.mainFrame || !trusted) {
    throw new Error("Untrusted numbering index reader");
  }
  const path = "/mnt/numbering-index.json", stat = fs.lstatSync(path);
  if (!stat.isFile() || stat.isSymbolicLink() || stat.size > 1024 * 1024) return null;
  return JSON.parse(fs.readFileSync(path, "utf8"));
});

ipcMain.handle("cnpb:lab-step", (event, step) => {
  if (event.senderFrame !== event.sender.mainFrame ||
      !["initial", "new-number", "renumber", "stale", "malformed", "live-snapshot"].includes(step)) {
    throw new Error("Invalid lab fixture step");
  }
  const stages = JSON.parse(fs.readFileSync("/mnt/fixture-stages.json", "utf8"));
  const index = step === "live-snapshot" ? JSON.parse(fs.readFileSync("/mnt/live-index-snapshot.json", "utf8")) : stages[step];
  index.generatedAt = Date.now() - (step === "stale" ? 120000 : 0);
  fs.writeFileSync("/mnt/.numbering-index.next", JSON.stringify(index));
  fs.renameSync("/mnt/.numbering-index.next", "/mnt/numbering-index.json");
});

let started = false;
async function onLoaded(window) {
    if (started) return;
    started = true;
    fs.writeFileSync("/mnt/renderer-started.json", JSON.stringify({url:window.webContents.getURL()}));
    try {
      const ping = await window.webContents.executeJavaScript("1+1");
      fs.writeFileSync("/mnt/renderer-ping.json", JSON.stringify({ping}));
      const result = await window.webContents.executeJavaScript(`
        import(new URL("./assets/desktop-numbering-lab-probe.mjs", location.href).href)
          .then(module => module.run())
      `);
      fs.writeFileSync("/mnt/renderer-report.json", JSON.stringify(result, null, 2));
      const screenshot = await window.webContents.capturePage();
      fs.writeFileSync("/mnt/renderer.png", screenshot.toPNG());
      app.exit(result.passed ? 0 : 2);
    } catch (error) {
      fs.writeFileSync("/mnt/renderer-report.json", JSON.stringify({passed: false, error: String(error), stack: error.stack}, null, 2));
      app.exit(3);
    }
}
module.exports.onLoaded = onLoaded;
app.on("browser-window-created", (_event, window) => {
  window.webContents.once("did-finish-load", () => onLoaded(window));
});
setTimeout(() => {
  fs.writeFileSync("/mnt/timeout.json", JSON.stringify({error: "No completed renderer probe"}));
  app.exit(4);
}, 35000).unref();
