from copy import copy
import logging, pathlib, json, time, random

from abc import ABC
from typing import TYPE_CHECKING, Any, Self, TypedDict
from uuid import UUID, uuid4

from .events import BoundEvent, EventInstance

if TYPE_CHECKING:
    from discord import Member, Role, Thread, User

class Team:
    def __init__(self, name: str, colour: int) -> None:
        self.name = name
        self.colour = colour
        
        self.team_id: int = -1
        self.discord = DiscordTeam(self)
    
    def __repr__(self) -> str:
        return self.name

DiscordGameData = TypedDict("DiscordGameData", {"thread_id": int})
DiscordTeamData = TypedDict("DiscordTeamData", {"thread_id": int, "role_id": int})
DiscordDict = TypedDict("DiscordDict", {"game": DiscordGameData | None, "team": list[DiscordTeamData | None]})
SaveFile = TypedDict("SaveFile", {"init_time": int, "game_time": int, "discord": DiscordDict, "event_log": list[EventInstance]})
class Game(ABC):
    def __init__(self) -> None:
        super().__init__()
        
        self.file: pathlib.Path | None = None
        self.__game_id: UUID = uuid4()
        
        self.__paused = True
        self.__in_event = False

        self.__logger = logging.LoggerAdapter(logging.getLogger(f"jloxgame.game"), extra={"gameId": self.game_id})
        
        self.__init_time = time.time_ns() // 1000000
        self.__game_time = 0
        self.__time_offset = 0

        self.__rng = random.Random(self.__init_time)
        
        self.__event_log: list[EventInstance] = []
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
    def event_log(self): return self.__event_log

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
    
    @property
    def paused(self): return self.__paused
    @paused.setter
    def paused(self, now_paused: bool):
        if not now_paused:
            self.__time_offset += self.game_time_now() - self.__game_time
        self.__paused = now_paused
            
    def get_team(self, team_id: int) -> Team | None:
        if not (0 <= team_id < len(self.teams)):
            return None
        return self.teams[team_id]
        
    def game_time_now(self) -> int:
        return self.__game_time if self.paused else (time.time_ns() // 1000000) - self.__init_time - self.__time_offset

    def schedule_event[**Params, ReturnType](self, h: int, m: int, s: int, event: BoundEvent[Self, Params, ReturnType], *args: Params.args, **kwargs: Params.kwargs) -> None:
        """Schedule an event to be added to the event log.
        The event will be scheduled to be added at most one second after the selected time.

        Args:
            event (Event): The event to be added.
            h (int): Number of hours in the future to schedule.
            m (int): Number of minutes in the future to schedule.
            s (int): Number of seconds in the future to schedule.
        """
        if not self.__in_event: raise ValueError("Events may only be scheduled from inside events!")
        
        self.logger.info(f"scheduling event {event.event_type()}")
        inst = event.get_instance(self.game_time_now() + ((h*60 + m)*60 + s)*1000, *args, **kwargs)
        self.__scheduled_events.append(inst)
        self.__scheduled_events.sort(key=lambda e: e["time"]) # O(nlogn) insert :skull:
        # technically a min-heap would be optimal, but who cares, right?
    
    def schedule_tick(self) -> None:
        if self.paused: return
        if len(self.__scheduled_events) > 0:
            while len(self.__scheduled_events) > 0 and self.game_time_now() > self.__scheduled_events[0]["time"]:
                inst = self.__scheduled_events.pop(0)
                self.logger.info(f"applying scheduled event {inst["type"]}")
                bound_event: BoundEvent[Self, Any, Any] = getattr(self, inst["type"])
                bound_event.call_without_side_effects(*inst["args"], **inst["kwargs"])
                    
        self.__game_time = self.game_time_now()

    def save(self) -> None:
        if self.file is not None:
            self.logger.info(f"saving game")
            with open(self.file, "w") as f:
                data: SaveFile = {
                    "init_time": self.__init_time,
                    "game_time": self.__game_time,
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
            game.paused = True

            game.__rng = random.Random(game.__init_time)
            
            game.__event_log = data["event_log"]
            game.__scheduled_events = copy(game.event_log)
            game.__scheduled_events.sort(key=lambda e: e["time"])

            while len(game.__scheduled_events) > 0 and data["game_time"] >= game.__scheduled_events[0]["time"]:
                inst = game.__scheduled_events.pop(0)
                if inst.get("disabled", False):
                    game.logger.info(f"skipping disabled event {inst}")
                    continue
                
                game.__game_time = inst["time"]
                bound_event: BoundEvent[Self, Any, Any] = getattr(game, inst["type"])
                bound_event.call_without_side_effects(*inst["args"], **inst["kwargs"])
            
            game.__game_time = data["game_time"]
            game.paused = False
            
            game.discord.data = data["discord"]["game"]
            for team, team_data in zip(game.teams, data["discord"]["team"]):
                team.discord.data = team_data
            
            return game
        

# DISCORD
class DiscordTeam:
    def __init__(self, parent: Team) -> None:
        self.parent = parent
        
        self.data: DiscordTeamData | None = None
        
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
    
    def to_dict(self) -> DiscordTeamData | None:
        if self._thread is None or self._role is None:
            return self.data
        else:
            return {"thread_id": self.thread.id, "role_id": self.role.id}

class DiscordGame:
    def __init__(self, parent: Game) -> None:
        self.parent = parent
        
        self.data: DiscordGameData | None = None
        
        self._thread: Thread | None = None
    
    @property
    def thread(self) -> Thread:
        if self._thread is None:
            raise RuntimeError("This game has not been connected to Discord!")
        return self._thread
    
    def get_team(self, user: Member | User | None):
        if TYPE_CHECKING: assert isinstance(user, Member)
        teams = [team for team in self.parent.teams if team.discord.role in user.roles]

        return teams[0] if len(teams) == 1 else None
    
    def to_dict(self) -> DiscordGameData | None:
        if self._thread is None:
            return self.data
        else:
            return {"thread_id": self.thread.id}