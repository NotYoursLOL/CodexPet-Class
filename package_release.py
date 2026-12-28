"""Produce a reproducible file list, excluding all runtime data and personal settings."""
import hashlib
import subprocess
import zipfile
from install import HERE, FILES, PS

if __name__ == "__main__":
    subprocess.run([str(PS), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE/"Build.ps1")],check=True)
    target = HERE.parent / "CodexPet-Class-0.1.0-Windows.zip"
    names = [*FILES, "progress.md", "Install.cmd", "install.py", "bin/CodexPet.exe"]
    if (HERE/"repository.txt").exists():
        names.append("repository.txt")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.write(HERE/name, "CodexPet-Class/"+name)
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_name("SHA256SUMS.txt").write_text(f"{digest}  {target.name}\n", "ascii")
    print(target, digest)
