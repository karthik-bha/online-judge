chunk = b"0" * (1024 * 1024)
with open("/tmp/fill.bin", "wb") as f:
    for _ in range(128):
        f.write(chunk)
        f.flush()
