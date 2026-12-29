"""AgentMaze: an early alarm for AI attackers, with a fake system to keep them busy."""
from .asgi import AgentMaze
from .config import Config
from .wsgi import AgentMazeWSGI

__all__ = ["AgentMaze", "AgentMazeWSGI", "Config"]
__version__ = "1.3.0"
