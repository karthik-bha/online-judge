import os
import time

children: list[int] = []
for _ in range(200):
    pid = os.fork()
    if pid == 0:
        time.sleep(0.5)
        os._exit(0)
    children.append(pid)

for pid in children:
    os.waitpid(pid, 0)
