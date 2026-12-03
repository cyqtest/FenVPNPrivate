"""PyInstaller entry point for CoreService.exe."""

import os
import sys

# --noconsole builds have no real stdout/stderr; logging goes to files, but
# handlers touching a None stream would spam errors.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

from agent.main import main

if __name__ == "__main__":
    sys.exit(main())
