import os
import sys
from pathlib import Path
import pytest

# Ensure backend directory is in path
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Use an isolated SQLite database and Qdrant path for automated test runs unless overridden
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_defectiq.db")
os.environ.setdefault("QDRANT_PATH", str(BACKEND_DIR / "storage" / "test_qdrant"))
os.environ["GEMINI_API_KEY"] = ""
