import argparse
import json
import os
from pathlib import Path

from desktop_lab import Asar, BASELINE_SHA256, MAIN, PRELOAD, PRIMARY, LOADED, digest, patch_primary, replace_exact


def discover_recipe(archive):
    assets = archive.header["files"]["webview"]["files"]["assets"]["files"]
    builds = archive.header["files"][".vite"]["files"]["build"]["files"]
    from desktop_lab import SELECTOR, HOOK, SORT
    primaries = []
    for name in assets:
        if name.startswith("app-primary-") and name.endswith(".js"):
            member = f"webview/assets/{name}"
            text = archive.read(member).decode()
            if all(text.count(anchor) == 1 for anchor in (SELECTOR, HOOK, SORT)):
                primaries.append(member)
    mains = []
    for name in builds:
        if name.startswith("main-") and name.endswith(".js"):
            member = f".vite/build/{name}"
            if archive.read(member).decode().count(LOADED) == 1:
                mains.append(member)
    if len(primaries) != 1 or len(mains) != 1:
        raise ValueError("New app source structure is incompatible; keeping the official app")
    return primaries[0], mains[0]


def replacement_members(archive):
    primary_member, main_member = discover_recipe(archive)
    primary = patch_primary(archive.read(primary_member).decode())
    primary = primary.replace('\nexport function __cnpbLabComponentSource(){return T9n.toString()}\n', "")
    source = Path(__file__).parent
    replacements = {
        primary_member: primary.encode(),
        "webview/assets/desktop-numeric-sort.mjs": (source / "desktop_numeric_sort.mjs").read_bytes(),
        main_member: (b'require("./desktop-numbering-host.cjs");\n' + replace_exact(archive.read(main_member).decode(), LOADED,
            'z.webContents.once(`did-finish-load`,()=>{require("./desktop-numbering-host.cjs").onLoaded(z);z.webContents.setZoomLevel(0)').encode()),
        PRELOAD: archive.read(PRELOAD) + b'\nrequire("electron").contextBridge.exposeInMainWorld("codexNumberingReadOnly",{read:()=>require("electron").ipcRenderer.invoke("cnpb:read-index"),verifyMode:Boolean(process.env.CODEX_DESKTOP_NUMBERING_VERIFY_DIR)});\n',
        ".vite/build/desktop-numbering-host.cjs": (source / "desktop_numbering_host.cjs").read_bytes(),
        ".vite/build/desktop-numbering-verifier.cjs": (source / "desktop_numbering_verifier.cjs").read_bytes(),
    }
    return replacements, primary_member, main_member


def verify_candidate(source_archive, candidate_archive):
    replacements, _, _ = replacement_members(source_archive)
    if any(candidate_archive.read(name) != value for name, value in replacements.items()):
        raise ValueError("Previously verified app contains a different patch; a new UI verification is required")


def patch_runtime(app):
    app = app.resolve(strict=True)
    archive_path = app / "resources/app.asar"
    if archive_path.stat().st_uid != os.getuid() or archive_path.stat().st_nlink != 1:
        raise ValueError("Only a private complete app copy may be patched")
    baseline = digest(archive_path)
    archive = Asar(archive_path)
    replacements, primary_member, main_member = replacement_members(archive)
    temporary = archive_path.with_suffix(".numbering-new")
    archive.rewrite(temporary, replacements)
    candidate = Asar(temporary)
    if any(candidate.read(name) != value for name, value in replacements.items()):
        raise ValueError("Desktop runtime archive verification failed")
    os.replace(temporary, archive_path)
    return {"version": 1, "baseline": baseline, "patched": digest(archive_path),
            "primaryMember": primary_member, "mainMember": main_member}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    args = parser.parse_args()
    print(json.dumps(patch_runtime(args.app)))
