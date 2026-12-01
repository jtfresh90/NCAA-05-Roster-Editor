"""Start NCAA 05 Mod Studio (GUI). With arguments, runs the command line: NCAA05-Mod-Studio.py --help"""
import sys
from ncaa05studio.cli import main
if len(sys.argv) > 1:
    sys.exit(main())
from ncaa05studio.gui.studio import run
sys.exit(run())
