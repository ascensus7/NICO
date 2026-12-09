#!/usr/bin/env fish
set -l root (dirname (realpath (status filename)))
if test -f "$root/.venv/bin/activate.fish"
    source "$root/.venv/bin/activate.fish"; or exit 1
else if test -f "$root/../THRISS/.venv/bin/activate.fish"
    source "$root/../THRISS/.venv/bin/activate.fish"; or exit 1
end
set -l python_command python
if not command -q python
    set python_command python3
end
cd "$root"; or exit 1
set -x PYTHONPATH "$root/src" $PYTHONPATH
$python_command -m nico_game.app $argv
