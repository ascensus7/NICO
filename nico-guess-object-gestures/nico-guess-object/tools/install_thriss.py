"""Install only a thin entry point; never replace THRISS main.py or motor code."""
import argparse
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--thriss-root",type=Path,required=True)
    args = parser.parse_args()
    target = args.thriss_root.resolve() / "project/guess_object.py"
    if not (target.parent / "agentspace.py").is_file():
        raise SystemExit("This does not look like THRISS/project")
    source = '''# Generated NICO game entry point. Original THRISS main.py is untouched.
from pathlib import Path
import sys
if sys.version_info[:2] != (3, 11):
    raise SystemExit("Activate the Python 3.11 THRISS/game environment first.")
from nico_game.app import main
if __name__ == "__main__":
    if "--thriss-root" not in sys.argv:
        sys.argv.extend(["--thriss-root", str(Path(__file__).resolve().parents[1])])
    raise SystemExit(main())
'''
    if target.exists() and target.read_text(encoding="utf-8") != source:
        raise SystemExit("Existing guess_object.py differs; preserve it and choose an explicit installation location.")
    target.write_text(source,encoding="utf-8")
    print("Installed entry:",target)
