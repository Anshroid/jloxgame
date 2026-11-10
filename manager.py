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
            gctx = self._ctx_cls.load(file)
        except Exception:
            self.logger.warning(f"invalid file in save folder (game not loaded): {file}")
            traceback.print_exc()
            return
        
        self.games[gctx.game_id] = gctx
        gctx.file = file
        
        if self.bot: self.loop.create_task(self.bot.load_hook(gctx))

        self.logger.info(f"loaded game {gctx.game_id}")
    
    def create(self) -> GameType:
        gctx = self._ctx_cls()
        self.games[gctx.game_id] = gctx
        
        if self.save_dir:
            gctx.file = self.save_dir / f"{gctx.game_id}.json"
            
        return gctx
    
    def delete(self, game: GameType):
        if self.bot: self.loop.create_task(self.bot.delete_hook(game))
            
        del self.games[game.game_id]
        if game.file is not None and self.save_dir is not None and game.file.exists():
            game.file.move(self.save_dir / "archive" / game.file.name)
        
    
    def get_backups(self) -> list[pathlib.Path]:
        if self.save_dir:
            return [gctx.file for gctx in self.games.values() if gctx.file]
        else:
            return []
    
    async def scheduler(self) -> None:
        self.logger.info(f"starting event scheduler")
        
        t = 0
        while True:
            do_save = t >= 60
            for gctx in self.games.values():
                try:
                    gctx.schedule_tick() # TODO: exception handling
                except:
                    self.logger.error("scheduled event threw exception")
                
                if do_save:
                    gctx.save()
            
            t = (not do_save) * (t+1)
            await asyncio.sleep(1)
    
    def save_all(self):
        for gctx in self.games.values():
                gctx.save()
    
    def run(self):            
        try:
            task = self.loop.create_task(self.scheduler())
            if self.bot: task = asyncio.gather(task, self.loop.create_task(self.bot.run_hook()))
            
            self.loop.run_until_complete(task)
        
        except:
            self.logger.info("shutting down")
            
            if self.bot: self.loop.run_until_complete(self.bot.close())
            
            for gctx in self.games.values(): gctx.save()
            
        finally:
            self.loop.close()