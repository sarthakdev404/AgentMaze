"""AgentMaze: trap AI attackers in endless puzzles with fake rewards."""
from .asgi import AgentMaze
from .config import Config
from .wsgi import AgentMazeWSGI

__all__ = ["AgentMaze", "AgentMazeWSGI", "Config"]
__version__ = "0.1.0"
