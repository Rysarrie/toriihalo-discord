"""Private-thread tickets with claim, close and HTML transcript.

Nothing is stored by the bot: the thread is the ticket, its name identifies the
opener, the claim is a line in the first message, and Discord holds the files.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

from bot.transcript import Embed, Entry, File, Names, render


logger = logging.getLogger(__name__)
CLAIM_RE = re.compile(r"\n-# Claimed by <@\d+>")
DESK_NAME = "support-tickets"
LOG_NAME = "support-transcripts"
# Small images go inside the HTML so they survive link expiry. Caps keep memory low.
IMAGE_LIMIT = 1_000_000
IMAGES_TOTAL = 5_000_000


class TicketModal(discord.ui.Modal, title="New ticket"):
    subject = discord.ui.TextInput(label="What is it about?", max_length=60)
    details = discord.ui.TextInput(label="Tell us more", style=discord.TextStyle.paragraph, max_length=1500)

    def __init__(self, cog: TicketsCog) -> None:
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.open_ticket(interaction, self.subject.value, self.details.value)


class TicketPanel(discord.ui.View):
    def __init__(self, cog: TicketsCog) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Create a ticket", emoji="\N{TICKET}",
                       style=discord.ButtonStyle.primary, custom_id="torii:ticket:new")
    async def new(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketModal(self.cog))


class TicketControls(discord.ui.View):
    def __init__(self, cog: TicketsCog) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Claim / unclaim", style=discord.ButtonStyle.success, custom_id="torii:ticket:claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.claim(interaction)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="torii:ticket:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_message(
            "Close this ticket?", view=ConfirmClose(self.cog), ephemeral=True)


class ConfirmClose(discord.ui.View):
    def __init__(self, cog: TicketsCog) -> None:
        super().__init__(timeout=120)
        self.cog = cog

    @discord.ui.button(label="Yes, close it", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.close_ticket(interaction)


class TicketsCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._lock = asyncio.Lock()
        self._closing: set[int] = set()

    async def cog_load(self) -> None:
        self.bot.add_view(TicketPanel(self))
        self.bot.add_view(TicketControls(self))

    def _is_staff(self, member: discord.Member, channel) -> bool:
        role_id = self.bot.settings.ticket_staff_role_id
        return (any(r.id == role_id for r in member.roles)
                or channel.permissions_for(member).manage_threads)

    def _log_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        """Only a channel that @everyone can't see is accepted."""
        channel = guild.get_channel(self.bot.settings.ticket_transcript_channel_id or 0)
        if not isinstance(channel, discord.TextChannel):
            return None
        return None if channel.permissions_for(guild.default_role).view_channel else channel

    async def open_ticket(self, interaction: discord.Interaction, subject: str, details: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        member, desk = interaction.user, interaction.channel
        role = interaction.guild.get_role(self.bot.settings.ticket_staff_role_id or 0)
        if not isinstance(desk, discord.TextChannel) or role is None or not self._log_channel(interaction.guild):
            await interaction.followup.send(
                f"Tickets aren't set up. Please tell staff. Your text:\n{details}"[:2000], ephemeral=True)
            return
        name = f"ticket-{member.name}"[:100]
        async with self._lock:  # stops a double press opening two
            existing = next((t for t in desk.threads if t.name == name and not t.archived), None)
            if existing:
                await interaction.followup.send(
                    f"You already have an open ticket: {existing.mention}. Your text:\n{details}"[:2000],
                    ephemeral=True)
                return
            thread = None
            try:
                thread = await desk.create_thread(
                    name=name, type=discord.ChannelType.private_thread,
                    invitable=False, auto_archive_duration=10080)
                await thread.add_user(member)
                await thread.send(
                    f"-# Ticket from <@{member.id}> · {role.mention}\n**{subject}**\n{details}"[:1950],
                    view=TicketControls(self),
                    allowed_mentions=discord.AllowedMentions(everyone=False, users=[member], roles=[role]))
            except discord.HTTPException:
                logger.exception("Could not open a ticket for %s", member.id)
                if thread:
                    try:
                        await thread.delete()
                    except discord.HTTPException:
                        logger.warning("Could not delete empty ticket %s", thread.id)
                await interaction.followup.send(
                    f"I couldn't open the ticket. Please tell staff. Your text:\n{details}"[:2000], ephemeral=True)
                return
        await interaction.followup.send(f"Ticket opened: {thread.mention}", ephemeral=True)

    async def claim(self, interaction: discord.Interaction) -> None:
        if not self._is_staff(interaction.user, interaction.channel):
            await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)
            return
        async with self._lock:
            # Re-read so two people pressing at once don't both get it.
            message = await interaction.channel.fetch_message(interaction.message.id)
            current = CLAIM_RE.search(message.content)
            mine = f"\n-# Claimed by <@{interaction.user.id}>"
            if current and current.group() != mine:
                await interaction.response.send_message(f"Already claimed.{current.group()}", ephemeral=True)
                return
            content = CLAIM_RE.sub("", message.content) + ("" if current else mine)
            await interaction.response.edit_message(content=content, allowed_mentions=discord.AllowedMentions.none())

    async def close_ticket(self, interaction: discord.Interaction) -> None:
        thread = interaction.channel
        if not isinstance(thread, discord.Thread) or not thread.name.startswith("ticket-"):
            await interaction.response.send_message("This isn't a ticket.", ephemeral=True)
            return
        # Only the opener and staff are in the thread, but check anyway.
        if not (thread.name == f"ticket-{interaction.user.name}"[:100]
                or self._is_staff(interaction.user, thread)):
            await interaction.response.send_message("Only the opener or staff can close this.", ephemeral=True)
            return
        log = self._log_channel(interaction.guild)
        if log is None:
            await interaction.response.send_message(
                "The transcript channel is missing or public, so I haven't closed it.", ephemeral=True)
            return
        if thread.id in self._closing:
            await interaction.response.send_message("Already closing.", ephemeral=True)
            return
        self._closing.add(thread.id)
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            entries, names = await self._collect(thread)
            limit = interaction.guild.filesize_limit - 100_000
            parts = render(thread.name, entries, limit, names)
            for number, data in enumerate(parts, 1):
                await log.send(
                    f"`{thread.name}` closed by <@{interaction.user.id}> · {thread.mention}"
                    f" · part {number}/{len(parts)}",
                    file=discord.File(io.BytesIO(data), filename=f"{thread.name}-{thread.id}-{number}.html"),
                    allowed_mentions=discord.AllowedMentions.none())
            # Only reached if every part uploaded.
            await interaction.followup.send("Transcript saved. Closing.", ephemeral=True)
            await thread.send(f"Ticket closed by <@{interaction.user.id}>.",
                              allowed_mentions=discord.AllowedMentions.none())
            await thread.edit(archived=True, locked=True)
        except discord.HTTPException:
            logger.exception("Could not close ticket %s", thread.id)
            await interaction.followup.send("Something failed. Check the ticket is closed, or try again.",
                                            ephemeral=True)
        finally:
            self._closing.discard(thread.id)

    async def _collect(self, thread: discord.Thread) -> tuple[list[Entry], Names]:
        messages = [m async for m in thread.history(limit=None, oldest_first=True)]
        guild = thread.guild
        users = {m.id: m.display_name for m in guild.members}
        for message in messages:
            users.setdefault(message.author.id, message.author.display_name)
        names = Names(users, {r.id: r.name for r in guild.roles},
                      {c.id: c.name for c in [*guild.channels, *guild.threads]})
        by_id = {m.id: m for m in messages}
        entries, budget = [], IMAGES_TOTAL
        for message in messages:
            files = []
            for item in message.attachments:
                is_image = (item.content_type or "") in ("image/png", "image/jpeg", "image/gif", "image/webp")
                data_uri = None
                if is_image and item.size <= min(IMAGE_LIMIT, budget):
                    try:
                        data = await item.read()
                        data_uri = f"data:{item.content_type};base64,{base64.b64encode(data).decode()}"
                        budget -= item.size
                    except discord.HTTPException:
                        logger.warning("Could not fetch attachment %s", item.id)
                files.append(File(item.filename, item.url, is_image, data_uri))
            entries.append(self._entry(message, by_id, tuple(files)))
        return entries, names

    @staticmethod
    def _entry(message: discord.Message, by_id: dict, files: tuple[File, ...]) -> Entry:
        author = message.author
        reply = None
        if message.type == discord.MessageType.reply and message.reference:
            original = by_id.get(message.reference.message_id)
            reply = ((original.author.display_name, original.content or "Attachment")
                     if original else ("Unknown", "Original message not available"))
        system = message.is_system()
        return Entry(
            author=author.display_name,
            author_id=author.id,
            time=message.created_at,
            text=message.system_content if system else message.content,
            files=files,
            avatar=author.display_avatar.with_size(64).url,
            color=author.color.value,
            is_bot=author.bot,
            reply=reply,
            embeds=tuple(Embed(e.title or "", e.description or "",
                               tuple((f.name or "", f.value or "") for f in e.fields),
                               e.color.value if e.color else 0) for e in message.embeds),
            reactions=tuple((str(r.emoji), r.count) for r in message.reactions),
            edited=message.edited_at is not None,
            system=system,
        )

    @app_commands.command(name="ticketsetup", description="Create the ticket channels and post the ticket button.")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def ticketsetup(self, interaction: discord.Interaction, staff_role: discord.Role) -> None:
        if not interaction.user.guild_permissions.administrator or staff_role.is_default():
            await interaction.response.send_message("Administrators only, with a real staff role.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild, settings = interaction.guild, self.bot.settings
        hidden = discord.PermissionOverwrite(view_channel=False)
        bot_ow = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, send_messages_in_threads=True, create_private_threads=True,
            manage_threads=True, read_message_history=True, attach_files=True, mention_everyone=True)
        try:
            log = self._log_channel(guild) or discord.utils.get(guild.text_channels, name=LOG_NAME)
            if log is None:
                log = await guild.create_text_channel(LOG_NAME, overwrites={
                    guild.default_role: hidden, guild.me: bot_ow,
                    staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=False)})
            desk = discord.utils.get(guild.text_channels, name=DESK_NAME)
            if desk is None:
                desk = await guild.create_text_channel(DESK_NAME, overwrites={
                    guild.default_role: discord.PermissionOverwrite(
                        view_channel=True, send_messages=False, create_public_threads=False,
                        create_private_threads=False, send_messages_in_threads=True),
                    staff_role: discord.PermissionOverwrite(
                        view_channel=True, send_messages_in_threads=True, manage_threads=True),
                    guild.me: bot_ow})
                await desk.send("**Need help?** Press the button to open a private ticket.", view=TicketPanel(self))
        except discord.HTTPException as exc:
            await interaction.followup.send(f"Setup failed: {exc}", ephemeral=True)
            return
        settings.ticket_staff_role_id = staff_role.id
        settings.ticket_transcript_channel_id = log.id
        note = ""
        if log.permissions_for(guild.default_role).view_channel:
            note = f"\n{log.mention} is visible to everyone. Make it private, or tickets won't open."
        await interaction.followup.send(
            f"Tickets: {desk.mention}. Transcripts: {log.mention}.{note}\nPut these in `.env`:\n```\n"
            f"TICKET_STAFF_ROLE_ID={staff_role.id}\nTICKET_TRANSCRIPT_CHANNEL_ID={log.id}\n```",
            ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(TicketsCog(bot))
