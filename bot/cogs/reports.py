"""Button -> public/private -> tag picker -> pop-up form -> forum post or private thread.

Nothing is written to disk or to the database: Discord holds the post, and the
cooldown lives in memory (it resets when the bot restarts).
"""
from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

from bot.report_format import FORMS, TITLE, Field, build_post, private_title


logger = logging.getLogger(__name__)
COOLDOWN_SECONDS = 120


def _input(field: Field) -> discord.ui.TextInput:
    return discord.ui.TextInput(
        label=field.label,
        style=discord.TextStyle.paragraph if field.paragraph else discord.TextStyle.short,
        max_length=field.max_length,
        required=field.required,
        placeholder=field.placeholder or None,
    )


class ReportModal(discord.ui.Modal):
    def __init__(self, cog: ReportsCog, kind: str, tag_id: int | None, private: bool) -> None:
        super().__init__(title="Bug report" if kind == "bug" else "Feature request")
        self.cog = cog
        self.kind = kind
        self.tag_id = tag_id
        self.private = private
        self.title_input = _input(TITLE)
        self.inputs = [_input(field) for field in FORMS[kind]]
        for item in (self.title_input, *self.inputs):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.submit(
            interaction, self.kind, self.tag_id,
            self.title_input.value, [item.value for item in self.inputs], self.private,
        )


class TagSelect(discord.ui.Select):
    def __init__(self, cog: ReportsCog, kind: str, tags: list[discord.ForumTag], private: bool) -> None:
        super().__init__(
            placeholder="Pick the closest tag",
            options=[discord.SelectOption(label=t.name, value=str(t.id), emoji=t.emoji) for t in tags[:25]],
        )
        self.cog = cog
        self.kind = kind
        self.private = private

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ReportModal(self.cog, self.kind, int(self.values[0]), self.private))


