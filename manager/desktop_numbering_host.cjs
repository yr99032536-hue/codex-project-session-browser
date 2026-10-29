const {app, ipcMain} = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const crypto = require("node:crypto");

const codexHome = path.resolve(process.env.CODEX_HOME || path.join(os.homedir(), ".codex"));
const indexPath = path.resolve(process.env.CODEX_DESKTOP_NUMBERING_INDEX ||
  path.join(os.homedir(), ".local/share/codex-project-picker/desktop-numbering-index.json"));
const policyPath = path.resolve(process.env.CODEX_DESKTOP_NUMBERING_POLICY ||
  path.join(os.homedir(), ".gjc/catalogue-projects.json"));

function trusted(event) {
  if (!event.senderFrame || event.senderFrame !== event.sender.mainFrame) return false;
  const url = new URL(event.senderFrame.url);
  return url.protocol === "app:" && url.hostname === "-";
}

function readIndex() {
  let descriptor;
  try {
    descriptor = fs.openSync(indexPath, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
    const stat = fs.fstatSync(descriptor);
    if (!stat.isFile() || stat.uid !== process.getuid() || (stat.mode & 0o077) || stat.size > 1024 * 1024) return null;
    const value = JSON.parse(fs.readFileSync(descriptor, "utf8"));
    const auth = JSON.parse(fs.readFileSync(path.join(codexHome, "auth.json"), "utf8"));
    const claims = JSON.parse(Buffer.from(auth.tokens.access_token.split(".")[1], "base64url"));
    const identity = claims["https://api.openai.com/auth"];
    const policyDigest = crypto.createHash("sha256").update(fs.readFileSync(policyPath)).digest("hex");
    if (value.version !== 1 || value.scope?.codexHome !== codexHome ||
        value.scope.accountId !== auth.tokens.account_id || value.scope.accountId !== identity.chatgpt_account_id ||
        value.scope.userId !== identity.chatgpt_user_id || value.policyDigest !== policyDigest ||
        !Number.isSafeInteger(value.generatedAt) || Date.now() - value.generatedAt > 60000 ||
        value.generatedAt > Date.now() + 5000) return null;
    return value;
  } catch { return null; }
  finally { if (descriptor !== undefined) fs.closeSync(descriptor); }
}

ipcMain.handle("cnpb:read-index", event => trusted(event) ? readIndex() : null);

module.exports.onLoaded = window => {
  const directory = process.env.CODEX_DESKTOP_NUMBERING_VERIFY_DIR;
  if (!directory || !codexHome.startsWith(path.resolve(directory) + path.sep) ||
      !fs.existsSync(path.join(directory, "REAL_PROJECT_VERIFY.json"))) return;
  require("./desktop-numbering-verifier.cjs").run(window, directory, readIndex);
};
