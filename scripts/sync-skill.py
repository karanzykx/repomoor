#!/usr/bin/env python3
"""Copy the CLI into the skill folder. Skills are installed as a folder on their own, so they
cannot reach back into src/. A test fails if the copy is stale."""
from pathlib import Path
import shutil

BASE = Path(__file__).resolve().parents[1]
TARGET = BASE / "skills" / "check-agent-instructions" / "scripts"
shutil.rmtree(TARGET, ignore_errors=True)
shutil.copytree(BASE / "src" / "repomoor", TARGET / "repomoor", ignore=shutil.ignore_patterns("__pycache__"))
(TARGET / "repomoor.py").write_text(
    '#!/usr/bin/env python3\n"""Bundled copy of RepoMoor, made by scripts/sync-skill.py. Edit src/repomoor instead."""\n'
    "from pathlib import Path\nimport sys\n\n"
    "if __name__ == \"__main__\":\n"
    "    sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
    "    from repomoor.cli import main\n"
    "    raise SystemExit(main())\n", encoding="utf-8", newline="\n")
print("synced", TARGET.relative_to(BASE))
