"""PyInstaller entry point for NativeHost.exe (native messaging stdio host)."""

import sys

from agent.native_host import main

if __name__ == "__main__":
    sys.exit(main())
