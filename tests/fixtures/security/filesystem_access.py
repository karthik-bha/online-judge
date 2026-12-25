from pathlib import Path

Path("/pwned.txt").write_text("should fail")
