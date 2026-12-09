@echo off
wscript.exe "%~dp0launch.vbs" --mode nico --robot-config "%~dp0configs\robot.hardware.local.json" %*
