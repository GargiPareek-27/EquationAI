# backend/tests/conftest.py
import os

# llm_parser builds a Gemini client at import time; tests never call the API.
os.environ.setdefault("GEMINI_API_KEY", "dummy-key-for-tests")
