#!/usr/bin/env fish
set -l here (dirname (realpath (status filename)))
if test (count $argv) -lt 1
    echo 'Usage: fish run-thriss.fish /path/to/THRISS [game options]'
    exit 1
end
set -l thriss_root (realpath "$argv[1]")
set -e argv[1]
set -x PYTHONPATH "$here/src" $PYTHONPATH
python -m nico_game.app --thriss-root "$thriss_root" $argv
