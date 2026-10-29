import argparse
import copy
import hashlib
import json
import os
import struct
import subprocess
import secrets
import time
from pathlib import Path


BASELINE_SHA256 = "5e5e186b50fe970b45744fd7bdf288980862af2d01c588d12dd509fb3c794c8a"
PRIMARY = "webview/assets/app-primary-d5249963d7d5.js"
BOOTSTRAP = ".vite/build/early-bootstrap.js"
PRELOAD = ".vite/build/preload.js"
MAIN = ".vite/build/main-UOTY8NmV.js"
SELECTOR = "e.map(e=>{let n=Nh(e);return{key:n,orderKey:zge(t,n),kind:`local`,threadKey:e,recencyAt:Ihe(t,e)}})"
SELECTOR_PATCH = "e.map(e=>{let n=Nh(e);return{key:n,orderKey:zge(t,n),kind:`local`,threadKey:e,recencyAt:Ihe(t,e),managedIdentity:cnpbTaskIdentity(t(KT,e))}})"
HOOK = "w=J(TNe,m),T=J(B9n,d),E=X(Xv)"
HOOK_PATCH = "w=J(TNe,m),T=J(B9n,d),cnpbIndex=cnpbUseIndex(),E=X(Xv)"
SORT = "else I=t[14];let L=null;"
SORT_PATCH = "else I=t[14];I=cnpbSort(I,cnpbIndex,{projectId:m,localProjectId:u,presentation:b,navigationListId:f});let L=null;"
LOADED = "z.webContents.once(`did-finish-load`,()=>{z.webContents.setZoomLevel(0)"
LOADED_PATCH = "z.webContents.once(`did-finish-load`,()=>{require(\"./desktop-numbering-lab.cjs\").onLoaded(z);z.webContents.setZoomLevel(0)"


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


class Asar:
    def __init__(self, path):
        self.path = path
        with path.open("rb") as handle:
            fields = struct.unpack("<4I", handle.read(16))
            self.start = 8 + fields[1]
            self.header = json.loads(handle.read(fields[3]))

    def entry(self, path):
        entry = self.header
        for part in path.split("/"):
            entry = entry["files"][part]
        return entry

    def read(self, path):
        entry = self.entry(path)
        if entry.get("unpacked") or "offset" not in entry:
            raise ValueError("Expected a packed regular ASAR member")
        with self.path.open("rb") as handle:
            handle.seek(self.start + int(entry["offset"]))
            return handle.read(entry["size"])

    def rewrite(self, destination, replacements):
        header = copy.deepcopy(self.header)
        for name in replacements:
            current = header
            parts = name.split("/")
            for part in parts[:-1]:
                current = current.setdefault("files", {}).setdefault(part, {"files": {}})
            current.setdefault("files", {}).setdefault(parts[-1], {"size": 0, "offset": "0"})
        members = []

        def walk(folder, prefix=""):
            for name, entry in folder["files"].items():
                path = prefix + name
                if "files" in entry:
                    walk(entry, path + "/")
                elif "offset" in entry and not entry.get("unpacked"):
                    members.append((path, entry))

        walk(header)
        offset = 0
        for name, entry in members:
            entry["offset"] = str(offset)
            if name in replacements:
                data = replacements[name]
                entry["size"] = len(data)
                block_size = entry.get("integrity", {}).get("blockSize", 4194304)
                entry["integrity"] = {
                    "algorithm": "SHA256", "hash": hashlib.sha256(data).hexdigest(),
                    "blockSize": block_size,
                    "blocks": [hashlib.sha256(data[i:i + block_size]).hexdigest()
                               for i in range(0, len(data), block_size)],
                }
            offset += entry["size"]
        encoded = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode()
        payload = struct.pack("<I", len(encoded)) + encoded
        payload += b"\0" * (-len(payload) % 4)
        header_pickle = struct.pack("<I", len(payload)) + payload
        with destination.open("xb") as output, self.path.open("rb") as source:
            output.write(struct.pack("<II", 4, len(header_pickle)))
            output.write(header_pickle)
            for name, entry in members:
                if name in replacements:
                    output.write(replacements[name])
                else:
                    original = self.entry(name)
                    source.seek(self.start + int(original["offset"]))
                    remaining = original["size"]
                    while remaining:
                        block = source.read(min(remaining, 1024 * 1024))
                        if not block:
                            raise ValueError("Truncated source ASAR")
                        output.write(block)
                        remaining -= len(block)


