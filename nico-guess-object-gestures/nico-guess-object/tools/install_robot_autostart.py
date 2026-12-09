"""Generate or install a GUI-session launcher on the target robot, never a motor test."""
import argparse
from pathlib import Path
import os
import sys
from nico_game.paths import ROOT


def quote(value):
    value=str(value)
    if any(c in value for c in "\n\r"):
        raise ValueError("Invalid path")
    return '"'+value.replace('\\','\\\\').replace('"','\\"').replace('`','\\`').replace('$','\\$')+'"'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--thriss-root",type=Path,default=ROOT.parent/"THRISS")
    parser.add_argument("--destination",type=Path,help="Explicit target autostart directory")
    parser.add_argument("--install",action="store_true",help="Install for this user on this target computer")
    args=parser.parse_args()
    if args.destination:
        directory=args.destination.resolve()
    elif args.install:
        directory=(Path(os.environ["APPDATA"])/"Microsoft/Windows/Start Menu/Programs/Startup" if os.name=="nt"
                   else Path.home()/".config/autostart")
    else:
        directory=ROOT/"deployment"
    directory.mkdir(parents=True,exist_ok=True)
    if os.name=="nt":
        path=directory/"NicoGuess.vbs"
        launcher=str(ROOT/"launch.vbs").replace('"','""')
        thriss=str(args.thriss_root.resolve()).replace('"','""')
        content='Set s = CreateObject("WScript.Shell")\n'
        content+='s.Run "wscript.exe ""'+launcher+'"" --mode nico --thriss-root ""'+thriss+'""", 0, False\n'
    else:
        path=directory/"nico-guess.desktop"
        executable=quote(sys.executable)+" -m nico_game.app --mode nico --thriss-root "+quote(args.thriss_root.resolve())
        content="[Desktop Entry]\nType=Application\nName=NICO Guess the Object\nTerminal=false\nX-GNOME-Autostart-enabled=true\n"
        content+="Path="+str(ROOT)+"\nExec="+executable+"\n"
    if path.exists() and path.read_text(encoding="utf-8")!=content:
        raise SystemExit("Existing launcher differs; choose an explicit new destination")
    path.write_text(content,encoding="utf-8")
    print("Launcher:",path)
    print("Installed for graphical login" if args.install or args.destination else "Generated only; autostart settings were not changed")


if __name__=="__main__": main()