class VisibilityChoice(discord.ui.View):
    def __init__(self, cog: ReportsCog, kind: str) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.kind = kind

    @discord.ui.button(label="Public", style=discord.ButtonStyle.primary)
    async def public(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.pick_tag(interaction, self.kind, private=False)

    @discord.ui.button(label="Private (you and staff)", style=discord.ButtonStyle.secondary)
    async def private(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.pick_tag(interaction, self.kind, private=True)


class ReportPanel(discord.ui.View):
    """Persistent buttons: they keep working after a restart."""

    def __init__(self, cog: ReportsCog) -> None:
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Report a bug", emoji="\N{BUG}",
                       style=discord.ButtonStyle.danger, custom_id="torii:report:bug")
    async def bug(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.start(interaction, "bug")

    @discord.ui.button(label="Request a feature", emoji="\N{ELECTRIC LIGHT BULB}",
                       style=discord.ButtonStyle.primary, custom_id="torii:report:feature")
    async def feature(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.cog.start(interaction, "feature")


class ReportsCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._last_post: dict[tuple[int, str], float] = {}
        self._posting: set[tuple[int, str]] = set()

    async def cog_load(self) -> None:
        self.bot.add_view(ReportPanel(self))

    def _forum(self, guild: discord.Guild, kind: str) -> discord.ForumChannel | None:
        settings = self.bot.settings
        channel_id = settings.bug_forum_id if kind == "bug" else settings.feature_forum_id
        channel = guild.get_channel(channel_id)
        return channel if isinstance(channel, discord.ForumChannel) else None

    def _private_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        channel_id = self.bot.settings.private_report_channel_id
        channel = guild.get_channel(channel_id) if channel_id else None
        return channel if isinstance(channel, discord.TextChannel) else None

    def _refusal(self, member: discord.Member, forum: discord.ForumChannel, kind: str,
                 private: bool = False) -> str | None:
        # To block someone, deny them "Send Messages in Posts" on the forum; that
        # covers private reports too. Timed-out members lose it automatically.
        perms = forum.permissions_for(member)
        if not (perms.view_channel and perms.send_messages_in_threads):
            return "You can't post in that forum at the moment."
        if private:
            channel = self._private_channel(forum.guild)
            if channel is None:
                return "Private reports aren't set up. Please tell staff."
            perms = channel.permissions_for(member)
            if not (perms.view_channel and perms.send_messages_in_threads):
                return "You can't use private reports at the moment. Please tell staff."
        wait = self._last_post.get((member.id, kind), float("-inf")) + COOLDOWN_SECONDS - time.monotonic()
        if wait > 0:
            return f"Please wait {int(wait) + 1} seconds before posting again."
        return None

    async def start(self, interaction: discord.Interaction, kind: str) -> None:
        forum = self._forum(interaction.guild, kind) if interaction.guild else None
        if forum is None:
            await interaction.response.send_message("The forum isn't set up. Please tell staff.", ephemeral=True)
            return
        refusal = self._refusal(interaction.user, forum, kind)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        if not self.bot.settings.private_report_channel_id:
            await self.pick_tag(interaction, kind, private=False)
            return
        await interaction.response.send_message(
            "Who should be able to see it?", view=VisibilityChoice(self, kind), ephemeral=True,
        )

    async def pick_tag(self, interaction: discord.Interaction, kind: str, private: bool) -> None:
        forum = self._forum(interaction.guild, kind)
        if forum is None:
            await interaction.response.send_message("The forum isn't set up. Please tell staff.", ephemeral=True)
            return
        refusal = self._refusal(interaction.user, forum, kind, private)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        # Moderated tags are the staff status tags, so members don't see them.
        tags = [t for t in forum.available_tags if not t.moderated]
        if not tags:
            await interaction.response.send_modal(ReportModal(self, kind, None, private))
            return
        view = discord.ui.View(timeout=300)
        view.add_item(TagSelect(self, kind, tags, private))
        await interaction.response.send_message("Which tag fits best?", view=view, ephemeral=True)

    async def submit(self, interaction: discord.Interaction, kind: str, tag_id: int | None,
                     title: str, answers: list[str], private: bool) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        member = interaction.user
        forum = self._forum(interaction.guild, kind)
        key = (member.id, kind)
        content = build_post(kind, member.id, answers)
        refusal = "The forum isn't set up." if forum is None else self._refusal(member, forum, kind, private)
        if key in self._posting:
            refusal = "Your last one is still being posted."
        if refusal:
            await self._give_back(interaction, refusal, title, content)
            return

        self._posting.add(key)
        try:
            tag = forum.get_tag(tag_id) if tag_id else None
            if private:
                thread = await self._create_private(member, kind, title, tag, content)
            else:
                created = await forum.create_thread(
                    name=title.strip()[:100] or "Untitled",
                    content=content,
                    applied_tags=[tag] if tag else [],
                    # Only the reporter gets pinged (which also follows them to the
                    # post), whatever mentions they typed into the form.
                    allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[member]),
                )
                thread = created.thread
        except discord.HTTPException:
            logger.exception("Could not create %s post for user %s", kind, member.id)
            await self._give_back(interaction, "I couldn't create the post. Please tell staff.", title, content)
            return
        finally:
            self._posting.discard(key)

        self._last_post[key] = time.monotonic()
        extra = " To add screenshots or video, reply there."
        if kind == "bug":
            if private:
                extra += " You can attach exported logs there too. Only you and staff can see them."
            else:
                extra += (" You can attach exported logs there too. They're public and can include"
                          " your computer's account name, so check them first.")
        await interaction.followup.send(f"Posted: {thread.mention}.{extra}", ephemeral=True)

    async def _create_private(self, member: discord.Member, kind: str, title: str,
                              tag: discord.ForumTag | None, content: str) -> discord.Thread:
        channel = self._private_channel(member.guild)
        thread = await channel.create_thread(
            name=private_title(title, tag.name if tag else None),
            type=discord.ChannelType.private_thread,
            invitable=False,  # only staff can add more people
            auto_archive_duration=10080,
        )
        try:
            await thread.add_user(member)
            label = "Bug report" if kind == "bug" else "Feature request"
            role_id = self.bot.settings.report_staff_role_id
            role = member.guild.get_role(role_id) if role_id else None
            header = f"-# Private {label.lower()}" + (f" {role.mention}" if role else "")
            await thread.send(
                f"{header}\n{content}"[:2000],
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=[member], roles=[role] if role else False,
                ),
            )
        except discord.HTTPException:
            # Don't leave an empty thread behind.
            try:
                await thread.delete()
            except discord.HTTPException:
                logger.warning("Could not delete empty private thread %s", thread.id)
            raise
        return thread

    async def _give_back(self, interaction: discord.Interaction, reason: str, title: str, content: str) -> None:
        """Nothing is stored, so hand the text back so it isn't lost."""
        text = f"{title}\n\n{content}"[:1800]
        await interaction.followup.send(f"{reason}\nHere is what you wrote:\n\n{text}", ephemeral=True,
                                        allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="reportpanel", description="Post the bug report and feature request buttons here.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def reportpanel(self, interaction: discord.Interaction) -> None:
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Staff only.", ephemeral=True)
            return
        await interaction.channel.send(
            "**Found a bug or have an idea?**\nPress a button and fill in the form.\n"
            "-# For appeals, player reports or account access, open a ticket instead.",
            view=ReportPanel(self),
        )
        await interaction.response.send_message("Panel posted.", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(ReportsCog(bot))