def replace_exact(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"App patch anchor changed: {before[:60]}")
    return source.replace(before, after, 1)


def patch_primary(source):
    source = replace_exact(source, SELECTOR, SELECTOR_PATCH)
    source = replace_exact(source, HOOK, HOOK_PATCH)
    source = replace_exact(source, SORT, SORT_PATCH)
    return ('import {taskIdentity as cnpbTaskIdentity,sortManagedRows as cnpbSort,'
            'createUseIndex as cnpbCreateUseIndex} from "./desktop-numeric-sort.mjs";'
            'const cnpbUseIndex=cnpbCreateUseIndex({useState:(...a)=>R9n.useState(...a),'
            'useEffect:(...a)=>R9n.useEffect(...a)});' + source +
            '\nexport function __cnpbLabComponentSource(){return T9n.toString()}\n')


def patch_lab(lab):
    lab = lab.resolve(strict=True)
    if not (lab / "LAB_ONLY.json").is_file():
        raise ValueError("Missing isolated-lab marker")
    path = lab / "app/resources/app.asar"
    if path.resolve() != path or path.stat().st_uid != os.getuid() or path.stat().st_nlink != 1:
        raise ValueError("Refusing a symlink, shared hardlink, or non-owned app")
    if digest(path) != BASELINE_SHA256:
        raise ValueError("Unrecognized app version or already modified archive")
    archive = Asar(path)
    primary = patch_primary(archive.read(PRIMARY).decode())
    resources = Path(__file__).parent
    replacements = {
        PRIMARY: primary.encode(),
        "webview/assets/desktop-numeric-sort.mjs": (resources / "desktop_numeric_sort.mjs").read_bytes(),
        BOOTSTRAP: archive.read(BOOTSTRAP) + b'\nrequire("./desktop-numbering-lab.cjs");\n',
        MAIN: (b'require("./desktop-numbering-lab.cjs");\n' +
               replace_exact(archive.read(MAIN).decode(), LOADED, LOADED_PATCH).encode()),
        PRELOAD: archive.read(PRELOAD) + (
            '\nrequire("electron").contextBridge.exposeInMainWorld("codexNumberingReadOnly",'
            '{read:()=>require("electron").ipcRenderer.invoke("cnpb:read-index")});\n'
            'require("electron").contextBridge.exposeInMainWorld("codexNumberingLabFixtures",'
            '{advance:step=>require("electron").ipcRenderer.invoke("cnpb:lab-step",step)});\n'
        ).encode(),
        ".vite/build/desktop-numbering-lab.cjs": (resources / "desktop_lab_host.cjs").read_bytes(),
    }
    probe = (resources / "desktop_lab_probe.mjs").read_text()
    component = primary[primary.index("function T9n("):primary.index("function E9n(")]
    selector = primary[primary.index("B9n=Dc(Z,") + len("B9n=Dc(Z,"):]
    selector = selector[:selector.index(",{isEqual:L9n.default})")]
    replacements["webview/assets/desktop-numbering-lab-probe.mjs"] = (
        probe.replace("/* COMPONENT */", component).replace("/* SELECTOR */", selector)
    ).encode()
    temp = path.with_suffix(".lab-new")
    archive.rewrite(temp, replacements)
    verify = Asar(temp)
    for name, data in replacements.items():
        if verify.read(name) != data:
            raise ValueError(f"Repacked member differs: {name}")
    os.replace(temp, path)
    (lab / "patch-report.json").write_text(json.dumps({
        "version": 1, "baseline": BASELINE_SHA256, "patched": digest(path),
        "members": {name: hashlib.sha256(data).hexdigest() for name, data in replacements.items()},
    }, indent=2))


def write_fixtures(lab):
    projected = lab / "fixture-stages-cli.json"
    if projected.is_file():
        (lab / "fixture-stages.json").write_bytes(projected.read_bytes())
        return
    project = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"

    def entry(identity, number, title):
        return {"threadId": f"00000000-0000-4000-8000-{identity:012d}",
                "localProjectId": project, "linkedProjectId": "g-p-numbering-lab",
                "number": number, "title": title}

    initial = [entry(1, 1, "1.기존 대화 하나"), entry(3, 3, "3.기존 대화 셋"),
               entry(10, 10, "10.기존 대화 열")]
    stages = {}
    for name in ("initial", "new-number", "renumber", "stale", "malformed"):
        rows = copy.deepcopy(initial)
        if name == "new-number":
            rows.append(entry(11, 11, "11.새로 만든 대화"))
        elif name != "initial":
            rows.append(entry(11, 2, "2.새로 만든 대화"))
        if name == "malformed":
            rows.append(entry(12, 2, "2.중복 번호"))
        stages[name] = {"version": 1, "policyDigest": "a" * 64, "generatedAt": 0, "entries": rows}
    (lab / "fixture-stages.json").write_text(json.dumps(stages, ensure_ascii=False))


