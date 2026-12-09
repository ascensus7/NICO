"""Optional headless URDF diagnostic; the application uses its embedded adapter."""
import json
from pathlib import Path
import sys
from .robot import SimulatorRobot
from .speech import SpeechOutput


def main():
    directory = Path(sys.argv[1]).resolve()
    simulator = SimulatorRobot(SpeechOutput("en",False),directory)
    try:
        for line in sys.stdin:
            command = json.loads(line)
            if command.get("stop"):
                simulator.stop()
            else:
                simulator.gesture(command["gesture"])
            print(json.dumps(simulator.pose),flush=True)
    finally:
        simulator.close()


if __name__ == "__main__":
    main()
