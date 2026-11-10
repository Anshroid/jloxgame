__title__="jlib"
__name__="jlib"

__all__ = ['GameManager', 'Team', 'Game', 'event']

from .manager import GameManager
from .state import Game, Team
from .events import event