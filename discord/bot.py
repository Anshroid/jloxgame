import json
import logging, asyncio, os

from pathlib import Path
from uuid import UUID
from typing import TYPE_CHECKING
from typing import Concatenate, Any, cast

import discord
from discord import (
    ApplicationCommand, ApplicationContext, AutocompleteContext, File, Member, OptionChoice, Role, TextChannel, Thread, 
    default_permissions, option     # pyright: ignore[reportUnknownVariableType]
)


if TYPE_CHECKING:
    from ..abc import AsyncCallable
    from ..state import Game

from ..manager import GameManager
from .context import GameContext, GameModel, DTeam, request_team, request_thread
from .command_patch import GameCommand, GameCommandGroup
from .referee_view import RefereeView, event_embed

class Bot[GameType: Game](discord.Bot):
    def __init__(self, teams: list[tuple[str, int]], joinable: bool=True, member_hostable: bool=True, backup_channel_id: int | None = None, *args: Any, **options: Any):
        super().__init__(*args, **options) # pyright: ignore[reportUnknownMemberType]
        
        self.template_model = GameModel({"game": request_thread("Game")}, {}, [request_team(*t) for t in teams])

        self.manager: GameManager[GameType]
        self.model_map: dict[UUID, GameModel[GameType]] = {}
        self.thread_map: dict[int, UUID] = {}

        async def configurator(_): return self.manager._ctx_cls() # pyright: ignore[reportPrivateUsage]
        self.__configurator: AsyncCallable[[ApplicationContext], GameType | None] = configurator
        
        self.token = ""
            
        self.logger = logging.getLogger("jloxgame.discord")

        self.game_management_group = self.create_group("game", "Commands involving managing games.")
        discord.guild_only()(self.game_management_group.command()(self.create)) # pyright: ignore[reportUnknownMemberType]
        self.game_management_group.game_command()(self.clean)
        self.game_management_group.game_command()(self.reload)
        
        if joinable:
            self.game_command()(self.join)
            self.game_command()(self.leave)
        self.game_command()(self.assign)
        
        self.referee_group = self.create_group("referee", "Commands involving modifying game state in unrestricted ways.")
        self.referee_group.game_command()(self.view)

        if not member_hostable:
            discord.default_permissions(manage_roles=True)(self.game_management_group) # pyright: ignore[reportUnknownMemberType]
            discord.default_permissions(manage_roles=True)(self.referee_group) # pyright: ignore[reportUnknownMemberType]            
        
        if backup_channel_id is not None:
            asyncio.create_task(self.backup_poster(backup_channel_id))
    
    def configurator(self, func: AsyncCallable[[ApplicationContext], GameType | None]):
        self.__configurator = func
        return func
                
    async def load_hook(self, game: GameType) -> None:
        await self.wait_until_ready()

        assert game.file is not None
        file = game.file.with_name(game.file.name + ".discord")

        if not file.exists():
            self.logger.warning(f"could not find discord data for game {game.game_id}")
            return

        with open(file, "r") as f:
            data = json.load(f)
               
        if data is None:
            self.logger.warning(f"could not find discord data for game {game.game_id}")
            return
        
        thread = await self.get_or_fetch(Thread, data["threads"]["game"]) # pyright: ignore[reportPrivateUsage]

        if thread is None: # pyright: ignore[reportPrivateUsage]
            self.logger.warning(f"could not find thread {data["threads"]["game"]} for game: {game.game_id}")
            return
        
        dteams: list[DTeam] = []
        async def load_team(i: int) -> bool:
            if i >= len(data["teams"]):
                self.logger.warning(f"could not find discord data for team {i} in game {game.game_id}")
                return False
            
            team_role = await thread.guild.get_or_fetch(Role, data["teams"]["role"]) # pyright: ignore[reportPrivateUsage]
            if team_role is None: # pyright: ignore[reportPrivateUsage]
                self.logger.warning(f"could not find role {data["teams"]["role"]} for team {i} in game {game.game_id}")
                return False
            
            team_thread = await thread.guild.get_or_fetch(Thread, data["teams"]["thread"]) # pyright: ignore[reportPrivateUsage]
            if team_thread is None: # pyright: ignore[reportPrivateUsage]
                self.logger.warning(f"could not find thread {data["teams"]["thread"]} for team {i} in game {game.game_id}")
                return False

            dteams.append(DTeam(i, team_thread, team_role, self.template_model.teams[i].name, self.template_model.teams[i].colour))
            
            return True
        
        if not all(await asyncio.gather(*[load_team(i) for i in range(len(self.template_model.teams))])):
            return
        
        dteams.sort(key=lambda e: e.id)
        
        self.model_map[game.game_id] = GameModel({"game": thread}, {}, dteams)
        self.thread_map[thread.id] = game.game_id
        self.thread_map.update({dteam.thread.id: game.game_id for dteam in dteams})
        game.bot = self
        self.logger.info(f"linked discord for loaded game {game.game_id}")
    
    async def create_hook(self, channel: TextChannel, name: str, game: GameType) -> None:
        dteams: list[DTeam] = []
        async def create_team(i: int, name: str, colour: int):
            team_thread = await channel.create_thread(name=name, type=discord.ChannelType.private_thread) # pyright: ignore[reportPrivateUsage]
            team_role = await channel.guild.create_role(name=name, color=colour) # pyright: ignore[reportPrivateUsage]

            dteams.append(DTeam(i, team_thread, team_role, name, colour))

        thread = await channel.create_thread(name=name, type=discord.ChannelType.public_thread) # pyright: ignore[reportPrivateUsage]

        await asyncio.gather(*[create_team(i, *cast(tuple[str, int], t)) for i, t in enumerate(self.template_model.teams)])

        dteams.sort(key=lambda e: e.id)


        self.model_map[game.game_id] = GameModel({"game": thread}, {}, dteams)
        self.thread_map[thread.id] = game.game_id
        self.thread_map.update({team.thread.id: game.game_id for team in dteams})
        game.bot = self
        self.logger.info(f"linked discord for created game {game.game_id}")
        
    async def delete_hook(self, game: GameType):
        for team in self.model_map[game.game_id].teams:
            del self.thread_map[team.thread.id]
        del self.thread_map[self.model_map[game.game_id].threads["game"].id]
            
        await asyncio.gather(*[team.role.delete() for team in self.model_map[game.game_id].teams])
        # await asyncio.gather(*[obj.discord.thread.delete() for obj in game.teams + (game,) if obj.discord.thread])
        
        
    def command[**Ts](self, **kwargs: Any):
        def decorator(func: AsyncCallable[Concatenate[ApplicationContext, Ts], None]): # pyright: ignore[reportUnknownParameterType]
            return cast(ApplicationCommand[Any, Ts, None], self.application_command(**kwargs)(func))
        return decorator
    
    def game_command[**Ts](self, **kwargs: Any):
        def decorator(func: AsyncCallable[Concatenate[ApplicationContext, GameContext[GameType], Ts], None]): # pyright: ignore[reportUnknownParameterType]
            return self.application_command(cls=GameCommand[GameContext[GameType]], get_game_ctx=self.get_game_ctx, **kwargs)(func)
        return decorator

    def create_group(self, name: str, description: str | None = None, guild_ids: list[int] | None = None, **kwargs: Any) -> GameCommandGroup[GameContext[GameType]]:
        description = description or "No description provided."
        group = GameCommandGroup[GameContext[GameType]](self.get_game_ctx, name, description, guild_ids, **kwargs)
        self.add_application_command(group) # pyright: ignore[reportUnknownMemberType]
        return group
    
    def get_game_ctx(self, context: ApplicationContext | AutocompleteContext) -> GameContext[GameType] | None:
        channel_id = None
        user = None
        match context:
            case ApplicationContext():
                channel_id = context.channel_id
                user = context.user
            case AutocompleteContext():
                channel_id = context.interaction.channel_id
                user = context.interaction.user
        
        if channel_id is None or user is None:
            return None

        game_id = self.thread_map.get(channel_id, None)
        
        if game_id is None: return None
        game = self.manager.games.get(game_id, None)
        if game is None: return None
        model = self.model_map[game.game_id]

        dteam = model.get_user_team(user)

        if channel_id == model.threads["game"].id:
            return GameContext(model, game, "game", dteam)
        
        return GameContext(model, game, ("team", next(filter(lambda i: channel_id == i[0], enumerate(model.teams)))[0]), dteam)
        
    async def backup_poster(self, backup_channel_id: int) -> None:
        await self.wait_until_ready()
        
        channel = await self.get_or_fetch(TextChannel, backup_channel_id)

        if channel is None:
            self.logger.warning("could not find backups channel")
            return

        while True:
            self.logger.info("posting backup")
            
            self.manager.save_all()
            if self.manager.save_dir:
                await channel.send("new backups:", files=[File(self.manager.save_dir / fn) for fn in os.listdir(self.manager.save_dir) if os.path.isfile(self.manager.save_dir / fn)])
            await asyncio.sleep(120)

    # UNIVERSAL GAME COMMANDS
    
    async def create(self, ctx: ApplicationContext, name: str) -> None:
        """Create and set up a new game!"""
        
        if isinstance(ctx.channel, discord.Thread):
            await ctx.respond("Cannot create a game from a thread!", ephemeral=True)
            return
        
        assert isinstance(ctx.channel, TextChannel)
        channel = ctx.channel
        
        game = await self.__configurator(ctx)
        if game is not None:
            self.manager.register(game)
            await self.create_hook(channel, name, game)
            
            game.save()

            model = self.model_map[game.game_id]
            await model.threads["game"].add_user(ctx.user)
            await model.threads["game"].send(f"Created a game in this thread!")
        
            if not ctx.response.is_done():
                await ctx.respond("Game successfully created!", ephemeral=True)
        
        else:
            if not ctx.response.is_done():
                await ctx.respond("Game not created!", ephemeral=True)
    
    async def team_autocomplete(self, ctx: AutocompleteContext):
        bot = cast(Bot[GameType], ctx.bot)
        gctx = bot.get_game_ctx(ctx)
        return [] if gctx is None else [OptionChoice(team.name, i) for i, team in enumerate(gctx.model.teams)]
    
    @option("team", autocomplete=team_autocomplete, parameter_name="team_id")
    async def join(self, dctx: ApplicationContext, gctx: GameContext[GameType], team_id: int):
        """Join a team in this thread's game."""

        if gctx.dteam is not None:
            await dctx.respond("You are already in a team!", ephemeral=True)
            return

        iteam = gctx.model.get_team(team_id)

        if iteam == None:
            await dctx.respond("Team not found!", ephemeral=True)
            return

        assert isinstance(dctx.user, Member)
        await dctx.user.add_roles(iteam.role)
        await iteam.thread.add_user(dctx.user)
        await gctx.model.threads["game"].add_user(dctx.user)
        await dctx.respond("Successfully added you to that team!", ephemeral=True)
    
    @default_permissions(manage_roles=True) # pyright: ignore[reportUntypedFunctionDecorator]
    @option("team", autocomplete=team_autocomplete, parameter_name="team_id")
    async def assign(self, dctx: ApplicationContext, gctx: GameContext[GameType], user: Member, team_id: int):
        """Assign a player to a team in this thread's game."""

        if gctx.model.get_user_team(user) is not None:
            await dctx.respond("That player is already in a team!", ephemeral=True)
            return

        iteam = gctx.model.get_team(int(team_id))

        if iteam is None:
            await dctx.respond("Team not found!", ephemeral=True)
            return
        
        assert isinstance(dctx.user, Member)
        await dctx.user.add_roles(iteam.role)
        await iteam.thread.add_user(dctx.user)
        await gctx.model.threads["game"].add_user(dctx.user)
        await dctx.respond("Successfully assigned that player to that team!", ephemeral=True)
    
    async def leave(self, dctx: ApplicationContext, gctx: GameContext[GameType]):
        """Leave your team in this thread's game."""
        
        assert isinstance(dctx.user, discord.Member)

        if gctx.dteam is None:
            await dctx.respond("You are not in a team!", ephemeral=True)
            return

        assert isinstance(dctx.user, Member)
        await dctx.user.remove_roles(gctx.dteam.role)
        await gctx.model.threads["game"].remove_user(dctx.user)
        await dctx.respond("Successfully removed you from your team!", ephemeral=True)
    
    @default_permissions(manage_roles=True) # pyright: ignore[reportUntypedFunctionDecorator]
    async def reload(self, dctx: ApplicationContext, gctx: GameContext[GameType]):
        """Reload this thread's game from its save file."""
        
        game = gctx.game

        if game.file:
            game.save()
            self.manager.load_game(game.file)
            await dctx.respond("Successfully reloaded game!")
        else:
            await dctx.respond("Could not reload game!")

    async def clean(self, dctx: ApplicationContext, gctx: GameContext[GameType]):
        """Clean up and stop tracking this thread's game."""
        
        game = gctx.game

        self.manager.delete(game)
        
        await dctx.respond("Game thread successfully cleaned and unlinked!", ephemeral=True)
    
    async def view(self, dctx: ApplicationContext, gctx: GameContext[GameType]):
        """Open the referee's Event Log view."""
        
        game = gctx.game

        if len(game.event_log) == 0:
            await dctx.respond("There are no events to view!", ephemeral=True)
            return
        
        i = len(game.event_log) - 1
        while game.event_log[i]["type"] == "__reload__":
            i -= 1
        await dctx.respond(view=RefereeView(game, self, i), embed=event_embed(game, i), ephemeral=True)

    async def run_hook(self) -> None:
        await self.start(self.token)
    
    async def exit_hook(self) -> None:
        await self.close()
    
    def run(self, token: str, ctx_cls: type[GameType], save_dir: Path):
        manager = GameManager(ctx_cls, save_dir)
        manager.attach_bot(self, token)

        manager.load_all_games()
        manager.run()