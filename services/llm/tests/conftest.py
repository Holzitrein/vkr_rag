from __future__ import annotations

import os
import pathlib

# Point the service at the repo-root /prompts directory so tests don't depend
# on the docker-mount path. Resolve from this file's location.
_HERE = pathlib.Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[3]
os.environ.setdefault("PROMPTS_DIR", str(_REPO_ROOT / "prompts"))
os.environ.setdefault("OPENAI_STUB_MODE", "1")
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/none")
os.environ.setdefault("PROMPT_VERSION", "v1")
