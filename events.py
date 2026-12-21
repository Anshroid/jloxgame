import logging, asyncio

from types import GenericAlias
from typing import TYPE_CHECKING, Callable, Concatenate, NotRequired, TypedDict, cast, get_args, get_origin, overload
from inspect import Parameter, Signature, signature, iscoroutinefunction


from .abc import AsyncCallable, Serializable
if TYPE_CHECKING:
    from .discord.context import GameModel
    from .state import Game

type EventFunc[GameType: Game, **Params, ReturnType] = Callable[Concatenate[GameType, Params], ReturnType] 
type CallbackWithReturnedVal[GameType: Game, **Params, ReturnType] = AsyncCallable[Concatenate[GameType, GameModel[GameType], ReturnType, Params], None]
type CallbackWithoutReturnedVal[GameType: Game, **Params] = AsyncCallable[Concatenate[GameType, GameModel[GameType], Params], None]

def _serializable(_type: type) -> bool:
    if _type in (str, int, float, bool):
        return True

    if isinstance(_type, GenericAlias):
        typeargs = get_args(_type)
        if get_origin(_type) in (list, tuple):
            return _serializable(typeargs[0])
        elif _type.__origin__ == dict:
            return typeargs[0] == str and _serializable(typeargs[1])

    return False

class EventInstance(TypedDict):
    type: str
    time: int
    args: list[Serializable]
    kwargs: dict[str, Serializable]
    disabled: NotRequired[bool]

class Event[GameType: Game, **Params, ReturnType]:
    def __init__(
        self, 
        func: EventFunc[GameType, Params, ReturnType], 
    ):
        self.func = func
        self.no_return_callbacks: list[CallbackWithoutReturnedVal[GameType, Params]] = []
        self.return_callbacks: list[CallbackWithReturnedVal[GameType, Params, ReturnType]] = []
        self.num_args = len(signature(func).parameters.keys())
    
    @overload
    def callback(self, func: CallbackWithoutReturnedVal[GameType, Params]) -> CallbackWithoutReturnedVal[GameType, Params]: ...
    @overload
    def callback(self, func: CallbackWithReturnedVal[GameType, Params, ReturnType]) -> CallbackWithReturnedVal[GameType, Params, ReturnType]: ...
    
    def callback(self, func: CallbackWithoutReturnedVal[GameType, Params] | CallbackWithReturnedVal[GameType, Params, ReturnType]):
        if len(signature(func).parameters.keys()) == self.num_args:
            self.no_return_callbacks.append(func) # pyright: ignore[reportArgumentType]
        else:
            self.return_callbacks.append(func) # pyright: ignore[reportArgumentType]
            
        return func
    
    @overload
    def __get__(self, game: GameType, _=None) -> BoundEvent[GameType, Params, ReturnType]: ...
    @overload
    def __get__(self, game: None, _=None) -> Event[GameType, Params, ReturnType]: ...
    def __get__(self, game: GameType | None, _=None) -> Event[GameType, Params, ReturnType] | BoundEvent[GameType, Params, ReturnType]:
        if game is None: return self
        return BoundEvent(self, game)

    def event_type(self): return self.func.__name__

    def __repr__(self) -> str: return f"<jloxgame.state.Event object of type {self.event_type()}>"

class BoundEvent[GameType: Game, **Params, ReturnType]:
    def __init__(self, event: Event[GameType, Params, ReturnType], game: GameType) -> None:
        self.event = event
        self.game = game
        
        self.scheduled: bool = False
        self.do_callback: bool = True
    
    def event_type(self): return self.event.event_type()

    def get_instance(self, time: int, *args: Params.args, **kwargs: Params.kwargs) -> EventInstance:
        return EventInstance(
            type=self.event_type(), 
            time=time, 
            args=cast(list[Serializable], args), 
            kwargs=cast(dict[str, Serializable], kwargs)
        )
    
    def call_without_side_effects(self, /, *args: Params.args, **kwargs: Params.kwargs) -> ReturnType:
        game = self.game
        
        game.logger.info(f"processing event {self.event_type()}")
        
        game._Game__in_event = True  # pyright: ignore[reportAttributeAccessIssue]
        ret = self.event.func(game, *args, **kwargs)
        game._Game__in_event = False # pyright: ignore[reportAttributeAccessIssue]
        
        return ret
    
    def __call__(self, *args: Params.args, **kwargs: Params.kwargs) -> ReturnType:
        game = self.game
        
        ret = self.call_without_side_effects(*args, **kwargs)
        
        inst = self.get_instance(game.game_time_now(), *args, **kwargs)
        game.event_log.append(inst)

        if game.bot is not None:
            try:
                asyncio.get_event_loop()
                for callback in self.event.return_callbacks:
                    asyncio.create_task(callback(game, game.bot.model_map[game.game_id], ret, *args, **kwargs))
                    
                for callback in self.event.no_return_callbacks:
                    asyncio.create_task(callback(game, game.bot.model_map[game.game_id], *args, **kwargs))
                    
            except RuntimeError:
                game.logger.warning("Unable to run callback, no event loop is running!")
            
        return ret
                
    def __repr__(self) -> str: return f"<jloxgame.state.BoundEvent object on context {self.game} of type {self.event_type()}>"

def event[GameType: Game, **Params, ReturnType](func: EventFunc[GameType, Params, ReturnType]) -> Event[GameType, Params, ReturnType]:
    if iscoroutinefunction(func):
        raise ValueError(f"Invalid function {func} marked as event: function may not be async!")

    sig = signature(func, eval_str=True)

    if sig.return_annotation == Signature.empty:
        raise ValueError(f"Invalid function {func} marked as event: return type must be annotated!")

    for name, param in sig.parameters.items():
        if name == "self": continue

        if param.annotation == Parameter.empty:
            raise ValueError(f"Invalid function {func} marked as event: parameter {name} type must be annotated!")

        if not _serializable(param.annotation):
            raise ValueError(f"Invalid function {func} marked as event: parameter {name} of type {param.annotation} is not serializable!")

    logging.getLogger("jloxgame").info(f"registered event {func.__name__}")

    return Event(func)