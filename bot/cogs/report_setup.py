"""/reportsetup: create whatever the report forms need, after showing a preview.

It only adds: nothing is deleted, renamed or moved. Nothing is stored either, so
it prints the .env lines that keep the result after a restart.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import discord
from discord import app_commands
from discord.ext import commands


logger = logging.getLogger(__name__)

SHARED_TAGS = [("Gameplay", "🎮"), ("Audio", "🔊"), ("Input", "⌨️"), ("Visual / UI", "🖥️"),
               ("Online / Scores", "🌐"), ("Beatmaps", "🗺️")]
FORUMS = {
    "bug": {
        "setting": "bug_forum_id", "env": "BUG_FORUM_ID", "name": "bug-report",
        "tags": SHARED_TAGS + [("Crash / Freeze", "💥"), ("Performance", "🐢"), ("Other", "❓")],
        "staff": [("Need info", "💬"), ("Confirmed", "✅"), ("Fixed", "🔧"), ("Duplicate", "👥"),
                  ("Can't reproduce", "🔍"), ("Not a bug", "🚫")],
    },
    "feature": {
        "setting": "feature_forum_id", "env": "FEATURE_FORUM_ID", "name": "feature-request",
        "tags": SHARED_TAGS + [("Performance", "🐢"), ("Other", "❓")],
        "staff": [("Under review", "👀"), ("Planned", "📅"), ("Added", "✅"), ("Already exists", "📦"),
                  ("Duplicate", "👥"), ("Not planned", "🚫")],
    },
}
PRIVATE_NAME = "private-reports"
ROLE_NAME = "Report Staff"
# The bot can only grant permissions that it holds itself.
NEEDED = ("manage_channels", "manage_roles", "view_channel", "send_messages", "send_messages_in_threads",
          "create_public_threads", "create_private_threads", "manage_threads", "read_message_history",
          "mention_everyone")


@dataclass
class Plan:
    forums: dict[str, discord.ForumChannel | None]
    private: discord.TextChannel | None
    role: discord.Role | None
    lines: list[str]


def _find(guild: discord.Guild, channel_id: int | None, name: str, kind: type, channels) -> object | None:
    """Configured ID first, then a channel whose name contains `name`."""
    channel = guild.get_channel(channel_id) if channel_id else None
    if isinstance(channel, kind):
        return channel
    matches = [c for c in channels if name in c.name]
    if len(matches) > 1:
        raise ValueError(f"More than one channel matches `{name}`. Set its ID in `.env`.")
    return matches[0] if matches else None


def _missing_tags(forum: discord.ForumChannel | None, spec: dict) -> list[discord.ForumTag]:
    have = {t.name.casefold() for t in forum.available_tags} if forum else set()
    wanted = [(n, e, False) for n, e in spec["tags"]] + [(n, e, True) for n, e in spec["staff"]]
    return [discord.ForumTag(name=n, emoji=e, moderated=m) for n, e, m in wanted if n.casefold() not in have]


async def _allow(channel, target, **wanted: bool) -> None:
    """Change only the listed permissions, keeping the rest of the overwrite."""
    overwrite = channel.overwrites_for(target)
    if all(getattr(overwrite, key) == value for key, value in wanted.items()):
        return
    overwrite.update(**wanted)
    await channel.set_permissions(target, overwrite=overwrite, reason="/reportsetup")


class ConfirmSetup(discord.ui.View):
    def __init__(self, cog: ReportSetupCog, user_id: int, role: discord.Role | None) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.user_id = user_id
        self.role = role
        self.used = False

    @discord.ui.button(label="Apply these changes", style=discord.ButtonStyle.danger)
    async def apply(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.user_id or self.used:
            await interaction.response.send_message("Run /reportsetup again.", ephemeral=True)
            return
        self.used = True
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.cog.apply(interaction.guild, self.role)
        except (discord.HTTPException, ValueError) as exc:
            logger.exception("/reportsetup failed")
            result = (f"Setup stopped partway: {exc}\nCheck the bot's permissions and that Community"
                      " is enabled, then run /reportsetup again. It skips what's already done.")
        await interaction.followup.send(result[:2000], ephemeral=True)


class ReportSetupCog(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    def plan(self, guild: discord.Guild, role: discord.Role | None) -> Plan:
        settings = self.bot.settings
        lines: list[str] = []
        forums = {}
        for kind, spec in FORUMS.items():
            forum = _find(guild, getattr(settings, spec["setting"]), spec["name"],
                          discord.ForumChannel, guild.forums)
            forums[kind] = forum
            lines.append(f"Use forum {forum.mention}" if forum else f"Create forum `{spec['name']}`")
            missing = _missing_tags(forum, spec)
            total = len(missing) + (len(forum.available_tags) if forum else 0)
            if total > 20:
                raise ValueError(f"`{spec['name']}` would have {total} tags; Discord allows 20."
                                 " Remove some old tags first.")
            if missing:
                lines.append(f"  add {len(missing)} tags: {', '.join(t.name for t in missing)}")
        private = _find(guild, settings.private_report_channel_id, PRIVATE_NAME,
                        discord.TextChannel, guild.text_channels)
        lines.append(f"Use {private.mention} for private reports" if private
                     else f"Create text channel `{PRIVATE_NAME}`")
        if role is None:
            role = guild.get_role(settings.report_staff_role_id or 0) or discord.utils.get(guild.roles, name=ROLE_NAME)
        lines.append(f"Staff role: {role.mention}" if role else f"Create role `{ROLE_NAME}` (no one is in it yet)")
        lines += [
            "Permissions on both forums: members can't create posts, but can reply",
            "Permissions on the private channel: members can't post or create threads,"
            " but can reply in threads; staff get Manage Threads",
            "Give the bot what it needs on those three channels",
        ]
        return Plan(forums, private, role, lines)

    async def apply(self, guild: discord.Guild, role: discord.Role | None) -> str:
        plan = self.plan(guild, role)
        settings = self.bot.settings
        everyone, me = guild.default_role, guild.me
        role = plan.role or await guild.create_role(name=ROLE_NAME, reason="/reportsetup")
        bot_perms = dict(view_channel=True, send_messages=True, send_messages_in_threads=True,
                         read_message_history=True)

        for kind, spec in FORUMS.items():
            forum = plan.forums[kind] or await guild.create_forum(spec["name"], reason="/reportsetup")
            plan.forums[kind] = forum
            missing = _missing_tags(forum, spec)
            if missing:
                await forum.edit(available_tags=[*forum.available_tags, *missing], reason="/reportsetup")
            await _allow(forum, me, **bot_perms)
            await _allow(forum, role, view_channel=True, send_messages_in_threads=True, manage_threads=True)
            await _allow(forum, everyone, send_messages=False, send_messages_in_threads=True)
            setattr(settings, spec["setting"], forum.id)

        private = plan.private or await guild.create_text_channel(
            PRIVATE_NAME, category=plan.forums["bug"].category, reason="/reportsetup")
        await _allow(private, me, create_private_threads=True, manage_threads=True,
                     mention_everyone=True, **bot_perms)
        await _allow(private, role, view_channel=True, send_messages_in_threads=True, manage_threads=True)
        await _allow(private, everyone, send_messages=False, create_public_threads=False,
                     create_private_threads=False, send_messages_in_threads=True)
        settings.private_report_channel_id = private.id
        settings.report_staff_role_id = role.id

        env = [f"{spec['env']}={plan.forums[kind].id}" for kind, spec in FORUMS.items()]
        env += [f"PRIVATE_REPORT_CHANNEL_ID={private.id}", f"REPORT_STAFF_ROLE_ID={role.id}"]
        return ("Done, and working now. To keep it after a restart, put these in `.env`"
                " (replace old lines):\n```\n" + "\n".join(env) + "\n```\n"
                f"Next: give staff the {role.mention} role, then run /reportpanel.")

    @app_commands.command(name="reportsetup", description="Set up report forums, tags, channel, role and permissions.")
    @app_commands.describe(staff_role="Existing role that handles reports (otherwise one is created)")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def reportsetup(self, interaction: discord.Interaction, staff_role: discord.Role | None = None) -> None:
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Administrators only.", ephemeral=True)
            return
        if staff_role and staff_role.is_default():
            await interaction.response.send_message("Pick a staff role, not @everyone.", ephemeral=True)
            return
        mine = interaction.guild.me.guild_permissions
        lacking = [p.replace("_", " ").title() for p in NEEDED if not getattr(mine, p)]
        if lacking:
            await interaction.response.send_message(
                f"First give the bot: {', '.join(lacking)}.", ephemeral=True)
            return
        try:
            plan = self.plan(interaction.guild, staff_role)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            ("**Preview, nothing changed yet**\n" + "\n".join(plan.lines))[:2000],
            view=ConfirmSetup(self, interaction.user.id, staff_role), ephemeral=True,
        )


async def setup(bot) -> None:
    await bot.add_cog(ReportSetupCog(bot))
