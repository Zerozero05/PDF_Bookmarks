"""Verify frozen CLI startup and onefile/portable TkDnD/OCR resources."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from PyInstaller.archive.readers import CArchiveReader

if __package__:
    from .build_windows import TLS_POLICY
else:
    from build_windows import TLS_POLICY


ROOT = Path(__file__).resolve().parents[1]


def verify_identity(executable, variant, entrypoint=None):
    """Inspect the identity embedded in PYZ, never infer it from a path."""
    bundle = CArchiveReader(str(executable))
    identity = {}
    exec(bundle.open_embedded_archive("PYZ.pyz").extract("_build_identity"), identity)
    current = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if identity.get("APP_VERSION") != current or identity.get("BUILD_VARIANT") != variant:
        raise RuntimeError(f"Frozen identity does not match VERSION/{variant}: {executable}")
    if entrypoint is not None and identity.get("BUILD_ENTRYPOINT") != entrypoint:
        raise RuntimeError(f"Frozen entrypoint does not match {entrypoint}: {executable}")
    if TLS_POLICY.is_file():
        try:
            policy = ((Path(executable).parent / "_internal" / TLS_POLICY.name).read_bytes()
                      if variant == "portable" else bundle.extract(TLS_POLICY.name))
        except (KeyError, FileNotFoundError):
            raise RuntimeError(f"Missing frozen TLS policy {TLS_POLICY.name}: {executable}") from None
        if policy != TLS_POLICY.read_bytes():
            raise RuntimeError(f"Frozen TLS policy differs from the build interpreter: {executable}")
    print(f"Verified embedded identity: {current} / {variant}")
    return bundle


def verify_resources(names):
    names = [name.replace("\\", "/").lower() for name in names]
    requirements = {
        "Python runtime": lambda name: name.startswith("python3") and name.endswith(".dll"),
        "Tcl runtime": lambda name: name.endswith("tcl86t.dll") or name.endswith("tcl90.dll"),
        "Tk runtime": lambda name: name.endswith("tk86t.dll") or name.endswith("tk90.dll"),
        "Tcl scripts": lambda name: name == "_tcl_data/init.tcl",
        "Tk scripts": lambda name: name == "_tk_data/tk.tcl",
        "application icon": lambda name: name == "assets/pdf_bookmarks.ico",
        "TkDnD runtime": lambda name: "tkinterdnd2/tkdnd/win-x64" in name and name.endswith(".dll"),
        "TkDnD scripts": lambda name: "tkinterdnd2/tkdnd/win-x64" in name and name.endswith("/pkgindex.tcl"),
        "OCR configuration": lambda name: name.startswith("rapidocr/") and name.endswith(".yaml"),
        "OCR models": lambda name: name.startswith("rapidocr/models/") and name.endswith(".onnx"),
        "ONNX Runtime": lambda name: name.endswith("onnxruntime_pybind11_state.pyd"),
        "OpenCV runtime": lambda name: name.startswith("cv2/") and name.endswith(".pyd"),
        "NumPy runtime": lambda name: name.startswith("numpy/") and "/_multiarray_umath" in name and name.endswith(".pyd"),
    }
    for label, matches in requirements.items():
        count = sum(matches(name) for name in names)
        if count < (3 if label == "OCR models" else 1):
            raise RuntimeError(f"Missing frozen {label}")
        print(f"Verified {label}: {count} resources")


def verify_portable(folder):
    executable = folder / "PDF_Bookmarks.exe"
    with executable.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError(f"Not a Windows executable: {executable}")
    runtime = folder / "_internal"
    verify_resources(path.relative_to(runtime).as_posix()
                     for path in runtime.rglob("*") if path.is_file())


def main():
    subprocess.run([str(ROOT / "dist/PDF_Bookmarks_CLI.exe"), "--help"],
                   check=True, timeout=60)
    bundle = verify_identity(ROOT / "dist/PDF_Bookmarks.exe", "single", "gui")
    verify_resources(bundle.toc)
    verify_portable(ROOT / "dist/portable/PDF_Bookmarks")
    verify_identity(ROOT / "dist/portable/PDF_Bookmarks/PDF_Bookmarks.exe", "portable", "gui")
    verify_identity(ROOT / "dist/PDF_Bookmarks_CLI.exe", "single", "cli")
    verify_identity(ROOT / "dist/updater/updater.exe", "single", "updater")
    with tempfile.TemporaryDirectory(prefix="pdf-tls-") as directory:
        for variant in ("dist", "dist/portable/PDF_Bookmarks"):
            report = Path(directory) / (Path(variant).name + ".json")
            subprocess.run([str(ROOT / variant / "PDF_Bookmarks.exe"), "--check-ai", "tls", str(report)],
                           check=True, timeout=60)
            if json.loads(report.read_text(encoding="utf-8")) != {"action": "tls", "ok": True}:
                raise RuntimeError(f"{variant} cannot initialize HTTPS certificate verification")
    print("Verified HTTPS initialization inside the single-file and portable GUIs")
    if "updater.exe" not in bundle.toc:
        raise RuntimeError("Single build is missing its external updater resource")
    updater = ROOT / "dist/portable/PDF_Bookmarks/_internal/updater.exe"
    with updater.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise RuntimeError("Portable build is missing its external updater resource")
    with (ROOT / "dist/updater/updater.exe").open("rb") as stream:
        expected = hashlib.file_digest(stream, "sha256").hexdigest()
    if hashlib.sha256(bundle.extract("updater.exe")).hexdigest() != expected:
        raise RuntimeError("Single embedded updater does not match the tested helper")
    with updater.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise RuntimeError("Portable embedded updater does not match the tested helper")
    print("Verified Single/Portable embedded updater SHA-256 matches the tested external helper")


if __name__ == "__main__":
    main()
