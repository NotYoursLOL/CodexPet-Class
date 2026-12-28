"""Install per user. Test mode redirects every write, including the .lnk target."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BEGIN = "<!-- codexpet-class:start -->"
END = "<!-- codexpet-class:end -->"
FILES = ("task_progress.py", "timing_model.py", "timing_neighbors.py", "desktop_turns.py",
         "pet_progress.py", "feedback.py", "ARTWORK.md", "README.md")
PS = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def powershell(script, **extra):
    subprocess.run([str(PS), "-NoProfile", "-NonInteractive", "-Command",
                    "$ErrorActionPreference='Stop';"+script], check=True, env={**os.environ, **extra})


def merge(text, block):
    if BEGIN not in text and END not in text:
        return text + ("\n\n" if text else "") + block + "\n"
    if text.count(BEGIN)!=1 or text.count(END)!=1 or text.index(BEGIN)>text.index(END):
        raise ValueError("AGENTS.md 中的 CodexPet 配置不完整，请先检查。")
    return text[:text.index(BEGIN)] + block + text[text.index(END)+len(END):]


def install(dest, home, desktop, repo, launch):
    exe = dest/"CodexPet.exe"
    instructions = home/"AGENTS.md"
    skill = home/"skills"/"codex-pet-progress"/"SKILL.md"
    old = instructions.read_bytes().decode("utf-8") if instructions.exists() else ""
    if ((skill.exists() and BEGIN not in skill.read_text("utf-8")) or
        (BEGIN not in old and ("codex-pet-progress" in old or "task_progress.py" in old))):
        raise ValueError("发现另一套 CodexPet 规则，已保留原配置并停止安装。")
    if repo and not re.fullmatch(r"[A-Za-z0-9-]+/[a-zA-Z0-9_.-]+",repo):
        raise ValueError("仓库参数应为 owner/repo")
    python = Path(sys.executable)
    if not python.with_name("pythonw.exe").is_file():
        raise RuntimeError("需要带 pythonw.exe 的 Windows Python 3.10+")
    with sqlite3.connect(":memory:") as db:
        db.execute("SELECT json_extract('{}', '$.x')")
    command = '& "'+str(python)+'" -X utf8 "' + str(dest/"task_progress.py") + '"'
    rules = (HERE/"progress.md").read_text("utf-8").replace("{{CMD}}",command).strip()
    block = BEGIN+"\n"+rules+"\n"+END
    merged = merge(old,block)
    definition = ("---\nname: codex-pet-progress\n"
                  "description: 在本机 CodexPet 记录使用工具的任务阶段，跟踪进度和估时，支持导出自愿反馈。\n"
                  "---\n\n"+block+"\n")
    # A source checkout may still have a binary built before git pull.
    if (HERE/"Build.ps1").is_file():
        subprocess.run([str(PS),"-NoProfile","-ExecutionPolicy","Bypass","-File",str(HERE/"Build.ps1")],check=True)
    dest.mkdir(parents=True,exist_ok=True)
    if exe.exists() and not (dest/"runtime.json").exists():
        raise ValueError("安装位置存在其他程序，已停止。")
    shutil.copy2(HERE/"bin"/"CodexPet.exe",exe)
    for name in FILES:
        shutil.copy2(HERE/name,dest/name)
    (dest/"runtime.json").write_text(json.dumps({"python":str(python)}),"utf-8")
    (dest/"data-root.txt").write_text(str(home),"utf-8")
    (dest/"issues.txt").write_text(f"https://github.com/{repo}/issues/new" if repo else "", "utf-8")
    powershell(r"""
    $folder=if($env:PET_DESKTOP){$env:PET_DESKTOP}else{[Environment]::GetFolderPath('DesktopDirectory')}
    if(!$folder){throw 'Desktop not found'}
    $shell=New-Object -ComObject WScript.Shell
    $path=Join-Path $folder 'CodexPet Class.lnk'
    $link=$shell.CreateShortcut($path)
    if((Test-Path -LiteralPath $path) -and $link.TargetPath -ne $env:PET_EXE){throw 'Shortcut already in use'}
    $link.TargetPath=$env:PET_EXE
    $link.WorkingDirectory=Split-Path -Parent $env:PET_EXE
    $link.IconLocation=$env:PET_EXE+',0'
    $link.Description='CodexPet Class'
    $link.Save()
    if($shell.CreateShortcut($path).TargetPath -ne $env:PET_EXE){throw 'Shortcut check failed'}
    """, PET_DESKTOP=str(desktop or ""),PET_EXE=str(exe))
    skill.parent.mkdir(parents=True,exist_ok=True)
    skill.write_bytes(definition.encode("utf-8"))
    if merged!=old:
        if old and not (dest/"AGENTS.before-install.bak").exists():
            (dest/"AGENTS.before-install.bak").write_bytes(old.encode("utf-8"))
        temp = instructions.with_suffix(".codexpet.tmp")
        temp.write_bytes(merged.encode("utf-8"))
        temp.replace(instructions)
    subprocess.run([str(python),"-X","utf8",str(dest/"task_progress.py"),"--help"],
                   stdout=subprocess.DEVNULL,check=True)
    if launch:
        subprocess.Popen([str(exe)],cwd=dest)
    print(f"已安装 CodexPet Class 和桌面快捷方式。\n{exe}\n{skill}\n新开 Codex 会话使用进度 Skill。")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--sandbox",type=Path,help="仅在隔离目录演练安装，不启动桌宠")
    config=HERE/"repository.txt"
    parser.add_argument("--repo",default=config.read_text("utf-8-sig").strip() if config.exists() else "")
    args=parser.parse_args()
    if args.sandbox:
        root=args.sandbox.resolve()
        (root/"Desktop").mkdir(exist_ok=True,parents=True)
        install(root/"App",root/"Codex",root/"Desktop",args.repo,False)
    else:
        home=Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()
        install(Path(os.environ["LOCALAPPDATA"])/"CodexPet-Class",home,None,args.repo,True)
