import discord
import asyncio
import os
import logging
from discord.ext import commands
from discord import app_commands
from discord import Embed
from discord.ext import commands, tasks
from typing import Optional
from json import loads
from dotenv import load_dotenv
import math
from datetime import datetime, timezone, timedelta

load_dotenv()
Role_Auth = int(os.getenv("ROLE_Auth"))
TOKEN = os.getenv("Discord_Token_Key")
PYAM_STATUS_CHANNEL_ID = int(os.getenv("PYAM_STATUS_CHANNEL_ID", "0"))

intents = discord.Intents.default()
intents.guilds = True

CYCLE_DRIFT_MS = 295

DESIGN_ONLINE_MIN = 65
DESIGN_OFFLINE_MIN = 120

DESIGN_CYCLE_MIN = DESIGN_ONLINE_MIN + DESIGN_OFFLINE_MIN

DESIGN_ONLINE_MS = DESIGN_ONLINE_MIN * 60 * 1000

CYCLE_DURATION_MS = DESIGN_CYCLE_MIN * 60 * 1000 + CYCLE_DRIFT_MS

# Original timestamp from app.js
INITIAL_OPEN_TIME = datetime.fromisoformat(
    "2026-12-23T19:49:17.924-04:00"
)


# Match JavaScript Math.round()
OPEN_DURATION_MS = math.floor(
    CYCLE_DURATION_MS * DESIGN_ONLINE_MS /
    (DESIGN_CYCLE_MIN * 60 * 1000) + 0.5
)

CLOSE_DURATION_MS = CYCLE_DURATION_MS - OPEN_DURATION_MS


# Function to change the channel name based on PYAM status
def get_pyam_channel_name():

    now = datetime.now(timezone.utc)

    elapsed_ms = (
        now.timestamp() - INITIAL_OPEN_TIME.timestamp()
    ) * 1000

    time_in_cycle = elapsed_ms % CYCLE_DURATION_MS

    # Online phase
    if time_in_cycle < OPEN_DURATION_MS:

        progress = time_in_cycle / OPEN_DURATION_MS

        thresholds = [
            (12 / 65, "🟩🟩🟩🟩🟩-OPEN"),
            (24 / 65, "🟩🟩🟩🟩⬜-OPEN"),
            (36 / 65, "🟩🟩🟩⬜⬜-OPEN"),
            (48 / 65, "🟩🟩⬜⬜⬜-OPEN"),
            (60 / 65, "🟩⬜⬜⬜⬜-OPEN"),
            (1.0,     "⬜⬜⬜⬜⬜"),
        ]

    # Offline phase
    else:

        progress = (
            time_in_cycle - OPEN_DURATION_MS
        ) / CLOSE_DURATION_MS

        thresholds = [
            (1 / 5, "🟥🟥🟥🟥🟥-CLOSED"),
            (2 / 5, "🟩🟥🟥🟥🟥-CLOSED"),
            (3 / 5, "🟩🟩🟥🟥🟥-CLOSED"),
            (4 / 5, "🟩🟩🟩🟥🟥-CLOSED"),
            (1.0,   "🟩🟩🟩🟩🟥-CLOSED"),
        ]

    for threshold, lights in thresholds:

        if progress < threshold:
            return f"✈️-{lights}"

    return f"✈️-⬜⬜⬜⬜⬜"


# Function to calculae future schedule of PYAM availabity
def get_pyam_schedule(days: int):

    now = datetime.now(timezone.utc)
    end = now + timedelta(days=days)

    now_ms = now.timestamp() * 1000
    end_ms = end.timestamp() * 1000

    cycle_index = math.floor(
        (now_ms - INITIAL_OPEN_TIME.timestamp() * 1000)
        / CYCLE_DURATION_MS
    )

    cycle_start = (
        INITIAL_OPEN_TIME.timestamp() * 1000
        + cycle_index * CYCLE_DURATION_MS
    )

    intervals = []

    while cycle_start < end_ms:

        online_start = cycle_start
        offline_start = online_start + OPEN_DURATION_MS
        next_cycle = cycle_start + CYCLE_DURATION_MS

        periods = [
            ("ONLINE", online_start, offline_start),
            ("OFFLINE", offline_start, next_cycle)
        ]

        for status, start, finish in periods:

            if finish <= now_ms or start >= end_ms:
                continue

            intervals.append({
                "status": status,
                "start": datetime.fromtimestamp(
                    start / 1000, timezone.utc
                ),
                "end": datetime.fromtimestamp(
                    finish / 1000, timezone.utc
                ),
                "ongoing": start <= now_ms < finish
            })

        cycle_start = next_cycle

    return intervals


bot = commands.Bot(
    command_prefix="!",
    intents=intents
)


# Update the channel status every 15 seconds
@tasks.loop(seconds=15)
async def pyam_status_updater():

    if PYAM_STATUS_CHANNEL_ID == 0:
        return

    channel_name = get_pyam_channel_name()

    channel = bot.get_channel(PYAM_STATUS_CHANNEL_ID)

    if channel is None:
        try:
            channel = await bot.fetch_channel(
                PYAM_STATUS_CHANNEL_ID
            )
        except discord.HTTPException as error:
            print(f"Could not fetch channel: {error}")
            return

    if channel.name != channel_name:

        try:
            await channel.edit(
                name=channel_name,
                reason="PYAM hangar status update"
            )

            print(f"Channel updated: {channel_name}")

        except discord.Forbidden:
            print("Missing Manage Channels permission.")

        except discord.HTTPException as error:
            print(f"Channel update failed: {error}")


