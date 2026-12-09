#!/usr/bin/env fish
set -l here (dirname (realpath (status filename)))
if test -f "$here/.venv/bin/activate.fish"
    source "$here/.venv/bin/activate.fish"; or exit 1
end
set -x PYTHONPATH "$here/src" $PYTHONPATH
cd "$here"; or exit 1
python -m nico_game.app --mode nico --thriss-root "$here/../THRISS" $argv
