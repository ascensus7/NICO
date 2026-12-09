"""Hidden desktop entry point with a persistent error log."""
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))


def main():
    import traceback
    import tkinter.messagebox
    directory=ROOT/'runs'
    directory.mkdir(exist_ok=True)
    with (directory/'launcher.log').open('a',encoding='utf-8',buffering=1) as log:
        sys.stdout=sys.stderr=log
        try:
            from nico_game.app import main as application
            return application()
        except Exception:
            traceback.print_exc()
            tkinter.messagebox.showerror('NICO', 'Could not start the game. Details: '+str(directory/'launcher.log'))
            return 1


if __name__=='__main__':sys.exit(main())
