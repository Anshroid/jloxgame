from dataclasses import dataclass
from typing import Callable, Literal, TYPE_CHECKING

from discord import Role, Thread, Member, User

if TYPE_CHECKING:
    from ..state import Game

def request_thread(name: str) -> Thread:
    return name # pyright: ignore[reportReturnType]

def request_role(name: str, colour: int) -> Role:
    return (name, colour) # pyright: ignore[reportReturnType]

def request_team(name: str, colour: int) -> DTeam:
    return (name, colour) # pyright: ignore[reportReturnType]

@dataclass
class DTeam:
    id: int
    thread: Thread
    role: Role
    name: str
    colour: int

@dataclass
class GameModel[GameType: Game | None = None, TeamType = None]:
    threads: dict[str, Thread]
    roles: dict[str, Role]
    teams: list[DTeam]
    team_mapping_fn: Callable[[GameType, int], TeamType | None] = lambda g,i: None

    def get_user_team(self, user: Member | User | None):
        if TYPE_CHECKING: assert isinstance(user, Member)
        teams = [team for team in self.teams if team.role in user.roles]

        return teams[0] if len(teams) == 1 else None
    
    def get_team(self, id: int):
        return None if not 0 <= id < len(self.teams) else self.teams[id]

@dataclass
class GameContext[GameType: Game, TeamType = None]:
    model: GameModel[GameType, TeamType]
    game: GameType
    thread: Literal["game"] | tuple[Literal["team"], int]
    dteam: DTeam | None
    # team: TeamType | None