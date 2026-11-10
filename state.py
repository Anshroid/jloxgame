from copy import copy
import logging, pathlib, json, time, random

from abc import ABC
from typing import TYPE_CHECKING, Any, Self, TypedDict
from uuid import UUID, uuid4

from .abc import Serializable
from .events import BoundEvent, EventInstance, event

if TYPE_CHECKING:
    from discord import Member, Role, Thread, User

class Team:
    def __init__(self, name: str, colour: int) -> None:
        self.name = name
        self.colour = colour
        
        self.team_id: int = -1
        self.discord = DiscordTeam(self)
    
    def __hash__(self) -> int:
        assert self.team_id != -1
        return hash(self.team_id)
    
    def __repr__(self) -> str:
        return self.name

DiscordDict = TypedDict("DiscordDict", {"game": dict[str, Serializable] | None, "team": list[dict[str, Serializable] | None]})
SaveFile = TypedDict("SaveFile", {"init_time": int, "last_update": int, "discord": DiscordDict, "event_log": list[EventInstance]})
class Game(ABC):    
    def __init__(self) -> None:
        super().__init__()
        
        self.file: pathlib.Path | None = None
        self.__game_id: UUID = uuid4()
        
        self.__paused = True
        self.__loading = False
        self.in_event = False

        self.__logger = logging.LoggerAdapter(logging.getLogger(f"jloxgame.game"), extra={"gameId": self.game_id})
        
        self.__init_time = time.time_ns() // 1000000
        self.__last_update = 0
        self.__pause_duration = 0

        self.__rng = random.Random(self.__init_time)
        
        self.event_log: list[EventInstance] = []
        self.__scheduled_events: list[EventInstance] = []
        self.__teams: tuple[Team, ...] = ()
        
        self.discord: DiscordGame = DiscordGame(self)
    
    @property
    def game_id(self): return self.__game_id
    @property
    def logger(self): return self.__logger
    @property
    def rng(self): return self.__rng

    @property
    def teams(self): return self.__teams
    @teams.setter
    def teams(self, teams: tuple[Team, ...]):
        if len(self.__teams) != 0:
            raise ValueError("Cannot change teams after game creation!")
        else:
            for i, team in enumerate(teams):
                team.team_id = i
            self.__teams = teams
            
    def get_team(self, team_id: int) -> Team | None:
        if not (0 <= team_id < len(self.teams)):
            return None
        return self.teams[team_id]
        
    def game_time_now(self) -> int:
        return self.__last_update if self.__paused or self.__loading else (time.time_ns() // 1000000) - self.__init_time - self.__pause_duration

    def schedule_event[**Params, ReturnType](self, h: int, m: int, s: int, event: BoundEvent[Self, Params, ReturnType], *args: Params.args, **kwargs: Params.kwargs) -> None:
        """Schedule an event to be added to the event log.
        The event will be scheduled to be added at most one second after the selected time.

        Args:
            event (Event): The event to be added.
            h (int): Number of hours in the future to schedule.
            m (int): Number of minutes in the future to schedule.
            s (int): Number of seconds in the future to schedule.
        """
        if not self.in_event: raise ValueError("Events may only be scheduled from inside events!")
        
        self.logger.info(f"scheduling event {event.event_type()}")
        inst = event.get_instance(self.game_time_now() + ((h*60 + m)*60 + s)*1000, *args, **kwargs)
        self.__scheduled_events.append(inst)
        self.__scheduled_events.sort(key=lambda e: e["time"]) # O(nlogn) insert :skull:
        # technically a min-heap would be optimal, but who cares, right?
    
    def schedule_tick(self) -> None:
        if self.__paused or self.__loading: return
        if len(self.__scheduled_events) > 0:
            while len(self.__scheduled_events) > 0 and self.game_time_now() > self.__scheduled_events[0]["time"]:
                inst = self.__scheduled_events.pop(0)
                self.logger.info(f"applying scheduled event {inst["type"]}")
                bound_event: BoundEvent[Self, Any, Any] = getattr(self, inst["type"])
                bound_event.call_without_side_effects(*inst["args"], **inst["kwargs"])
                    
        self.__last_update = self.game_time_now()

    def save(self) -> None:
        if self.file is not None:
            self.logger.info(f"saving game")
            with open(self.file, "w") as f:
                data: SaveFile = {
                    "init_time": self.__init_time,
                    "last_update": self.__last_update,
                    "discord": {
                        "game": self.discord.to_dict(),
                        "team": [team.discord.to_dict() for team in self.teams] # pyright: ignore[reportPrivateUsage]
                    },
                    "event_log": self.event_log,
                }
                if len(data["event_log"]) > 0 and data["event_log"][-1]["type"] == "__reload__":
                    data["event_log"].pop()
                json.dump(data, f, indent=4)
    
    @classmethod
    def load(cls, file: pathlib.Path) -> Self:
        with open(file, "r") as f:
            data: SaveFile = json.load(f)
            
            game = cls()
            game.__game_id = UUID(file.stem)
            
            game.__init_time = data["init_time"]
            game.__loading = True

            game.__rng = random.Random(game.__init_time)
            
            game.event_log = data["event_log"]
            game.__scheduled_events = copy(game.event_log)
            game.__scheduled_events.sort(key=lambda e: e["time"])

            while len(game.__scheduled_events) > 0 and data["last_update"] >= game.__scheduled_events[0]["time"]:
                inst = game.__scheduled_events.pop(0)
                if inst.get("disabled", False):
                    game.logger.info(f"skipping disabled event {inst}")
                    continue
                
                game.__last_update = inst["time"]
                bound_event: BoundEvent[Self, Any, Any] = getattr(game, inst["type"])
                bound_event.call_without_side_effects(*inst["args"], **inst["kwargs"])
            
            game.__loading = False
            
            paused_time = game.game_time_now() - data["last_update"]
            if paused_time > 0: game.__reload__(paused_time)
            
            game.discord.data = data["discord"]["game"]
            for team, team_data in zip(game.teams, data["discord"]["team"]):
                team.discord.data = team_data
            
            return game

    @event
    def __reload__(self, pause_duration: int) -> None:
        self.__pause_duration += pause_duration

    def unpause(self) -> None:
        self.__paused = False
        self.__pause_duration += self.game_time_now() - self.__last_update

# DISCORD
class DiscordTeam:
    def __init__(self, parent: Team) -> None:
        self.parent = parent
        
        self.data: dict[str, Any] | None = {}
        
        self._role: Role | None = None
        self._thread: Thread | None = None
        
    @property
    def role(self) -> Role:
        if self._role is None:
            raise RuntimeError("This game has not been connected to Discord!")
        return self._role
    
    @property
    def thread(self) -> Thread:
        if self._thread is None:
            raise RuntimeError("This game has not been connected to Discord!")
        return self._thread
    
    def to_dict(self) -> dict[str, Serializable] | None:
        return {"thread_id": self.thread.id, "role_id": self.role.id} if self._thread is not None and self._role is not None else None

class DiscordGame:
    def __init__(self, parent: Game) -> None:
        self.parent = parent
        
        self.data: dict[str, Any] | None = {}
        
        self._thread: Thread | None = None
    
    @property
    def thread(self) -> Thread:
        if self._thread is None:
            raise RuntimeError("This game has not been connected to Discord!")
        return self._thread
    
    def get_team(self, user: Member | User | None):
        assert isinstance(user, Member)
        teams = [team for team in self.parent.teams if team.discord.role in user.roles]

        return teams[0] if len(teams) == 1 else None        
    
    def to_dict(self) -> dict[str, Serializable] | None:
        return {"thread_id": self.thread.id} if self._thread is not None else None