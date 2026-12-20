"""Vercel Python function entrypoint. vercel.json rewrites every /api/* request here.

Local development: `.venv/bin/uvicorn api.index:app --reload --port 8000`
"""
import os
import sys

# Make the project-root `app` package importable regardless of the runtime's working directory.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.settings import load_environment, log_configuration_problems  # noqa: E402

# Local runs read .env; on Vercel the file is not deployed and the project's Environment
# Variables are used instead. Problems are logged once per cold start, values never.
load_environment()
log_configuration_problems()

from app.server.api import create_api  # noqa: E402

app = create_api()
