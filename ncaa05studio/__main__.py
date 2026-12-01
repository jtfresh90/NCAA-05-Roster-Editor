import sys
from .cli import main

if len(sys.argv) > 1:
    sys.exit(main())
else:
    from .gui.studio import run
    sys.exit(run())
