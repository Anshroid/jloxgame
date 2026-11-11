import json

from inspect import Signature, signature
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from discord import ButtonStyle, Embed, InputTextStyle, Interaction, SelectOption
from discord.ui import Button, DesignerModal, View, Select, InputText, Label

if TYPE_CHECKING:
    from ..state import BoundEvent, Game
    from .bot import Bot

from ..state import EventInstance

def event_embed(game: Game, i: int) -> Embed:
    inst = game.event_log[i]
    embed = Embed()
    embed.title = f"Event {i}: `{inst["type"]}`"
    bound_event: BoundEvent[Game, Any, Any] = getattr(game, inst["type"])
    
    sig = signature(bound_event.event.func, eval_str=True)
    params = {k: v for k, v in sig.parameters.items() if k != "self"}
    if len(params) > 25:
        embed.description = json.dumps(inst, indent=4)
    else:
        for value, key in zip(inst["args"], params.keys()):
            embed.add_field(name=key, value=json.dumps(value))
        
        for key, value in inst["kwargs"].items():
            embed.add_field(name=key, value=json.dumps(value))
    
    embed.set_footer(text=f"Game time: {timedelta(seconds=inst["time"] // 1000)}")
    
    return embed

class RefereeView[GameType: Game](View):
    def __init__(self, game: GameType, bot: Bot[GameType], i: int):
        super().__init__(timeout=None)
        
        self.i = i
        self.game = game
        
        
        self.bot = bot
        
        self.left_btn = Button[Any](label="<", style=ButtonStyle.blurple)
        self.left_btn.callback = self.left
        
        self.edit_btn = Button[Any](label="Edit", emoji="✍️", style=ButtonStyle.gray)
        self.edit_btn.callback = self.edit
        
        self.toggle_btn = Button[Any](label="Disable", emoji="❎", style=ButtonStyle.red)
        self.toggle_btn.callback = self.toggle
        
        # self.add_btn = Button[Any](label="Add New After", emoji="➕", style=ButtonStyle.green)
        # self.add_btn.callback = self.add
        
        self.right_btn = Button[Any](label=">", style=ButtonStyle.blurple)
        self.right_btn.callback = self.right
        
        low = max(self.i-12, 0)
        self.jump_dropdown = Select(options=[
            SelectOption(label=f"{timedelta(seconds=inst["time"] // 1000)} - {inst["type"]}", value=str(j), default=j == self.i) 
            for inst, j in zip(self.game.event_log[low:self.i+13], range(low, self.i+13))
        ], placeholder="Jump to an event...")
        self.jump_dropdown.callback = self.jump
        
        self.add_item(self.left_btn)
        self.add_item(self.edit_btn)
        self.add_item(self.toggle_btn)
        # self.add_item(self.add_btn)
        self.add_item(self.right_btn)
        
        self.add_item(self.jump_dropdown)
        
    async def update(self):
        embed = event_embed(self.game, self.i)
        inst = self.game.event_log[self.i]
        
        self.left_btn.disabled = self.i == 0
        self.right_btn.disabled = self.i == len(self.game.event_log) - 1
        
        event_disabled = inst.get("disabled", False)
        self.toggle_btn.label = "Enable" if event_disabled else "Disable"
        self.toggle_btn.emoji = "☑️" if event_disabled else "❎"
        self.toggle_btn.style = ButtonStyle.green if event_disabled else ButtonStyle.red
        
        low = max(self.i-12, 0)
        self.jump_dropdown.options=[
            SelectOption(label=f"{timedelta(seconds=inst["time"] // 1000)} - {inst["type"]}", value=str(j), default=j == self.i) 
            for inst, j in zip(self.game.event_log[low:self.i+13], range(low, self.i+13))
        ]
        
        if self.parent: await self.parent.edit_original_response(embed=embed, view=self)
        
    async def left(self, interaction: Interaction):
        self.i -= 1
        while self.game.event_log[self.i]["type"] == "__reload__" and self.i > 0:
            self.i -= 1
        await self.update()
        await interaction.response.defer()
    
    async def edit(self, interaction: Interaction):
        bound_event: BoundEvent[GameType, Any, Any] = getattr(self.game, self.game.event_log[self.i]["type"])
        sig = signature(bound_event.event.func, eval_str=True)
        modal = EditEventModal(self.game.event_log[self.i], sig)
        await interaction.response.send_modal(modal)
        
        if await modal.wait():
            if modal.overall_input is not None:
                try:
                    assert modal.overall_input.value is not None
                    inst = json.loads(modal.overall_input.value)
                    self.game.event_log[self.i] = inst
                
                except Exception:
                    await interaction.respond("Something went wrong - could not edit event!", ephemeral=True)
                    return
            
            else:
                try:
                    assert modal.kwargs is not None
                    assert modal.kwargs.value is not None
                    
                    args = [json.loads(input.value) for input in modal.param_inputs if input.value is not None]
                    kwargs = json.loads(modal.kwargs.value)
                    self.game.event_log[self.i]["args"] = args
                    self.game.event_log[self.i]["kwargs"] = kwargs
                    
                except Exception:
                    await interaction.respond("Something went wrong - could not edit event!", ephemeral=True)
                    return
        
        self.game.save()
        assert self.game.file
        new_game = self.bot.manager.load_game(self.game.file)
        if new_game is not None:
            self.bot.manager.games[self.game.game_id] = new_game
            self.game = new_game
        
        await self.update()
    
    async def toggle(self, interaction: Interaction):
        await interaction.response.defer()
        self.game.event_log[self.i]["disabled"] = not self.game.event_log[self.i].get("disabled", False)
        
        self.game.save()
        assert self.game.file
        new_game = self.bot.manager.load_game(self.game.file)
        if new_game is not None:
            self.bot.manager.games[self.game.game_id] = new_game
            self.game = new_game

        await self.update()
        
    async def add(self, interaction: Interaction):
        await interaction.response.defer()
        await self.update()        
    
    async def right(self, interaction: Interaction):
        self.i += 1
        while self.game.event_log[self.i]["type"] == "__reload__" and self.i < len(self.game.event_log) - 1:
            self.i += 1
        await self.update()
        await interaction.response.defer()
    
    async def jump(self, interaction: Interaction):
        assert self.jump_dropdown.values is not None
        self.i = int(self.jump_dropdown.values[0])
        
        await self.update()
        await interaction.response.defer()
        
