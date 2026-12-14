import os
import sys

sys.path.insert(0, os.environ["PYMOL_CTL_SCRIPTS"])

import pymol
from pymol_server import run_window

run_window(pymol.cmd)
