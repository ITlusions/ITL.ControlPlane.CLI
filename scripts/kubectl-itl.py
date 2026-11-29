#!/usr/bin/env python3
"""kubectl plugin: forwards `kubectl itl <args>` to the itlc CLI."""
import shutil
import subprocess
import sys


def main() -> int:
    itlc = shutil.which("itlc")
    if itlc is None:
        print("itlc not found on PATH. Install with: pip install -e .", file=sys.stderr)
        return 127
    return subprocess.call([itlc, *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