def run_lab(lab, timeout=45):
    lab = lab.resolve(strict=True)
    if not (lab / "LAB_ONLY.json").is_file() or not (lab / "patch-report.json").is_file():
        raise ValueError("Not a patched isolated lab")
    write_fixtures(lab)
    for name in ("renderer-report.json", "timeout.json", "renderer.png", "renderer-started.json", "instrumentation-loaded.json"):
        (lab / name).unlink(missing_ok=True)
    for name in ("home", "codex-home", "user-data", "config", "data", "cache", "state", "run"):
        (lab / name).mkdir(exist_ok=True, mode=0o700)
    env = {
        "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/mnt/home",
        "CODEX_HOME": "/mnt/codex-home", "CODEX_ELECTRON_USER_DATA_PATH": "/mnt/user-data",
        "XDG_CONFIG_HOME": "/mnt/config", "XDG_DATA_HOME": "/mnt/data",
        "XDG_STATE_HOME": "/mnt/state", "XDG_CACHE_HOME": "/mnt/cache",
        "XDG_RUNTIME_DIR": "/mnt/run", "CODEX_NUMBERING_LAB": "1",
    }
    display_number = next(n for n in range(170, 190) if not Path(f"/tmp/.X11-unix/X{n}").exists()
                          and not Path(f"/tmp/.X{n}-lock").exists())
    authority = lab / "xephyr.Xauthority"
    authority.touch(mode=0o600, exist_ok=True)
    subprocess.run(["xauth", "-f", str(authority), "add", f":{display_number}", ".", secrets.token_hex(16)],
                   check=True, capture_output=True)
    env.update({"DISPLAY": f":{display_number}", "XAUTHORITY": "/mnt/xephyr.Xauthority"})
    command = [
        "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/", "/",
        "--tmpfs", "/home", "--tmpfs", "/tmp", "--tmpfs", "/run", "--bind", str(lab), "/mnt",
        "--proc", "/proc", "--dev", "/dev", "--dir", "/tmp/.X11-unix",
        "--ro-bind", f"/tmp/.X11-unix/X{display_number}", f"/tmp/.X11-unix/X{display_number}",
        "--chdir", "/mnt/home", "/mnt/app/ChatGPT", "--user-data-dir=/mnt/user-data",
        "--disable-gpu",
    ]
    parent_env = {name: os.environ[name] for name in ("DISPLAY", "XAUTHORITY", "PATH", "HOME") if name in os.environ}
    with (lab / "xephyr.log").open("w") as display_log:
        display = subprocess.Popen(["Xephyr", f":{display_number}", "-screen", "1280x960", "-nolisten", "tcp",
                                    "-no-host-grab", "-auth", str(authority), "-title", "Codex Numbering Lab (isolated)"],
                                   env=parent_env, stdout=display_log, stderr=subprocess.STDOUT)
        try:
            for _ in range(40):
                if Path(f"/tmp/.X11-unix/X{display_number}").exists():
                    break
                if display.poll() is not None:
                    raise RuntimeError("Nested display failed")
                time.sleep(0.05)
            subprocess.run(["xdotool", "search", "--pid", str(display.pid), "windowminimize"],
                           env=parent_env, capture_output=True, timeout=3)
            with (lab / "patched-launch.log").open("w") as log:
                process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                try:
                    code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise RuntimeError("Isolated app test timed out")
        finally:
            display.terminate()
            try:
                display.wait(timeout=5)
            except subprocess.TimeoutExpired:
                display.kill()
                display.wait()
    report = lab / "renderer-report.json"
    if not report.is_file() or not json.loads(report.read_text()).get("passed"):
        raise RuntimeError(f"Renderer verification did not pass (app exit {code})")
    return code


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("patch", "run"))
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    if args.action == "patch":
        patch_lab(args.lab)
    else:
        raise SystemExit(run_lab(args.lab))
