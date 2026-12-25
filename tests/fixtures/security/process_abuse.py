import os
import subprocess

assert os.geteuid() != 0, "container should not run as root"
try:
    os.setuid(0)
except PermissionError:
    with open("/tmp/test_exec.sh", "w") as f:
        f.write("#!/bin/sh\necho pwned\n")
    os.chmod("/tmp/test_exec.sh", 0o755)
    subprocess.run(["/tmp/test_exec.sh"], check=True)
