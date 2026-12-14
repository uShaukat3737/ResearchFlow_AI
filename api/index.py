"""Vercel Python function entrypoint. vercel.json rewrites every /api/* request here.

Local development: `.venv/bin/uvicorn api.index:app --reload --port 8000`
"""
import os
import sys

from dotenv import load_dotenv

# Make the project-root `app` package importable regardless of the runtime's working directory.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Local runs read .env; on Vercel the file is excluded and project env vars are used instead.
load_dotenv()

from app.server.api import create_api  # noqa: E402

app = create_api()