class EditEventModal(DesignerModal):
    def __init__(self, inst: EventInstance, sig: Signature) -> None:
        super().__init__(title=f"Edit event {inst["type"]} ({timedelta(seconds=inst["time"] // 1000)})", timeout=None) # pyright: ignore[reportUnknownMemberType]
        
        self.overall_input: InputText | None = None
        self.param_inputs: list[InputText] = []
        self.kwargs: InputText | None = None
        
        params = {k: v for k, v in sig.parameters.items() if k != "self"}
        if len(params) > 4:
            self.overall_input = InputText(value=json.dumps(inst, indent=4), style=InputTextStyle.long)
            self.add_item(Label("Event JSON:", self.overall_input)) # pyright: ignore[reportUnknownMemberType]
        else:
            for value, key in zip(inst["args"], params.keys()):
                self.param_inputs.append(InputText(value=json.dumps(value)))
                self.add_item(Label(key, self.param_inputs[-1])) # pyright: ignore[reportUnknownMemberType]
        
            self.kwargs = InputText(value=json.dumps(inst["kwargs"], indent=4), style=InputTextStyle.long)
            self.add_item(Label("Keyword Arguments (as JSON dict):", self.kwargs)) # pyright: ignore[reportUnknownMemberType]
            
    async def callback(self, interaction: Interaction):
        await interaction.response.defer()