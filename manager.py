import asyncio, logging.config, os, pathlib, traceback

from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from .state import Game
    from .discord import Bot

class GameManager[GameType: Game]:
    def __init__(self, ctx_cls: type[GameType], save_dir: pathlib.Path | None = None, logging_enabled: bool=True) -> None:
        self._ctx_cls = ctx_cls
        self.games: dict[UUID, GameType] = {}
        self.bot: Bot[GameType] | None = None
        
        self.save_dir = save_dir
        
        if self.save_dir is not None:
            if not self.save_dir.exists():
                os.mkdir(self.save_dir)
            if not (self.save_dir / "archive").exists():
                os.mkdir(self.save_dir / "archive")
    
        if logging_enabled:
            logging.config.fileConfig(pathlib.Path(__file__).parent / "logging.conf")
            
        self.logger = logging.getLogger("jloxgame")
        self.logger.setLevel(logging.DEBUG)
        
        try:
            self.loop = asyncio.get_event_loop()
        except:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
        
    def add(self, bot: Bot[GameType]):
        self.bot = bot
        bot.manager = self
                
    def load_all_games(self, dir: pathlib.Path | None = None):
        load_dir = dir or self.save_dir
        if load_dir is not None:
            for file in load_dir.iterdir():
                if file.suffix == ".json":
                    self.load_game(file)
    
    def load_game(self, file: pathlib.Path):
        try:
            game = self._ctx_cls.load(file)
        except Exception:
            self.logger.warning(f"invalid file in save folder (game not loaded): {file}")
            traceback.print_exc()
            return
        
        self.games[game.game_id] = game
        game.file = file
        
        if self.bot: self.loop.create_task(self.bot.load_hook(game))

        self.logger.info(f"loaded game {game.game_id}")
    
    def create(self) -> GameType:
        game = self._ctx_cls()
        self.games[game.game_id] = game
        
        if self.save_dir:
            game.file = self.save_dir / f"{game.game_id}.json"
            
        return game
    
    def delete(self, game: GameType):
        if self.bot: self.loop.create_task(self.bot.delete_hook(game))
            
        del self.games[game.game_id]
        if game.file is not None and self.save_dir is not None and game.file.exists():
            game.file.move(self.save_dir / "archive" / game.file.name)
        
    
    def get_backups(self) -> list[pathlib.Path]:
        if self.save_dir:
            return [game.file for game in self.games.values() if game.file]
        else:
            return []
    
    async def scheduler(self) -> None:
        self.logger.info(f"starting event scheduler")
        
        t = 0
        while True:
            do_save = t >= 60
            for game in self.games.values():
                try:
                    game.schedule_tick() # TODO: exception handling
                except:
                    self.logger.error("scheduled event threw exception")
                
                if do_save:
                    game.save()
            
            t = (not do_save) * (t+1)
            await asyncio.sleep(1)
    
    def save_all(self):
        for game in self.games.values():
                game.save()
    
    def run(self):            
        try:
            task = self.loop.create_task(self.scheduler())
            if self.bot: task = asyncio.gather(task, self.loop.create_task(self.bot.run_hook()))
            
            self.loop.run_until_complete(task)
        
        except:
            self.logger.info("shutting down")
            
            if self.bot: self.loop.run_until_complete(self.bot.close())
            
            for game in self.games.values(): game.save()
            
        finally:
            self.loop.close()