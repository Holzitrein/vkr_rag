from __future__ import annotations

import os
import tempfile

# Always run tests in DRY_RUN mode with a tmp sink to avoid touching real Telegram.
os.environ.setdefault("TELEGRAM_DRY_RUN", "1")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")
os.environ.setdefault("TELEGRAM_CHAT_ID", "test-chat")
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/none")

# Override the default DRY_RUN path to a per-test tmp file.
_tmpdir = tempfile.mkdtemp(prefix="telegram-test-")
os.environ.setdefault("DRY_RUN_PATH", os.path.join(_tmpdir, "sent.json"))
