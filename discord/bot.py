import logging, asyncio, os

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
    from ..manager import GameManager
    from ..state import Game, Team

from .command_patch import GameCommand, GameCommandGroup
from .referee_view import RefereeView, event_embed

class Bot[GameType: Game](discord.Bot):
    def __init__(self, token: str, joinable: bool=True, member_hostable: bool=True, backup_channel_id: int | None = None, *args: Any, **options: Any):
        super().__init__(*args, **options) # pyright: ignore[reportUnknownMemberType]
        
        self.manager: GameManager[GameType]
        self.thread_map: dict[int, UUID] = {}

        async def configurator(_): return self.manager._ctx_cls() # pyright: ignore[reportPrivateUsage]
        self.__configurator: AsyncCallable[[ApplicationContext], GameType] = configurator
        
        self.token = token
            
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
    
    def configurator(self, func: AsyncCallable[[ApplicationContext], GameType]):
        self.__configurator = func
        return func
                
    async def load_hook(self, game: GameType) -> None:
        await self.wait_until_ready()
        
        if game.discord.data is None:
            self.logger.warning(f"could not find discord data for game {game.game_id}")
            return
        
        game.discord._thread = await self.get_or_fetch(Thread, game.discord.data["thread_id"]) # pyright: ignore[reportPrivateUsage]

        if game.discord._thread is None: # pyright: ignore[reportPrivateUsage]
            self.logger.warning(f"could not find thread {game.discord.data["thread_id"]} for game: {game.game_id}")
            return
        
        async def load_team(team: Team) -> bool:
            if team.discord.data is None:
                self.logger.warning(f"could not find discord data for team {team.team_id} in game {game.game_id}")
                return False
            
            team.discord._role = await game.discord.thread.guild.get_or_fetch(Role, team.discord.data["role_id"]) # pyright: ignore[reportPrivateUsage]
            if team.discord._role is None: # pyright: ignore[reportPrivateUsage]
                self.logger.warning(f"could not find role {team.discord.data["role_id"]} for team {team.team_id} in game {game.game_id}")
                return False
            
            team.discord._thread = await game.discord.thread.guild.get_or_fetch(Thread, team.discord.data["thread_id"]) # pyright: ignore[reportPrivateUsage]
            if team.discord._thread is None: # pyright: ignore[reportPrivateUsage]
                self.logger.warning(f"could not find thread {team.discord.data["thread_id"]} for team {team.team_id} in game {game.game_id}")
                return False
            
            return True
        
        if not all(await asyncio.gather(*[load_team(team) for team in game.teams])):
            game.discord._thread = None # pyright: ignore[reportPrivateUsage]
            return
                
        self.thread_map[game.discord.thread.id] = game.game_id
        self.thread_map.update({team.discord.thread.id: game.game_id for team in game.teams if team.discord.thread})
        self.logger.info(f"linked discord for loaded game {game.game_id}")
    
    async def create_hook(self, channel: TextChannel, name: str, game: GameType) -> None:        
        async def create_team(team: Team):
            team.discord._thread = await channel.create_thread(name=team.name, type=discord.ChannelType.private_thread) # pyright: ignore[reportPrivateUsage]
            team.discord._role = await channel.guild.create_role(name=team.name, color=team.colour) # pyright: ignore[reportPrivateUsage]
            
        game.discord._thread = await channel.create_thread(name=name, type=discord.ChannelType.public_thread) # pyright: ignore[reportPrivateUsage]

        await asyncio.gather(*[create_team(team) for team in game.teams])
        
        self.thread_map[game.discord.thread.id] = game.game_id
        self.thread_map.update({team.discord.thread.id: game.game_id for team in game.teams if team.discord.thread})
        self.logger.info(f"linked discord for created game {game.game_id}")
        
    async def delete_hook(self, game: GameType):
        for team in game.teams:
            del self.thread_map[team.discord.thread.id]
        del self.thread_map[game.discord.thread.id]
            
        await asyncio.gather(*[team.discord.role.delete() for team in game.teams if team.discord.role])
        # await asyncio.gather(*[obj.discord.thread.delete() for obj in game.teams + (game,) if obj.discord.thread])
        
        
    def command[**Ts](self, **kwargs: Any):
        def decorator(func: AsyncCallable[Concatenate[ApplicationContext, Ts], None]): # pyright: ignore[reportUnknownParameterType]
            return cast(ApplicationCommand[Any, Ts, None], self.application_command(**kwargs)(func))
        return decorator
    
    def game_command[**Ts](self, **kwargs: Any):
        def decorator(func: AsyncCallable[Concatenate[ApplicationContext, GameType, Ts], None]): # pyright: ignore[reportUnknownParameterType]
            return self.application_command(cls=GameCommand[GameType], getGameCtx=self.get_game, **kwargs)(func)
        return decorator

    def create_group(self, name: str, description: str | None = None, guild_ids: list[int] | None = None, **kwargs: Any) -> GameCommandGroup[GameType]:
        description = description or "No description provided."
        group = GameCommandGroup[GameType](self.get_game, name, description, guild_ids, **kwargs)
        self.add_application_command(group) # pyright: ignore[reportUnknownMemberType]
        return group
    
    def get_game(self, context: int | ApplicationContext | AutocompleteContext | None) -> GameType | None:
        channel_id = -1
        match context:
            case int():
                channel_id = context
            case ApplicationContext():
                channel_id = context.channel_id
            case AutocompleteContext():
                channel_id = context.interaction.channel_id
            case None:
                pass
        
        if channel_id == None:
            return None

        game_id = self.thread_map.get(channel_id, None)
        return self.manager.games.get(game_id, None) if game_id is not None else None
        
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
        if game:
            self.manager.register(game)
            await self.create_hook(channel, name, game)
            
            game.save()

            await game.discord.thread.add_user(ctx.user)
            await game.discord.thread.send(f"Created a game in this thread!")
        
            if not ctx.response.is_done():
                await ctx.respond("Game successfully created!", ephemeral=True)
        
        else:
            if not ctx.response.is_done():
                await ctx.respond("Game not created!", ephemeral=True)
    
    async def team_autocomplete(self, ctx: AutocompleteContext):
        bot = cast(Bot[GameType], ctx.bot)
        game = bot.get_game(ctx)
        return [] if game is None else [OptionChoice(team.name, team.team_id) for team in game.teams]
    
    @option("team", autocomplete=team_autocomplete, parameter_name="team_id")
    async def join(self, ctx: ApplicationContext, game: GameType, team_id: int):
        """Join a team in this thread's game."""

        if game.discord.get_team(ctx.user) is not None:
            await ctx.respond("You are already in a team!", ephemeral=True)
            return

        team = game.get_team(team_id)

        if team is None:
            await ctx.respond("Team not found!", ephemeral=True)
            return

        assert isinstance(ctx.user, Member)
        await ctx.user.add_roles(team.discord.role)
        await team.discord.thread.add_user(ctx.user)
        await game.discord.thread.add_user(ctx.user)
        await ctx.respond("Successfully added you to that team!", ephemeral=True)
    
    @default_permissions(manage_roles=True) # pyright: ignore[reportUntypedFunctionDecorator]
    @option("team", autocomplete=team_autocomplete, parameter_name="team_id")
    async def assign(self, ctx: ApplicationContext, game: GameType, user: Member, team_id: int):
        """Assign a player to a team in this thread's game."""
        
        if game.discord.get_team(user) is not None:
            await ctx.respond("That player is already in a team!", ephemeral=True)
            return

        team = game.get_team(int(team_id))

        if team is None:
            await ctx.respond("Team not found!", ephemeral=True)
            return
        
        assert isinstance(ctx.user, Member)
        await ctx.user.add_roles(team.discord.role)
        await team.discord.thread.add_user(ctx.user)
        await game.discord.thread.add_user(ctx.user)
        await ctx.respond("Successfully assigned that player to that team!", ephemeral=True)
    
    async def leave(self, ctx: ApplicationContext, game: GameType):
        """Leave your team in this thread's game."""
        
        assert isinstance(ctx.user, discord.Member)

        team = game.discord.get_team(ctx.user)
        if team is None:
            await ctx.respond("You are not in a team!", ephemeral=True)
            return

        assert isinstance(ctx.user, Member)
        await ctx.user.remove_roles(team.discord.role)
        await game.discord.thread.remove_user(ctx.user)
        await ctx.respond("Successfully removed you from your team!", ephemeral=True)
    
    @default_permissions(manage_roles=True) # pyright: ignore[reportUntypedFunctionDecorator]
    async def reload(self, ctx: ApplicationContext, game: GameType):
        """Reload this thread's game from its save file."""
        
        if game.file:
            game.save()
            self.manager.load_game(game.file)
            await ctx.respond("Successfully reloaded game!")
        else:
            await ctx.respond("Could not reload game!")

    async def clean(self, ctx: ApplicationContext, game: GameType):
        """Clean up and stop tracking this thread's game."""
        
        self.manager.delete(game)
        
        await ctx.respond("Game thread successfully cleaned and unlinked!", ephemeral=True)
    
    async def view(self, ctx: ApplicationContext, game: GameType):
        """Open the referee's Event Log view."""
        
        if len(game.event_log) == 0:
            await ctx.respond("There are no events to view!", ephemeral=True)
            return
        
        i = len(game.event_log) - 1
        while game.event_log[i]["type"] == "__reload__":
            i -= 1
        await ctx.respond(view=RefereeView(game, self, i), embed=event_embed(game, i), ephemeral=True)

    async def run_hook(self) -> None:
        await self.start(self.token)
    
    async def exit_hook(self) -> None:
        await self.close()