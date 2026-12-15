"""Shared fixtures for tests run from the project root."""
import os
from unittest.mock import patch


def isolated_git():
    """Keep inherited worktrees, index paths, hooks and config out of temporary repositories."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_CEILING_DIRECTORIES=os.path.dirname(os.getcwd()))
    return patch.dict(os.environ, env, clear=True)
