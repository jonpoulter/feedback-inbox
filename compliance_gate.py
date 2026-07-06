#!/usr/bin/env python3
"""Root CLI shim for the compliance gate; delegates to ``compliance.gate:main``.

Lets you run the gate straight from a checkout (``python compliance_gate.py .``)
without installing the console script.
"""

from __future__ import annotations

import sys

from compliance.gate import main

if __name__ == "__main__":
    sys.exit(main())
