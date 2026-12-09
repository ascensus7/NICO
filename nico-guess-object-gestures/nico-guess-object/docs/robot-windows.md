# NICO connected to this Windows computer

Run `START-ROBOT-NICO.vbs` (double click) or `START-ROBOT-NICO.bat` in the project root.
The game uses its own Python 3.11 environment and local recognition/speech models.
No neighbouring THRISS checkout is required. `START-NICO-GAME.bat` keeps desktop simulation.
For a clean install, model transfer and speaker troubleshooting, see
[the transfer and audio guide](perenos-i-zvuk.md).

## Two live camera views and object memory

The game shows both See3CAM video streams continuously, including during rounds.
The images refresh independently of object recognition. No saved photo or remembered
thumbnail replaces either live view. Recognition boxes are shown outside the answer
phase; the video remains visible while answering.

Show objects one at a time to either eye. Stable recognized classes are saved once
per class, including a small crop, in `data/object_memory.local.json`. They remain
available for future rounds after removal from view and after restarting the game.
The same class seen by both eyes is one entry. The study view uses a separate board
of saved object crops. `Reset remembered objects` is always available under the
camera views: it ends the current round and clears saved objects. Objects still in
view can be recognized and added again after reset.

Use **4× zoom** above the second camera to enlarge the center of its live view.
Recognition and gaze still use the full frames.

The second source is configured with `camera_secondary` and
`camera_secondary_order`; default `auto`/`1` selects the second matching See3CAM.
Both capture channels share one model set, with separate tracking and verification
caches. Restart the running application after code updates.

## Local hardware settings

`configs/robot.hardware.local.json` selects the See3CAM_CU135 camera, local microphone,
LED serial port and `motion.hardware.local.json` motor profile. The current USB mapping
is COM3 (FTDI motor interface) and COM4 (16C0:0483 LED interface). Re-check ports if USB
devices change. Camera selection searches the configured device name and order and
never substitutes a laptop camera in NICO mode. `camera_backend` accepts `auto`,
`dshow`, or `msmf`; `auto` tries both APIs on the same selected device.

The Speaker setting is independent of the microphone and LED port. Choose the
connected playback output from the list, try Test voice, then save it. The blank
selection uses the computer's default playback device. Slovak uses the bundled
Piper Lili voice for offline speech.

The head gestures use `head_y` and `head_z`. Forearm gestures use the elbow
motors. The 3D view names the joints with current feedback. Gaze brings the head inward
when yaw starts outside its range or pitch overshoots a limit by up to one
degree. It moves one axis at a time during recovery.

### Forearm gestures

With the game idle and the area around both arms clear, open **Robot settings**
and select **Forearm gestures (test and enable)**. Wait until the tested forearms
return to their starting angles. NICO lifts the left forearm when inviting a
player or giving a clue, including when it repeats a clue. It waves with the
right forearm at the beginning and end of a series. After an incorrect answer
it lifts one forearm and then the other. On a correct answer it lifts both
forearms and smiles. If only one arm passes the trial, the gestures use that
arm for the current connection.

The starting position is near the neutral upper-arm pose, with both elbows bent
around 90°. Before a forearm moves, the controller checks the supporting joints
and holds them at the angles measured in the trial. If one arm starts outside its range,
the app displays the joint, measured angle and allowed range. The other arm
can continue the test. If neither arm is in range, use the lab's normal
positioning procedure before retrying. Stop robot, Escape and unchecking the
option cancel the gesture and request a hold at the measured positions.

The original robot calibration is copied to `configs/nico_motors.local.json`.
The application profile records its source. The game reads motor IDs, directions,
offsets and existing device limits. It does not write motor EEPROM, firmware,
angle-limit registers, or return-delay settings.

## Existing drivers remain unchanged

`motion.hardware.local.json` points to the existing Python 3.8 interpreter at
`C:\Experiment\Drawing\drawing_venv\Scripts\python.exe`. An application-owned child
process uses the installed pypot driver. Original SDK files, source programs and
environments are not edited. `PYTHONDONTWRITEBYTECODE=1` prevents new bytecode files
in the driver environment. JSON messages over private process pipes carry only
feedback requests and bounded joint commands. Closing the game stops active movements and closes the serial connection.
The motors retain their torque state and hold their last requested positions.

## Check actual hardware

Close any other game instance or program using the cameras/motor port. Double click
`CHECK-ROBOT.vbs` from Windows Explorer. This check reads available joint positions and tests the
robot cameras, without commanding movements or torque. Results appear in
`artifacts/hardware-check.local.json`; a top-level failure is recorded in
`artifacts/hardware-check-error.local.txt`.

The diagnostic must run in the normal Windows desktop session. A sandboxed command
process may enumerate cameras and serial ports but receive Access denied when it
opens them. This cannot establish whether the devices work from a normal session.

When the check succeeds, start `START-ROBOT-NICO.vbs`. Confirm a live camera image,
measured head feedback, motor/LED connected status and local listening status.
Use Robot settings to test the voice and a small greeting gesture, then place at
least three different recognisable objects in the camera view and say
“NICO, poďme hrať” or “NICO, let's play”.

`Stop robot` or Escape cancels queued movements and asks the motor owner to hold
freshly measured positions. Use the robot's physical emergency stop for an emergency.
After a driver fault, restart/reconnect; new commands stay blocked until then.

## Diagnostics and validation

Startup failures: `runs/launcher.log`. Session events: `runs/*.jsonl` including
`robot_connected`, `led_connected`, `camera_first_frame`, and
`offline_listener_ready`. Serial connected confirms opening the port, not that a
physical LED display has visibly changed.

From the project directory:

```powershell
$env:NICO_UI_TESTS = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests use fake motor buses; they validate coordinate conversion, command limits,
actual-device limit checks, incomplete feedback, disabled profiles, unsupported
operations, camera API fallback, game behaviour and GUI lifecycle. Tests do not
replace actual feedback, camera, LED and movement checks on the connected robot.