# Function to create an embed for the schedule command
SCHEDULE_PAGE_SIZE = 20


def create_schedule_embed(intervals, days, page):

    total_pages = max(
        1,
        math.ceil(len(intervals) / SCHEDULE_PAGE_SIZE)
    )

    start_index = page * SCHEDULE_PAGE_SIZE

    page_intervals = intervals[
        start_index:start_index + SCHEDULE_PAGE_SIZE
    ]

    embed = discord.Embed(
        title="PYAM Hangar Schedule",
        description=(
            f"Next **{days} days** | "
            f"Page {page + 1}/{total_pages}\n"
            "Times are displayed in your local timezone."
        ),
        color=discord.Color.blurple()
    )

    cycle_values = []
    status_values = []
    time_values = []

    initial_ms = INITIAL_OPEN_TIME.timestamp() * 1000

    for period in page_intervals:

        status = period["status"]

        # Calculate the cycle number
        period_ms = period["start"].timestamp() * 1000

        cycle_number = math.floor(
            (period_ms - initial_ms) / CYCLE_DURATION_MS
        ) + 1

        # Only display the cycle number on the ONLINE row
        if status == "ONLINE":
            cycle_values.append(str(cycle_number))
            status_values.append("🟢 Online")
        else:
            cycle_values.append("\u200b")
            status_values.append("🔴 Offline")

        # Discord automatically converts timestamps
        # into the viewer's local timezone
        start_timestamp = int(period["start"].timestamp())

        time_values.append(
            f"<t:{start_timestamp}:f>"
        )

    embed.add_field(
        name="Cycle",
        value="\n".join(cycle_values) or "\u200b",
        inline=True
    )

    embed.add_field(
        name="Status",
        value="\n".join(status_values) or "\u200b",
        inline=True
    )

    embed.add_field(
        name="Local Time",
        value="\n".join(time_values) or "\u200b",
        inline=True
    )

    return embed


# View class for the schedule command with pagination
class ScheduleView(discord.ui.View):

    def __init__(self, intervals, days, owner_id):
        super().__init__(timeout=180)

        self.intervals = intervals
        self.days = days
        self.owner_id = owner_id
        self.page = 0

        self.total_pages = max(
            1, math.ceil(len(intervals) / SCHEDULE_PAGE_SIZE)
        )

        self.update_buttons()

    def update_buttons(self):
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= self.total_pages - 1

    async def interaction_check(self, interaction):

        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Only the user who requested this schedule can navigate it.",
                ephemeral=True
            )
            return False

        return True

    @discord.ui.button(
        label="Previous",
        style=discord.ButtonStyle.secondary
    )
    async def previous(self, interaction, button):

        self.page -= 1
        self.update_buttons()

        embed = create_schedule_embed(
            self.intervals, self.days, self.page
        )

        await interaction.response.edit_message(
            embed=embed,
            view=self
        )

    @discord.ui.button(
        label="Next",
        style=discord.ButtonStyle.secondary
    )
    async def next(self, interaction, button):

        self.page += 1
        self.update_buttons()

        embed = create_schedule_embed(
            self.intervals, self.days, self.page
        )

        await interaction.response.edit_message(
            embed=embed,
            view=self
        )


@bot.tree.command(
    name="pyam_schedule",
    description="Show the future PYAM online/offline schedule."
)
@app_commands.describe(
    days="Number of days to display (1-14). Default: 3."
)
@app_commands.checks.cooldown(1, 10.0)
async def pyam_schedule(
    interaction: discord.Interaction,
    days: app_commands.Range[int, 1, 14] = 3
):

    intervals = get_pyam_schedule(days)

    embed = create_schedule_embed(intervals, days, 0)

    view = ScheduleView(
        intervals,
        days,
        interaction.user.id
    )

    await interaction.response.send_message(
        embed=embed,
        view=view
    )


@pyam_schedule.error
async def pyam_schedule_error(interaction, error):

    if isinstance(error, app_commands.CommandOnCooldown):
        message = (
            f"Wait {error.retry_after:.1f} seconds "
            "before using this command again."
        )
    else:
        print(f"Schedule command error: {error}")
        message = "Could not generate the PYAM schedule."

    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(
            message,
            ephemeral=True
        )


@pyam_status_updater.before_loop
async def before_pyam_update():
    await bot.wait_until_ready()



# Check bot online
@bot.event
async def on_ready():

    print(f"{bot.user.name} connected!")

    for guild in bot.guilds:
        print(f"Server: {guild.name} | ID: {guild.id}")

    print(f"Connected to {len(bot.guilds)} server(s)")
    print(f"{bot.user.name} Ready To Online!")

    activity = discord.Streaming(
        name="PYAM Hangar Status",
        url="https://exec.xyxyll.com/"
    )

    await bot.change_presence(activity=activity)
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash command(s).")
    except discord.HTTPException as error:
        print(f"Command sync failed: {error}")

    if not pyam_status_updater.is_running():
        pyam_status_updater.start()


discord.utils.setup_logging(level=logging.DEBUG)

bot.run(TOKEN)







