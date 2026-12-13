"""`python -m monolog` starts the desktop app (use `python -m monolog.cli` for the terminal app)."""
import sys

from monolog.gui.main import main

sys.exit(main())
