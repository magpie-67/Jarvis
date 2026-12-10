"""Makes JARVIS a Windows app: a Start-menu shortcut and a desktop shortcut, with JARVIS's icon,
that start JARVIS.pyw with no black window. Then: right-click the shortcut → Pin to taskbar
(on Windows 11: Start → All apps → JARVIS → right-click → Pin to taskbar).

Run once from the jarvis folder:  py tools\\install_app.py
Remove: delete the two JARVIS shortcuts. Nothing else is installed."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pythonw() -> str:
    w = Path(sys.executable).with_name("pythonw.exe")
    if w.exists():
        return str(w)
    return shutil.which("pythonw") or shutil.which("pyw") or sys.executable


def shortcut(path: Path, target: str, args: str) -> None:
    q = lambda s: "'" + str(s).replace("'", "''") + "'"   # PowerShell single-quoted string
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(path)});"
          f"$s.TargetPath={q(target)};$s.Arguments={q(args)};$s.WorkingDirectory={q(ROOT)};"
          f"$s.IconLocation={q(ROOT / 'ui' / 'jarvis.ico')};$s.Description='JARVIS';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], check=True)


def main() -> None:
    if os.name != "nt":
        sys.exit("This makes Windows shortcuts. On other systems run: python3 JARVIS.pyw")
    target, args = pythonw(), f'"{ROOT / "JARVIS.pyw"}"'
    start = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "JARVIS.lnk"
    desk = Path(os.environ["USERPROFILE"]) / "Desktop"
    try:
        import winreg  # the real Desktop, which OneDrive often moves
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            desk = Path(os.path.expandvars(winreg.QueryValueEx(k, "Desktop")[0]))
    except OSError:
        pass
    for p in (start, desk / "JARVIS.lnk"):
        shortcut(p, target, args)
        print(f"made {p}")
    print("\nNow pin it: Start → All apps → JARVIS → right-click → Pin to taskbar.")


if __name__ == "__main__":
    main()
