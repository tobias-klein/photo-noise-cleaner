"""Configure the worker inside a newly launched Flatpak sandbox."""

import os
import sys

from flatpak_runtime import configure_worker_environment


env = os.environ.copy()
note = configure_worker_environment(env)
if note:
    print("NIND_WORKER_NOTE " + note, flush=True)
os.execve(sys.executable, [sys.executable, "-u", *sys.argv[1:]], env)
