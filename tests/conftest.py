"""Isolate every test run: config/sessions live in a temp OWL_AGENT_HOME.

Must run before any owl_agent import (config module reads the env at import).
"""
import os
import tempfile

_HOME = tempfile.mkdtemp(prefix="owl-test-home-")
os.environ["OWL_AGENT_HOME"] = _HOME
