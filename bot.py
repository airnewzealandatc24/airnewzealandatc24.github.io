import os
import time
import json
import random
import asyncio
import io
import requests
import discord
from aiohttp import web
from discord.ext import commands, tasks
from discord import app_commands
from datetime import datetime, timezone, timedelta
from collections import Counter
from flight_api import create_flight_api_app

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# --- CONFIGURATION ---
TOKEN = os.getenv("DISCORD_TOKEN")
JSONBIN_BIN_ID = os.getenv("JSONBIN_BIN_ID")
JSONBIN_API_KEY = os.getenv("JSONBIN_API_KEY")

JSONBIN_URL = f"https://api.jsonbin.io/v3/b/{JSONBIN_BIN_ID}"
HEADERS = {
    "Content-Type": "application/json",
    "X-Master-Key": JSONBIN_API_KEY or ""
}

# Channel & Server IDs
GUILD_ID = 1560227880674267168
SHOP_CHANNEL_ID = 1560959324317024256
BOARD_CHANNEL_ID = 1560859543985066084
FLIGHT_PLANNER_CHANNEL_ID = 1564765740207444129
STAFF_REVIEW_CHANNEL_ID = 1560885683810467980
ANNOUNCEMENT_CHANNEL_ID = 1560227881148285075
SQUAWK_CHANNEL_ID = 1560907894436929668
CAREERS_CHANNEL_ID = 1560238473070387280
SUPPORT_CHANNEL_ID = 1565959521334071356
TICKET_LOGS_CHANNEL_ID = 1577799319615181052

VERIFIED_ROLE_NAME = "Verified"
UNVERIFIED_ROLE_NAME = "Unverified"
STARTING_AIRPOINTS = 1000

SHOP_ITEMS = {
    "bronze": {"price": 1000, "role_name": "Koru Bronze", "desc": "Entry status tier."},
    "silver": {"price": 2500, "role_name": "Koru Silver", "desc": "+10% Airpoints bonus & Lounge Access."},
    "gold": {"price": 5000, "role_name": "Koru Gold", "desc": "+30% Airpoints bonus."},
    "platinum": {"price": 10000, "role_name": "Koru Platinum", "desc": "+50% Airpoints bonus & Special Access."},
    "black": {"price": 20000, "role_name": "Koru Black", "desc": "+60% Airpoints bonus & Direct Dispatch permissions."}
}

# In-Memory Storage & Route Database
user_data = {}
flight_data = {}
route_database = {}
board_config = {"channel_id": BOARD_CHANNEL_ID, "message_id": None}

# --- CUSTOM BOT CLASS FOR PERSISTENT VIEWS ---
class AirNZBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.flight_api_runner = None

    async def setup_hook(self):
        self.add_view(SeniorCareersTicketView())
        self.add_view(CareersTicketView())
        self.add_view(SupportTicketView())
        self.add_view(TicketControlView())
        self.add_view(ShopPersistentView())
        self.flight_api_runner = web.AppRunner(
            create_flight_api_app(lambda: flight_data)
        )
        await self.flight_api_runner.setup()
        site = web.TCPSite(
            self.flight_api_runner,
            "0.0.0.0",
            int(os.getenv("PORT", "8080")),
        )
        await site.start()

    async def close(self):
        if self.flight_api_runner:
            await self.flight_api_runner.cleanup()
        await super().close()

bot = AirNZBot()

# --- HELPER FUNCTIONS & PERMISSION CHECKS ---
def get_default_user(roblox_username="Unlinked"):
    return {
        "roblox_username": roblox_username,
        "baseline_minutes": None,
        "logged_minutes": 0,
        "airpoints": STARTING_AIRPOINTS,
        "completed_flights": 0,
        "flight_history": [],
        "last_daily": None,
        "daily_streak": 0
    }

def is_dispatcher(member: discord.Member) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    return any(r.name == "ATC24 Flight Dispatcher" for r in member.roles)

def is_reviewer(member: discord.Member) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    return any(r.name == "ATC24 Flight Log Reviewing Officer" for r in member.roles)

def has_bot_privileges(member: discord.Member) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    return any(r.name == "Bot Privileges" for r in member.roles)

def resolve_optimal_route(route_input: str) -> str:
    cleaned = route_input.upper().strip()
    parts = cleaned.replace("-", " ").split()
    
    if len(parts) >= 2:
        origin = parts[0]
        destination = parts[-1]
        pair_key = f"{origin}-{destination}"
        
        if pair_key in route_database:
            return route_database[pair_key]["string"]
            
    return cleaned

def format_short_route(route_str: str) -> str:
    cleaned = route_str.upper().strip()
    parts = cleaned.replace("-", " ").replace("->", " ").replace("→", " ").split()
    if len(parts) >= 2:
        return f"{parts[0]} → {parts[-1]}"
    return cleaned

def generate_squawk_code() -> str:
    reserved = {"7500", "7600", "7700", "1200", "7000", "0000"}
    while True:
        code = "".join(str(random.randint(0, 7)) for _ in range(4))
        if code not in reserved:
            return code

def generate_dispatch_briefing(flight_id: str, route: str, aircraft: str, pilot: discord.User | discord.Member) -> discord.Embed:
    ac_upper = aircraft.upper()

    if any(k in ac_upper for k in ["777", "787", "747", "A350", "A380", "A330", "A340", "MD11"]):
        cruise_alt = random.choice(["035 (35,000 ft)", "037 (37,000 ft)", "039 (39,000 ft)"])
        fuel_est = f"{random.randint(28, 52):,},000 lbs (65% PTFS Fuel)"
        rec_speed = f"{random.choice([475, 480, 485, 490])} kts"
    elif any(k in ac_upper for k in ["737", "A320", "A321", "A319", "757", "E190", "CRJ", "Q400", "ATR"]):
        cruise_alt = random.choice(["028 (28,000 ft)", "031 (31,000 ft)", "033 (33,000 ft)"])
        fuel_est = f"{random.randint(12, 22):,},000 lbs (45% PTFS Fuel)"
        rec_speed = f"{random.choice([435, 445, 450, 455])} kts"
    else:
        cruise_alt = random.choice(["008 (8,500 ft)", "012 (12,000 ft)", "018 (18,000 ft)"])
        fuel_est = "30% PTFS Fuel"
        rec_speed = f"{random.choice([140, 165, 190, 220])} kts"

    embed = discord.Embed(
        title=f"📑 OFP Dispatch Briefing — {flight_id}",
        description=f"Kia ora **{pilot.display_name}**, your flight plan has been generated by Air New Zealand Dispatch.",
        color=discord.Color.dark_teal(),
        timestamp=discord.utils.utcnow()
    )
    embed.add_field(name="Callsign", value=f"`{flight_id}`", inline=True)
    embed.add_field(name="Aircraft", value=f"`{aircraft}`", inline=True)
    embed.add_field(name="Recommended Altitude", value=f"`{cruise_alt}`", inline=True)
    embed.add_field(name="Recommended Fuel", value=fuel_est, inline=True)
    embed.add_field(name="Recommended Speed", value=f"`{rec_speed}`", inline=True)
    embed.add_field(name="FMC Route String", value=f"```\n{route}\n```", inline=False)
    embed.set_footer(text="⚠️ Reminder: Claims auto-expire after 3 hours. You will receive a 15-min warning DM.")
    return embed

# --- CLOUD STORAGE FUNCTIONS ---
def load_data_from_cloud():
    global user_data, flight_data, route_database, board_config
    if not JSONBIN_BIN_ID or not JSONBIN_API_KEY:
        print("⚠️ JSONBin credentials missing! Starting with empty data.", flush=True)
        return
    try:
        res = requests.get(f"{JSONBIN_URL}/latest", headers=HEADERS, timeout=10)
        if res.status_code == 200:
            record = res.json().get("record", {})
            raw_users = record.get("users", {})
            user_data = {int(k): v for k, v in raw_users.items()}
            flight_data = record.get("flights", {})
            route_database = record.get("routes", {})
            saved_board = record.get("board_config")
            if saved_board and isinstance(saved_board, dict):
                board_config["channel_id"] = saved_board.get("channel_id", BOARD_CHANNEL_ID)
                board_config["message_id"] = saved_board.get("message_id")
            print("✅ Data, Routes & Board Config successfully loaded from JSONBin!", flush=True)
        else:
            print(f"❌ Failed to load JSONBin data: {res.status_code}", flush=True)
    except Exception as e:
        print(f"❌ Cloud load error: {e}", flush=True)

def _sync_save_to_cloud():
    if not JSONBIN_BIN_ID or not JSONBIN_API_KEY:
        return
    try:
        formatted_users = {str(k): v for k, v in user_data.items()}
        payload = {
            "users": formatted_users,
            "flights": flight_data,
            "routes": route_database,
            "board_config": board_config
        }
        res = requests.put(JSONBIN_URL, json=payload, headers=HEADERS, timeout=10)
        if res.status_code == 200:
            print("✅ Cloud sync complete.", flush=True)
        else:
            print(f"❌ Cloud save failed: {res.status_code}", flush=True)
    except Exception as e:
        print(f"❌ Cloud save error: {e}", flush=True)

async def save_data_to_cloud():
    await asyncio.to_thread(_sync_save_to_cloud)

# --- TICKET & TRANSCRIPT SYSTEM ---
async def generate_and_send_transcript(channel: discord.TextChannel, closed_by: discord.Member, reason: str | None = None):
    logs_channel = channel.guild.get_channel(TICKET_LOGS_CHANNEL_ID)
    
    messages = []
    async for message in channel.history(limit=500, oldest_first=True):
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S")
        author = f"{message.author} (ID: {message.author.id})"
        content = message.content or "[Embed / Attachment Message]"
        messages.append(f"[{timestamp}] {author}: {content}")
        
    transcript_text = f"--- TRANSCRIPT FOR #{channel.name} ---\n" + "\n".join(messages)
    file_bytes = io.BytesIO(transcript_text.encode("utf-8"))
    discord_file = discord.File(file_bytes, filename=f"transcript-{channel.name}.txt")

    if logs_channel:
        embed = discord.Embed(
            title=f"📁 Ticket Transcript — #{channel.name}",
            description=f"**Closed By:** {closed_by.mention}\n**Reason:** {reason or 'No reason provided'}",
            color=discord.Color.dark_blue(),
            timestamp=discord.utils.utcnow()
        )
        try:
            await logs_channel.send(embed=embed, file=discord_file)
        except discord.HTTPException:
            pass

async def notify_applicant_on_close(channel: discord.TextChannel, closed_by: discord.Member, reason: str | None = None):
    if not channel.topic or "Applicant ID:" not in channel.topic:
        return

    try:
        id_part = channel.topic.split("Applicant ID:")[1].strip().split()[0]
        applicant_id = int(id_part)
    except (IndexError, ValueError):
        return

    applicant = channel.guild.get_member(applicant_id)
    if not applicant:
        try:
            applicant = await bot.fetch_user(applicant_id)
        except discord.HTTPException:
            return

    embed = discord.Embed(
        title="🔒 Ticket / Application Closed",
        description=f"Kia ora **{applicant.display_name}**, your ticket/application (`#{channel.name}`) in **Air New Zealand | ATC24** has been closed.",
        color=discord.Color.red(),
        timestamp=discord.utils.utcnow()
    )
    embed.add_field(name="Closed By", value=closed_by.display_name, inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="Air New Zealand | ATC24")

    try:
        await applicant.send(embed=embed)
    except discord.Forbidden:
        pass

async def open_ticket_with_embeds(interaction: discord.Interaction, prefix: str, embeds: list[discord.Embed]):
    guild = interaction.guild
    user = interaction.user

    safe_name = "".join(c for c in user.name.lower() if c.isalnum() or c in "-_")[:20] or "member"
    channel_name = f"{prefix}-{safe_name}"

    existing = discord.utils.get(guild.text_channels, name=channel_name)
    if existing:
        await interaction.followup.send(f"❌ You already have an open ticket/application: {existing.mention}", ephemeral=True)
        return

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True)
    }

    staff_role = discord.utils.get(guild.roles, name="Bot Privileges")
    if staff_role:
        overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True)

    category = interaction.channel.category

    try:
        ticket_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            topic=f"Applicant ID: {user.id}",
            overwrites=overwrites,
            reason=f"Ticket/Application opened by {user} ({prefix})"
        )
    except discord.Forbidden:
        await interaction.followup.send("❌ Bot lacks `Manage Channels` permission to create ticket channels.", ephemeral=True)
        return

    staff_ping = staff_role.mention if staff_role else ""
    await ticket_channel.send(
        content=f"{user.mention} {staff_ping}".strip(),
        embeds=embeds,
        view=TicketControlView()
    )
    await interaction.followup.send(f"✅ Your application/ticket has been created: {ticket_channel.mention}", ephemeral=True)

class CloseWithReasonModal(discord.ui.Modal, title="Close Ticket With Reason"):
    reason = discord.ui.TextInput(
        label="Reason for closing",
        placeholder="Enter the reason for closing this ticket/application...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500
    )

    async def on_submit(self, interaction: discord.Interaction):
        reason_text = self.reason.value.strip()
        await interaction.response.send_message(
            f"🔒 Ticket closed by {interaction.user.mention}.\n**Reason:** {reason_text}\nGenerating transcript, notifying applicant, and deleting channel in 5 seconds..."
        )
        await generate_and_send_transcript(interaction.channel, interaction.user, reason=reason_text)
        await notify_applicant_on_close(interaction.channel, interaction.user, reason=reason_text)
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}: {reason_text}")
        except discord.Forbidden:
            await interaction.followup.send("❌ Bot lacks `Manage Channels` permission to delete this channel.")

class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="anz_ticket_close_btn")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"🔒 Closed by {interaction.user.mention}. Generating transcript, notifying applicant, and deleting channel in 5 seconds...")
        await generate_and_send_transcript(interaction.channel, interaction.user, reason=None)
        await notify_applicant_on_close(interaction.channel, interaction.user, reason=None)
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.Forbidden:
            await interaction.followup.send("❌ Bot lacks `Manage Channels` permission to delete this channel.")

    @discord.ui.button(label="Close With Reason", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="anz_ticket_close_reason_btn")
    async def close_with_reason(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CloseWithReasonModal())

    @discord.ui.button(label="Claim", emoji="🙋‍♂️", style=discord.ButtonStyle.success, custom_id="anz_ticket_claim_btn")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not has_bot_privileges(interaction.user):
            await interaction.response.send_message("❌ Only staff with **Bot Privileges** can claim tickets.", ephemeral=True)
            return

        button.disabled = True
        button.label = f"Claimed by {interaction.user.display_name}"
        await interaction.message.edit(view=self)
        await interaction.response.send_message(f"🙋‍♂️ {interaction.user.mention} has claimed this ticket/application and will be reviewing it shortly!")

# --- APPLICATION MODALS ---
class SeniorCareersModal(discord.ui.Modal, title="Senior Careers Application"):
    positions = discord.ui.TextInput(
        label="What position are you applying for?",
        placeholder="Instructor, Events, Comms, Marketing, Operations, Content Creator...",
        style=discord.TextStyle.short,
        required=True,
        max_length=300
    )
    experience = discord.ui.TextInput(
        label="Experience",
        placeholder="Provide your experience level and explain why you think you are a good fit for this role/promotion.",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1500
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        header_embed = discord.Embed(
            title="Air New Zealand Careers",
            description="Thank you for applying to Air New Zealand Careers. A member of staff will review your application shortly.",
            color=discord.Color.from_rgb(88, 101, 242)
        )
        header_embed.set_footer(text="Air New Zealand | Senior Careers")

        answers_embed = discord.Embed(
            description=(
                f"**What position are you applying for?**\n{self.positions.value}\n\n"
                f"**Experience**\n{self.experience.value}"
            ),
            color=discord.Color.from_rgb(88, 101, 242)
        )
        answers_embed.set_footer(text=f"Applicant: {interaction.user.display_name}")

        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="senior-app",
            embeds=[header_embed, answers_embed]
        )

class CareersModal(discord.ui.Modal, title="Careers Application"):
    positions = discord.ui.TextInput(
        label="What position are you applying for?",
        placeholder="ATC24 Pilot, Pilot [RP], ATC [RP], Ground Crew [RP]",
        style=discord.TextStyle.short,
        required=True,
        max_length=250
    )
    ptfs_minutes = discord.ui.TextInput(
        label="How many minutes do you have in PTFS?",
        placeholder="Only required if applying for a pilot role.",
        style=discord.TextStyle.short,
        required=False,
        max_length=100
    )
    atc24_exp = discord.ui.TextInput(
        label="Do you have experience on ATC24?",
        placeholder="Only required if applying for a pilot role. If yes, how experienced?",
        style=discord.TextStyle.short,
        required=False,
        max_length=250
    )
    attendance = discord.ui.TextInput(
        label="How often can you attend flights and events?",
        placeholder="Always / Often / Sometimes / Rarely / Unable to commit",
        style=discord.TextStyle.short,
        required=True,
        max_length=100
    )
    rules_agreement = discord.ui.TextInput(
        label="Rules Agreement (Yes / No)",
        placeholder="Do you agree to follow all rules, guidelines, and TOS while working under Air New Zealand?",
        style=discord.TextStyle.short,
        required=True,
        max_length=50
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        header_embed = discord.Embed(
            title="Air New Zealand Careers",
            description="Thank you for applying to Air New Zealand Careers. A member of staff will review your application shortly.",
            color=discord.Color.from_rgb(88, 101, 242)
        )
        header_embed.set_footer(text="Air New Zealand | Careers")

        mins_val = self.ptfs_minutes.value.strip() or "N/A"
        atc_val = self.atc24_exp.value.strip() or "N/A"

        answers_embed = discord.Embed(
            description=(
                f"**What position are you applying for?**\n{self.positions.value}\n\n"
                f"**How many minutes do you have in PTFS?**\n{mins_val}\n\n"
                f"**Do you have experience on ATC24?**\n{atc_val}\n\n"
                f"**How often can you attend flights and events?**\n{self.attendance.value}\n\n"
                f"**Rules Agreement**\n{self.rules_agreement.value}"
            ),
            color=discord.Color.from_rgb(88, 101, 242)
        )
        answers_embed.set_footer(text=f"Applicant: {interaction.user.display_name}")

        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="career-app",
            embeds=[header_embed, answers_embed]
        )

# --- PANEL BUTTON VIEWS ---
class SeniorCareersTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Apply", emoji="<:airnz_koru:1560418750631510146>", style=discord.ButtonStyle.primary, custom_id="anz_senior_careers_apply_btn")
    async def apply_senior(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SeniorCareersModal())

class CareersTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Apply", emoji="<:airnz_koru:1560418750631510146>", style=discord.ButtonStyle.primary, custom_id="anz_careers_apply_btn")
    async def apply_career(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CareersModal())

class SupportTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Ticket", style=discord.ButtonStyle.primary, custom_id="anz_support_open_btn")
    async def open_support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        support_embed = discord.Embed(
            title="Air New Zealand | Support",
            description=(
                f"Kia ora {interaction.user.mention}!\n\n"
                "Please describe your enquiry, suggestion, bug report, or conduct report in detail below.\n\n"
                "A member of our staff team will assist you as soon as possible."
            ),
            color=discord.Color.from_rgb(88, 101, 242)
        )
        support_embed.set_footer(text="Air New Zealand | ATC24")
        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="support",
            embeds=[support_embed]
        )

def build_senior_careers_embed() -> discord.Embed:
    return discord.Embed(
        title="Air New Zealand | Senior Careers",
        description=(
            "Apply here for the following positions.\n\n\n"
            "**__SENIOR CAREERS/PROMOTIONS__**\n\n\n"
            "Air New Zealand offers realistic company operations and promotion pathways. If you currently hold an entry level or intermediate position at Air New Zealand and are looking to take it to the next level, then this is the place for you.\n\n\n"
            "There are also other roles that require experience, including administrative roles and instructor roles.\n\n\n"
            "• Pilot/ATC/Ground Crew Instructor\n\n\n"
            "• Events Coordinator\n\n\n"
            "• Marketing Officer\n\n\n"
            "• Communications Officer\n\n\n"
            "• Operations Officer\n\n\n"
            "• Content Creator"
        ),
        color=discord.Color.from_rgb(88, 101, 242)
    )

def build_careers_embed() -> discord.Embed:
    return discord.Embed(
        title="Air New Zealand | Careers",
        description=(
            "If you are a new member, apply here for the following positions.\n\n\n"
            "Upon opening your ticket, expect a short questionnaire to ensure you are fit to perform in your position.\n\n\n\n"
            "**__RP CAREERS__**\n\n\n"
            "Air New Zealand hosts event flights within the server. These use the following roles.\n\n\n"
            "• Pilot\n\n\n"
            "• ATC\n\n\n"
            "• Ground Crew\n\n\n"
            "• Passenger\n\n\n\n"
            "**__ATC24 CAREERS__**\n\n\n"
            "Air New Zealand also has a scheduled flight system for ATC24 pilots. See #ℹ️atc24-info for more information.\n\n\n"
            "• ATC24 Pilot"
        ),
        color=discord.Color.from_rgb(88, 101, 242)
    )

def build_support_embed() -> discord.Embed:
    return discord.Embed(
        title="Air New Zealand | Support",
        description=(
            "Need assistance?\n\n\n"
            "Click the button below to open a ticket.\n\n\n\n"
            "----------------------------------------\n\n\n"
            "- Partnership Enquiries 🤝\n\n\n"
            "- Conduct Violation Reports ❗\n\n\n"
            "- Bug Reports 🛠️\n\n\n"
            "- Server Suggestions 💡\n\n\n"
            "- General Support and Enquiries ❓\n\n\n"
            "----------------------------------------\n\n\n\n"
            "Air New Zealand | ATC24 🇳🇿"
        ),
        color=discord.Color.from_rgb(88, 101, 242)
    )

# --- FULLY PERSISTENT STAFF REVIEW & FLIGHT BOARD VIEWS ---

class FlightReviewView(discord.ui.View):
    def __init__(self, flight_id: str, pilot_id: int):
        super().__init__(timeout=None)
        self.add_item(ApproveFlightButton(flight_id, pilot_id))
        self.add_item(DenyFlightButton(flight_id, pilot_id))

class ApproveFlightButton(discord.ui.Button):
    def __init__(self, flight_id: str, pilot_id: int):
        super().__init__(label="✅ Approve Flight", style=discord.ButtonStyle.success, custom_id=f"approve_flight:{flight_id}:{pilot_id}")
        self.flight_id = flight_id
        self.pilot_id = pilot_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()

        if not is_reviewer(interaction.user):
            await interaction.followup.send("❌ Permission denied. Requires 'ATC24 Flight Log Reviewing Officer' role!", ephemeral=True)
            return

        fid = self.flight_id
        f = flight_data.get(fid)
        if not f:
            await interaction.followup.send("❌ Flight record not found.", ephemeral=True)
            return

        completed_iso = discord.utils.utcnow().isoformat()
        f["status"] = "approved"
        f["completed_at"] = completed_iso
        
        base_payout = 500
        multiplier = 1.00
        
        guild = interaction.guild
        pilot_member = guild.get_member(self.pilot_id)
        
        if pilot_member:
            role_names = [r.name for r in pilot_member.roles]
            if "Koru Black" in role_names:
                multiplier = 1.60
            elif "Koru Platinum" in role_names:
                multiplier = 1.50
            elif "Koru Gold" in role_names:
                multiplier = 1.30
            elif "Koru Silver" in role_names:
                multiplier = 1.10

        payout = int(base_payout * multiplier)

        if self.pilot_id not in user_data:
            user_data[self.pilot_id] = get_default_user()
        
        p_stats = user_data[self.pilot_id]
        p_stats["airpoints"] = p_stats.get("airpoints", STARTING_AIRPOINTS) + payout
        p_stats["completed_flights"] = p_stats.get("completed_flights", 0) + 1

        history = p_stats.setdefault("flight_history", [])
        history.append({
            "flight_id": fid,
            "route": f.get("route", "Unknown"),
            "aircraft": f.get("aircraft", "Unknown"),
            "payout": payout,
            "date": completed_iso
        })
        if len(history) > 25:
            p_stats["flight_history"] = history[-25:]

        asyncio.create_task(save_data_to_cloud())

        view = self.view
        for item in view.children:
            item.disabled = True

        embed = interaction.message.embeds[0]
        embed.color = discord.Color.green()
        embed.set_footer(text=f"Approved by {interaction.user.display_name} • +{payout:,} Airpoints awarded ({int(multiplier*100)}% tier rate)")
        
        await interaction.message.edit(embed=embed, view=view)
        await interaction.followup.send(f"✅ Approved flight **{fid}** and awarded 🪙 **{payout:,} Airpoints™** to <@{self.pilot_id}>!")
        await update_flight_board(interaction.guild)

class DenyFlightButton(discord.ui.Button):
    def __init__(self, flight_id: str, pilot_id: int):
        super().__init__(label="❌ Deny Flight", style=discord.ButtonStyle.danger, custom_id=f"deny_flight:{flight_id}:{pilot_id}")
        self.flight_id = flight_id
        self.pilot_id = pilot_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()

        if not is_reviewer(interaction.user):
            await interaction.followup.send("❌ Permission denied. Requires 'ATC24 Flight Log Reviewing Officer' role!", ephemeral=True)
            return

        fid = self.flight_id
        f = flight_data.get(fid)
        if f:
            f["status"] = "available"
            f["pilot"] = 0
            f.pop("proof", None)
            f.pop("claimed_at", None)
            f.pop("warned_15m", None)
            asyncio.create_task(save_data_to_cloud())

        view = self.view
        for item in view.children:
            item.disabled = True

        embed = interaction.message.embeds[0]
        embed.color = discord.Color.red()
        embed.set_footer(text=f"Denied by {interaction.user.display_name} • Flight returned to board")
        
        await interaction.message.edit(embed=embed, view=view)
        await interaction.followup.send(f"❌ Denied flight **{fid}**. Flight has been reset to available on the board.")
        await update_flight_board(interaction.guild)


class LogFlightModal(discord.ui.Modal, title="Submit Flight Log"):
    proof_url = discord.ui.TextInput(
        label="Screenshot Proof URL",
        placeholder="Paste your image screenshot link here...",
        style=discord.TextStyle.short,
        required=True
    )

    def __init__(self, flight_id: str):
        super().__init__()
        self.flight_id = flight_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        fid = self.flight_id
        url = self.proof_url.value.strip()

        if fid not in flight_data:
            await interaction.followup.send(f"❌ Flight **{fid}** was not found.", ephemeral=True)
            return

        f = flight_data[fid]
        if f["status"] != "claimed" or f["pilot"] != interaction.user.id:
            await interaction.followup.send("❌ You do not have an active claim on this flight.", ephemeral=True)
            return

        f["status"] = "pending"
        f["proof"] = url
        asyncio.create_task(save_data_to_cloud())

        staff_channel = interaction.guild.get_channel(STAFF_REVIEW_CHANNEL_ID)
        if staff_channel:
            embed = discord.Embed(
                title="🛫 Flight Log Submission",
                description=f"**Flight:** {fid}\n**Route:** {f['route']}\n**Aircraft:** {f['aircraft']}\n**Pilot:** <@{interaction.user.id}>\n**Proof:** [View screenshot]({url})",
                color=discord.Color.blue(),
                timestamp=discord.utils.utcnow()
            )
            embed.set_image(url=url)
            embed.set_footer(text="Review submission below:")

            view = FlightReviewView(flight_id=fid, pilot_id=interaction.user.id)
            await staff_channel.send(embed=embed, view=view)

        await interaction.followup.send(f"✅ Your flight **{fid}** proof has been submitted to staff for review!", ephemeral=True)
        await update_flight_board(interaction.guild)

class LogFlightPromptView(discord.ui.View):
    def __init__(self, flight_id: str):
        super().__init__(timeout=None)
        self.add_item(LogFlightPromptButton(flight_id=flight_id))

class LogFlightPromptButton(discord.ui.Button):
    def __init__(self, flight_id: str):
        super().__init__(label="📸 Log This Flight", style=discord.ButtonStyle.success, custom_id=f"log_prompt_{flight_id}")
        self.flight_id = flight_id

    async def callback(self, interaction: discord.Interaction):
        modal = LogFlightModal(flight_id=self.flight_id)
        await interaction.response.send_modal(modal)


class ClaimFlightButton(discord.ui.Button):
    def __init__(self, flight_id: str):
        super().__init__(label=f"Claim {flight_id}", style=discord.ButtonStyle.primary, custom_id=f"claim_btn_{flight_id}")
        self.flight_id = flight_id

    async def callback(self, interaction: discord.Interaction):
        try:
            fid = self.flight_id
            if fid not in flight_data:
                await interaction.response.send_message(f"❌ Flight **{fid}** was not found.", ephemeral=True)
                return

            f = flight_data[fid]
            if f["status"] != "available":
                await interaction.response.send_message(f"❌ Flight **{fid}** is already claimed or no longer available.", ephemeral=True)
                return

            f["status"] = "claimed"
            f["pilot"] = interaction.user.id
            f["claimed_at"] = discord.utils.utcnow().isoformat()
            f["warned_15m"] = False

            asyncio.create_task(save_data_to_cloud())
            await update_flight_board(interaction.guild)

            dm_status = "📩 A full Dispatch Briefing (OFP) with the complete route string has been sent to your DMs!"
            try:
                briefing_embed = generate_dispatch_briefing(fid, f["route"], f["aircraft"], interaction.user)
                await interaction.user.send(embed=briefing_embed)
            except discord.Forbidden:
                dm_status = "⚠️ Could not DM your Dispatch Briefing (enable Server DMs in your privacy settings)."

            short_route = format_short_route(f["route"])
            view = LogFlightPromptView(flight_id=fid)
            
            await interaction.response.send_message(
                f"🎉 **Flight {fid} Claimed Successfully!**\n"
                f"Route: **{short_route}** | Aircraft: **{f['aircraft']}**\n"
                f"{dm_status}\n\n"
                f"When you finish your flight in PTFS, click the button below to submit your proof log:",
                view=view,
                ephemeral=True
            )
        except Exception as e:
            if not interaction.response.is_done():
                await interaction.response.send_message(f"⚠️ An error occurred: {e}", ephemeral=True)


class UnclaimFlightButton(discord.ui.Button):
    def __init__(self, flight_id: str, pilot_id: int):
        super().__init__(label=f"Unclaim {flight_id}", style=discord.ButtonStyle.secondary, custom_id=f"unclaim_btn_{flight_id}")
        self.flight_id = flight_id
        self.pilot_id = pilot_id

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        fid = self.flight_id
        f = flight_data.get(fid)
        if not f:
            await interaction.followup.send(f"❌ Flight **{fid}** was not found.", ephemeral=True)
            return

        if interaction.user.id != self.pilot_id and not has_bot_privileges(interaction.user):
            await interaction.followup.send("❌ You cannot unclaim someone else's flight (requires 'Bot Privileges' role).", ephemeral=True)
            return

        f["status"] = "available"
        f["pilot"] = 0
        f.pop("claimed_at", None)
        f.pop("warned_15m", None)
        await save_data_to_cloud()
        await update_flight_board(interaction.guild)
        await interaction.followup.send(f"✅ Flight **{fid}** has been unclaimed and returned to the board.", ephemeral=True)


class FlightBoardView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)


async def update_flight_board(guild: discord.Guild):
    if not board_config["channel_id"] or not board_config["message_id"]:
        return

    channel = guild.get_channel(board_config["channel_id"])
    if not channel:
        return

    try:
        message = await channel.fetch_message(board_config["message_id"])
    except (discord.NotFound, discord.HTTPException):
        return

    description = ""
    count = 0
    view = FlightBoardView()

    for fid, f in list(flight_data.items()):
        status = f["status"]
        short_route = format_short_route(f["route"])
        line = ""
        if status == "available":
            line = f"🟢 **{fid}** · {short_route} · {f['aircraft']} · Available\n"
            if len(view.children) < 25:
                view.add_item(ClaimFlightButton(flight_id=fid))
        elif status == "claimed":
            line = f"🟠 **{fid}** · {short_route} · {f['aircraft']} · Claimed by <@{f['pilot']}>\n"
            if len(view.children) < 25:
                view.add_item(UnclaimFlightButton(flight_id=fid, pilot_id=f["pilot"]))
        elif status == "pending":
            line = f"🔵 **{fid}** · {short_route} · {f['aircraft']} · Pending Verification\n"
        elif status in ["completed", "approved"]:
            line = f"✅ **{fid}** · {short_route} · {f['aircraft']} · Completed\n"

        if line:
            description += line
            count += 1

    if count == 0:
        description = "No active flights right now. Check back soon!"

    embed = discord.Embed(
        title="Air New Zealand | ATC24 Flight Board ✈️",
        description=description,
        color=discord.Color.blue(),
        timestamp=discord.utils.utcnow()
    )
    embed.set_footer(text="Claim a flight to receive the full SID/STAR route briefing via DM.")
    await message.edit(embed=embed, view=view)

# --- INTERACTIVE SHOP VIEWS & BUTTONS ---

class ShopDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Koru Bronze", description="1,000 Airpoints — Entry status tier", emoji="🥉", value="bronze"),
            discord.SelectOption(label="Koru Silver", description="2,500 Airpoints — +10% bonus & lounge access", emoji="🥈", value="silver"),
            discord.SelectOption(label="Koru Gold", description="5,000 Airpoints — +30% bonus", emoji="🥇", value="gold"),
            discord.SelectOption(label="Koru Platinum", description="10,000 Airpoints — +50% bonus & special access", emoji="✨", value="platinum"),
            discord.SelectOption(label="Koru Black", description="20,000 Airpoints — +60% bonus & dispatch permissions", emoji="🖤", value="black"),
        ]
        super().__init__(placeholder="🛍️ Select a Koru status tier to purchase...", min_values=1, max_values=1, options=options, custom_id="shop_tier_dropdown")

    async def callback(self, interaction: discord.Interaction):
        item_key = self.values[0]
        item_data = SHOP_ITEMS[item_key]
        price = item_data["price"]
        role_name = item_data["role_name"]

        user_id = interaction.user.id
        if user_id not in user_data:
            user_data[user_id] = get_default_user()

        current_bal = user_data[user_id].get("airpoints", STARTING_AIRPOINTS)

        if current_bal < price:
            await interaction.response.send_message(f"❌ Insufficient balance! Required: **🪙 {price:,}**, Balance: **🪙 {current_bal:,}**.", ephemeral=True)
            return

        role = discord.utils.get(interaction.guild.roles, name=role_name)
        if not role:
            await interaction.response.send_message(f"❌ Role `{role_name}` not found in server.", ephemeral=True)
            return

        if role in interaction.user.roles:
            await interaction.response.send_message(f"❌ You already own **{role_name}**!", ephemeral=True)
            return

        user_data[user_id]["airpoints"] = current_bal - price
        await save_data_to_cloud()

        try:
            await interaction.user.add_roles(role)
            await interaction.response.send_message(f"🎉 Successfully purchased **{role_name}** for **🪙 {price:,} Airpoints™**!", ephemeral=True)
        except discord.Forbidden:
            await interaction.response.send_message("⚠️ Points deducted, but bot lacks permissions to assign role.", ephemeral=True)

class ShopPersistentView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(ShopDropdown())


# --- INTERACTIVE ROUTE MODAL & VIEWS ---

class RouteManagementModal(discord.ui.Modal, title="Configure Route Procedure"):
    departure = discord.ui.TextInput(label="Departure ICAO", placeholder="e.g. IPPH", style=discord.TextStyle.short, required=True, max_length=10)
    arrival = discord.ui.TextInput(label="Arrival ICAO", placeholder="e.g. IRFD", style=discord.TextStyle.short, required=True, max_length=10)
    sid = discord.ui.TextInput(label="Departure SID", placeholder="SID procedure name", style=discord.TextStyle.short, required=True, max_length=50)
    via = discord.ui.TextInput(label="Transition / Waypoint", placeholder="Waypoint fix", style=discord.TextStyle.short, required=True, max_length=50)
    star = discord.ui.TextInput(label="Arrival STAR", placeholder="STAR procedure name", style=discord.TextStyle.short, required=True, max_length=50)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        dep = self.departure.value.upper().strip()
        arr = self.arrival.value.upper().strip()
        pair_key = f"{dep}-{arr}"
        
        fmc_string = f"{dep} {self.sid.value.upper()} {self.via.value.upper()} {self.star.value.upper()} {arr}"

        route_database[pair_key] = {
            "sid": self.sid.value.upper(),
            "via": self.via.value.upper(),
            "star": self.star.value.upper(),
            "string": fmc_string
        }
        await save_data_to_cloud()

        embed = discord.Embed(
            title="🗺️ Procedure Route Updated",
            description=f"Successfully saved optimal routing for **{pair_key}**!",
            color=discord.Color.green()
        )
        embed.add_field(name="FMC String", value=f"```\n{fmc_string}\n```", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)


class RouteManagerView(discord.ui.View):
    def __init__(self, pair_key: str, exists: bool):
        super().__init__(timeout=60)
        self.pair_key = pair_key
        
        if not exists:
            self.add_item(discord.ui.Button(label=f"➕ Add Route ({pair_key})", style=discord.ButtonStyle.success, custom_id="add_route_btn"))
        else:
            self.add_item(discord.ui.Button(label=f"✏️ Change Route ({pair_key})", style=discord.ButtonStyle.primary, custom_id="change_route_btn"))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_dispatcher(interaction.user):
            await interaction.response.send_message("❌ Dispatcher permission required.", ephemeral=True)
            return False
        await interaction.response.send_modal(RouteManagementModal())
        return True


# --- BACKGROUND TASKS ---
@tasks.loop(seconds=30)
async def auto_flight_cleanup():
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return

    now = discord.utils.utcnow()
    data_changed = False

    for fid, f in list(flight_data.items()):
        status = f.get("status")
        claimed_at_str = f.get("claimed_at")
        completed_at_str = f.get("completed_at")

        if status == "claimed" and claimed_at_str:
            try:
                claimed_time = datetime.fromisoformat(claimed_at_str)
                elapsed = now - claimed_time

                if elapsed >= timedelta(hours=2, minutes=45) and not f.get("warned_15m", False):
                    f["warned_15m"] = True
                    data_changed = True
                    pilot_id = f.get("pilot")
                    if pilot_id:
                        pilot_member = guild.get_member(pilot_id)
                        if pilot_member:
                            try:
                                await pilot_member.send(
                                    f"⏰ **15-Minute Flight Claim Warning!**\n"
                                    f"Your claim on flight **{fid}** (`{format_short_route(f.get('route', ''))}`) will automatically expire in **15 minutes**.\n"
                                    f"Please submit your screenshot proof log soon so you don't lose your claim!"
                                )
                            except discord.Forbidden:
                                pass

                if elapsed > timedelta(hours=3):
                    f["status"] = "available"
                    f["pilot"] = 0
                    f.pop("claimed_at", None)
                    f.pop("warned_15m", None)
                    data_changed = True
            except Exception:
                pass

        elif status in ["completed", "approved"] and completed_at_str:
            try:
                completed_time = datetime.fromisoformat(completed_at_str)
                if now - completed_time > timedelta(minutes=30):
                    del flight_data[fid]
                    data_changed = True
            except Exception:
                pass

    if data_changed:
        await save_data_to_cloud()

    await update_flight_board(guild)

@tasks.loop(hours=168)
async def weekly_announcement_reminder():
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return

    embed = discord.Embed(
        title="📢 Weekly Air New Zealand Admin Reminder",
        description="Kia ora Admins! This is your weekly reminder to post updates, server announcements, and weekly flight board highlights for the team.",
        color=discord.Color.teal(),
        timestamp=discord.utils.utcnow()
    )
    embed.set_footer(text="Air New Zealand ATC24 Automation")

    sent_count = 0
    for member in guild.members:
        if not member.bot and member.guild_permissions.administrator:
            try:
                await member.send(embed=embed)
                sent_count += 1
            except discord.Forbidden:
                pass

# --- EVENTS ---
@bot.event
async def on_ready():
    load_data_from_cloud()
    guild = discord.Object(id=GUILD_ID)
    bot.tree.copy_global_to(guild=guild)
    synced = await bot.tree.sync(guild=guild)
    
    if not auto_flight_cleanup.is_running():
        auto_flight_cleanup.start()
    if not weekly_announcement_reminder.is_running():
        weekly_announcement_reminder.start()
        
    print(f"✅ Bot active as {bot.user}! Synced {len(synced)} command(s).", flush=True)

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    if len(before.roles) < len(after.roles):
        verified_role = discord.utils.get(after.guild.roles, name=VERIFIED_ROLE_NAME)
        unverified_role = discord.utils.get(after.guild.roles, name=UNVERIFIED_ROLE_NAME)

        if verified_role and verified_role not in before.roles and verified_role in after.roles:
            if unverified_role and unverified_role in after.roles:
                try:
                    await after.remove_roles(unverified_role)
                except discord.Forbidden:
                    pass

# --- TICKET & PANEL SETUP COMMANDS ---
@bot.tree.command(name="setupcareers", description="Staff: Post the Senior Careers & Careers ticket panels in the careers channel")
async def setupcareers_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not has_bot_privileges(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'Bot Privileges' role!", ephemeral=True)
        return

    channel = interaction.guild.get_channel(CAREERS_CHANNEL_ID)
    if not channel:
        await interaction.followup.send(f"❌ Careers channel not found.", ephemeral=True)
        return

    await channel.send(embed=build_senior_careers_embed(), view=SeniorCareersTicketView())
    await channel.send(embed=build_careers_embed(), view=CareersTicketView())
    await interaction.followup.send(f"✅ Posted both Careers ticket panels in {channel.mention}!", ephemeral=True)

@bot.tree.command(name="setupsupport", description="Staff: Post the Support ticket panel in the support channel")
async def setupsupport_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not has_bot_privileges(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'Bot Privileges' role!", ephemeral=True)
        return

    channel = interaction.guild.get_channel(SUPPORT_CHANNEL_ID)
    if not channel:
        await interaction.followup.send(f"❌ Support channel not found.", ephemeral=True)
        return

    await channel.send(embed=build_support_embed(), view=SupportTicketView())
    await interaction.followup.send(f"✅ Posted the Support ticket panel in {channel.mention}!", ephemeral=True)

# --- USER & ACCOUNT COMMANDS ---
@bot.tree.command(name="link", description="Link your Roblox username to your Discord account")
@app_commands.describe(roblox_username="Your exact Roblox username")
async def link_cmd(interaction: discord.Interaction, roblox_username: str):
    await interaction.response.defer()

    user_id = interaction.user.id
    if user_id not in user_data:
        user_data[user_id] = get_default_user(roblox_username)
    else:
        user_data[user_id]["roblox_username"] = roblox_username

    await save_data_to_cloud()

    verified_role = discord.utils.get(interaction.guild.roles, name=VERIFIED_ROLE_NAME)
    unverified_role = discord.utils.get(interaction.guild.roles, name=UNVERIFIED_ROLE_NAME)

    try:
        if verified_role:
            await interaction.user.add_roles(verified_role)
        if unverified_role and unverified_role in interaction.user.roles:
            await interaction.user.remove_roles(unverified_role)
    except discord.Forbidden:
        pass

    await interaction.followup.send(f"✅ Linked account to Roblox user **{roblox_username}**!")

@bot.tree.command(name="daily", description="Claim your daily Airpoints™ check-in bonus and build your streak")
async def daily_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    user_id = interaction.user.id

    if user_id not in user_data:
        user_data[user_id] = get_default_user()

    stats = user_data[user_id]
    now = discord.utils.utcnow()
    last_daily_str = stats.get("last_daily")
    streak = stats.get("daily_streak", 0)

    if last_daily_str:
        try:
            last_daily = datetime.fromisoformat(last_daily_str)
            elapsed = now - last_daily
            if elapsed < timedelta(hours=24):
                remaining = timedelta(hours=24) - elapsed
                hours, remainder = divmod(int(remaining.total_seconds()), 3600)
                minutes, _ = divmod(remainder, 60)
                await interaction.followup.send(
                    f"⏳ You have already claimed your daily Airpoints™! Come back in **{hours}h {minutes}m**.",
                    ephemeral=True
                )
                return
            elif elapsed <= timedelta(hours=48):
                streak += 1
            else:
                streak = 1
        except Exception:
            streak = 1
    else:
        streak = 1

    streak_bonus = min((streak - 1) * 25, 250)
    total_reward = 150 + streak_bonus

    stats["airpoints"] = stats.get("airpoints", STARTING_AIRPOINTS) + total_reward
    stats["last_daily"] = now.isoformat()
    stats["daily_streak"] = streak
    await save_data_to_cloud()

    embed = discord.Embed(
        title="🎁 Daily Pilot Check-In",
        description=f"Kia ora <@{user_id}>! You claimed **🪙 {total_reward:,} Airpoints™**!",
        color=discord.Color.green()
    )
    embed.add_field(name="Current Streak", value=f"🔥 {streak} day(s)", inline=True)
    embed.add_field(name="Streak Bonus", value=f"+🪙 {streak_bonus:,}", inline=True)
    embed.add_field(name="New Balance", value=f"🪙 {stats['airpoints']:,}", inline=True)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="logbook", description="View your pilot career flight logbook and recent flights")
async def logbook_cmd(interaction: discord.Interaction, user: discord.Member = None):
    await interaction.response.defer()
    target = user or interaction.user
    stats = user_data.get(target.id, get_default_user())

    history = stats.get("flight_history", [])
    completed_count = stats.get("completed_flights", len(history))
    roblox = stats.get("roblox_username", "Unlinked")

    if history:
        aircraft_counts = Counter(entry.get("aircraft", "Unknown") for entry in history)
        fav_aircraft = aircraft_counts.most_common(1)[0][0]
    else:
        fav_aircraft = "None yet"

    embed = discord.Embed(
        title=f"📖 Pilot Logbook — {target.display_name}",
        description=f"**Roblox Pilot:** `{roblox}`",
        color=discord.Color.blue()
    )
    embed.add_field(name="Completed Flights", value=f"✈️ {completed_count}", inline=True)
    embed.add_field(name="Favorite Aircraft", value=f"🛩️ {fav_aircraft}", inline=True)
    embed.add_field(name="Airpoints™ Balance", value=f"🪙 {stats.get('airpoints', STARTING_AIRPOINTS):,}", inline=True)

    if history:
        recent_lines = []
        for entry in reversed(history[-5:]):
            recent_lines.append(
                f"• **{entry.get('flight_id')}** | `{entry.get('route')}` ({entry.get('aircraft')}) — +🪙 {entry.get('payout', 0):,}"
            )
        embed.add_field(name="Recent Logged Flights (Last 5)", value="\n".join(recent_lines), inline=False)
    else:
        embed.add_field(name="Recent Logged Flights", value="No flights logged yet. Claim a flight on the board to get started!", inline=False)

    await interaction.followup.send(embed=embed)

@bot.tree.command(name="leaderboard", description="View the top 10 Air New Zealand pilots by Airpoints™")
async def leaderboard_cmd(interaction: discord.Interaction):
    await interaction.response.defer()

    if not user_data:
        await interaction.followup.send("No pilot records found yet!")
        return

    sorted_pilots = sorted(
        user_data.items(),
        key=lambda item: item[1].get("airpoints", STARTING_AIRPOINTS),
        reverse=True
    )[:10]

    lines = []
    medals = ["🥇", "🥈", "🥉"]
    for idx, (uid, stats) in enumerate(sorted_pilots):
        rank_icon = medals[idx] if idx < 3 else f"**#{idx + 1}**"
        pts = stats.get("airpoints", STARTING_AIRPOINTS)
        flights = stats.get("completed_flights", len(stats.get("flight_history", [])))
        lines.append(f"{rank_icon} <@{uid}> — **🪙 {pts:,}** Airpoints™ · ✈️ {flights} flights")

    embed = discord.Embed(
        title="🏆 Air New Zealand | Top Pilots Leaderboard",
        description="\n".join(lines),
        color=discord.Color.gold(),
        timestamp=discord.utils.utcnow()
    )
    embed.set_footer(text="Fly routes and use /daily to climb the ranks!")
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="airpoints", description="Check your Airpoints™ balance and stats")
async def airpoints_cmd(interaction: discord.Interaction, user: discord.Member = None):
    await interaction.response.defer()
    target = user or interaction.user
    stats = user_data.get(target.id, {})

    points = stats.get("airpoints", STARTING_AIRPOINTS)
    roblox = stats.get("roblox_username", "Unlinked")
    mins = stats.get("logged_minutes", 0)

    embed = discord.Embed(title=f"💳 Airpoints™ Account — {target.display_name}", color=discord.Color.teal())
    embed.add_field(name="Roblox User", value=roblox, inline=True)
    embed.add_field(name="Airpoints™", value=f"🪙 {points:,}", inline=True)
    embed.add_field(name="Logged Flight Time", value=f"⏱️ {mins} mins", inline=True)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="addairpoints", description="Staff: Add Airpoints™ to a user")
@app_commands.describe(user="Target pilot", amount="Amount of Airpoints to grant")
async def addairpoints_cmd(interaction: discord.Interaction, user: discord.Member, amount: int):
    await interaction.response.defer()
    if not has_bot_privileges(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'Bot Privileges' role!", ephemeral=True)
        return

    if user.id not in user_data:
        user_data[user.id] = get_default_user()

    user_data[user.id]["airpoints"] = user_data[user.id].get("airpoints", STARTING_AIRPOINTS) + amount
    await save_data_to_cloud()
    await interaction.followup.send(f"✅ Added **🪙 {amount:,} Airpoints™** to <@{user.id}>.")

# --- SHOP & BUY COMMANDS ---
@bot.tree.command(name="shop", description="View the Koru Airpoints™ shop and status benefits")
async def shop_cmd(interaction: discord.Interaction):
    await interaction.response.defer()

    if interaction.channel_id != SHOP_CHANNEL_ID:
        await interaction.followup.send(f"❌ You can only use this command in <#{SHOP_CHANNEL_ID}>!", ephemeral=True)
        return

    embed = discord.Embed(
        title="🛍️ Air New Zealand | Koru Status Shop",
        description="Spend your **Airpoints™** to buy permanent status tiers and boost payout multipliers!",
        color=discord.Color.gold()
    )

    for key, item in SHOP_ITEMS.items():
        embed.add_field(
            name=f"{item['role_name']} — 🪙 {item['price']:,} Airpoints",
            value=f"{item['desc']}",
            inline=False
        )

    embed.set_footer(text="Select a tier from the dropdown menu below to purchase instantly.")
    await interaction.followup.send(embed=embed, view=ShopPersistentView())

@bot.tree.command(name="buy", description="Purchase a Koru status tier from the shop")
@app_commands.describe(item="Choose status tier (bronze, silver, gold, platinum, black)")
async def buy_cmd(interaction: discord.Interaction, item: str):
    await interaction.response.defer()

    item_key = item.lower().strip()
    if item_key not in SHOP_ITEMS:
        await interaction.followup.send("❌ Invalid choice. Pick from: `bronze`, `silver`, `gold`, `platinum`, `black`.", ephemeral=True)
        return

    item_data = SHOP_ITEMS[item_key]
    price = item_data["price"]
    role_name = item_data["role_name"]

    user_id = interaction.user.id
    if user_id not in user_data:
        user_data[user_id] = get_default_user()

    current_bal = user_data[user_id].get("airpoints", STARTING_AIRPOINTS)

    if current_bal < price:
        await interaction.followup.send(f"❌ Insufficient balance! Required: **🪙 {price:,}**, Balance: **🪙 {current_bal:,}**.", ephemeral=True)
        return

    role = discord.utils.get(interaction.guild.roles, name=role_name)
    if not role:
        await interaction.followup.send(f"❌ Role `{role_name}` not found in server.", ephemeral=True)
        return

    if role in interaction.user.roles:
        await interaction.followup.send(f"❌ You already own **{role_name}**!", ephemeral=True)
        return

    user_data[user_id]["airpoints"] = current_bal - price
    await save_data_to_cloud()

    try:
        await interaction.user.add_roles(role)
        await interaction.followup.send(f"🎉 Purchased **{role_name}** for **🪙 {price:,} Airpoints™**!", ephemeral=True)
    except discord.Forbidden:
        await interaction.followup.send("⚠️ Points deducted, but bot lacks permissions to assign role.")

# --- ROUTE & PROCEDURE MANAGEMENT ---
@bot.tree.command(name="routes", description="Dispatcher: View or manage optimal SID/STAR procedure route pairs")
@app_commands.describe(departure="Departure ICAO (e.g. IPPH)", arrival="Arrival ICAO (e.g. IRFD)")
async def routes_cmd(interaction: discord.Interaction, departure: str, arrival: str):
    await interaction.response.defer(ephemeral=True)
    dep = departure.upper().strip()
    arr = arrival.upper().strip()
    pair_key = f"{dep}-{arr}"

    exists = pair_key in route_database
    embed = discord.Embed(
        title=f"🗺️ Route Procedure — {pair_key}",
        color=discord.Color.blue()
    )

    if exists:
        r_data = route_database[pair_key]
        embed.description = f"**Current FMC Route String:**\n```\n{r_data['string']}\n```"
        embed.set_footer(text="Click the button below to modify this route.")
    else:
        embed.description = f"⚠️ No optimal route procedure has been configured for **{pair_key}** yet."
        embed.set_footer(text="Click the button below to add this route.")

    view = RouteManagerView(pair_key=pair_key, exists=exists)
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)

@bot.tree.command(name="addroute", description="Dispatcher: Define or update the optimal SID/STAR procedure for a route pair")
@app_commands.describe(
    departure="Departure ICAO (e.g. IPPH)",
    arrival="Arrival ICAO (e.g. IRFD)",
    sid="Departure SID procedure name",
    via="Transition / Waypoint fix",
    star="Arrival STAR procedure name"
)
async def addroute_cmd(interaction: discord.Interaction, departure: str, arrival: str, sid: str, via: str, star: str):
    await interaction.response.defer()
    if not is_dispatcher(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'ATC24 Flight Dispatcher' role!", ephemeral=True)
        return

    dep = departure.upper().strip()
    arr = arrival.upper().strip()
    pair_key = f"{dep}-{arr}"
    
    fmc_string = f"{dep} {sid.upper()} {via.upper()} {star.upper()} {arr}"

    route_database[pair_key] = {
        "sid": sid.upper(),
        "via": via.upper(),
        "star": star.upper(),
        "string": fmc_string
    }

    await save_data_to_cloud()

    embed = discord.Embed(
        title="🗺️ Procedure Route Saved",
        description=f"Successfully updated optimal routing for **{pair_key}**!",
        color=discord.Color.green()
    )
    embed.add_field(name="Generated FMC String", value=f"```\n{fmc_string}\n```", inline=False)
    await interaction.followup.send(embed=embed)

# --- FLIGHT MANAGEMENT & PLANNING ---
@bot.tree.command(name="boardsetup", description="Staff: Initialize the interactive flight board in this channel")
async def boardsetup_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not has_bot_privileges(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'Bot Privileges' role!", ephemeral=True)
        return

    embed = discord.Embed(title="Air New Zealand | ATC24 Flight Board ✈️", description="Initializing...", color=discord.Color.blue())
    msg = await interaction.channel.send(embed=embed)
    board_config["channel_id"] = interaction.channel_id
    board_config["message_id"] = msg.id
    await save_data_to_cloud()
    await update_flight_board(interaction.guild)
    await interaction.followup.send("✅ Flight board setup complete and saved to cloud!", ephemeral=True)

@bot.tree.command(name="flightadd", description="Dispatcher: Add a flight to the flight board")
@app_commands.describe(flight_id="Flight callsign (e.g. ANZ123)", route="Route details or pair (e.g. IPPH-IRFD)", aircraft="Aircraft type")
async def flightadd_cmd(interaction: discord.Interaction, flight_id: str, route: str, aircraft: str):
    await interaction.response.defer()
    if not is_dispatcher(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'ATC24 Flight Dispatcher' role!", ephemeral=True)
        return

    fid = flight_id.upper()
    optimized_route = resolve_optimal_route(route)

    flight_data[fid] = {
        "route": optimized_route,
        "aircraft": aircraft,
        "status": "available",
        "pilot": None
    }
    await save_data_to_cloud()
    await update_flight_board(interaction.guild)
    await interaction.followup.send(f"✅ Flight **{fid}** (`{format_short_route(optimized_route)}`) added to the board! Full route saved for pilot DM: `{optimized_route}`")

@bot.tree.command(name="flightremove", description="Dispatcher: Remove a flight from the flight board")
@app_commands.describe(flight_id="Flight callsign to remove")
async def flightremove_cmd(interaction: discord.Interaction, flight_id: str):
    await interaction.response.defer()
    if not is_dispatcher(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'ATC24 Flight Dispatcher' role!", ephemeral=True)
        return

    fid = flight_id.upper()
    if fid in flight_data:
        del flight_data[fid]
        await save_data_to_cloud()
        await update_flight_board(interaction.guild)
        await interaction.followup.send(f"✅ Flight **{fid}** removed.")
    else:
        await interaction.followup.send("❌ Flight ID not found.", ephemeral=True)

@bot.tree.command(name="logflight", description="Open your active claimed flight logging prompt to submit proof")
async def logflight_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    user_id = interaction.user.id
    active_fid = None

    for fid, f in flight_data.items():
        if f.get("status") == "claimed" and f.get("pilot") == user_id:
            active_fid = fid
            break

    if not active_fid:
        await interaction.followup.send("❌ You do not currently have an active claimed flight on the board.", ephemeral=True)
        return

    view = LogFlightPromptView(flight_id=active_fid)
    await interaction.followup.send(f"📸 Click the button below to submit your proof log for active flight **{active_fid}**:", view=view, ephemeral=True)

@bot.tree.command(name="createflightplan", description="Submit a roleplay flight plan (auto-fills saved SID/STAR procedures)")
@app_commands.describe(callsign="Flight Callsign", aircraft="Aircraft Type", route="Airport pair (e.g. IPPH-IRFD) or custom route", rules="IFR or VFR")
async def createflightplan_cmd(interaction: discord.Interaction, callsign: str, aircraft: str, route: str, rules: str):
    await interaction.response.defer()

    channel = bot.get_channel(FLIGHT_PLANNER_CHANNEL_ID) or interaction.channel
    resolved_route = resolve_optimal_route(route)

    embed = discord.Embed(title=f"📋 Flight Plan — {callsign.upper()}", color=discord.Color.dark_blue())
    embed.add_field(name="Pilot", value=interaction.user.mention, inline=True)
    embed.add_field(name="Callsign", value=callsign.upper(), inline=True)
    embed.add_field(name="Aircraft", value=aircraft, inline=True)
    embed.add_field(name="Flight Rules", value=rules.upper(), inline=True)
    embed.add_field(name="Route String", value=f"```\n{resolved_route}\n```", inline=False)
    embed.set_footer(text="Filed via ANZ ATC24 Flight Planner")

    await channel.send(embed=embed)
    await interaction.followup.send(f"✅ Flight plan posted to {channel.mention}!")

# --- SQUAWK & UTILITIES ---
@bot.tree.command(name="squawk", description="Generate a valid 4-digit ATC transponder squawk code")
@app_commands.describe(callsign="Optional flight callsign (e.g. ANZ123)")
async def squawk_cmd(interaction: discord.Interaction, callsign: str = None):
    if interaction.channel_id != SQUAWK_CHANNEL_ID:
        await interaction.response.send_message(f"❌ You can only use `/squawk` in <#{SQUAWK_CHANNEL_ID}>!", ephemeral=True)
        return

    code = generate_squawk_code()
    title_text = f"📡 Squawk Assignment — {callsign.upper()}" if callsign else "📡 ATC Transponder Squawk Code"

    embed = discord.Embed(
        title=title_text,
        description=f"Assigned Squawk Code: **`{code}`**",
        color=discord.Color.dark_teal(),
        timestamp=discord.utils.utcnow()
    )
    embed.add_field(name="Pilot", value=interaction.user.mention, inline=True)
    embed.set_footer(text="Set transponder to ALT / Mode C on departure.")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="newguy", description="Get starter guides for new pilots")
async def newguy_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    embed = discord.Embed(
        title="✈️ Welcome to Air New Zealand ATC24!",
        description="Here is how to get started:\n1. Link account: `/link <roblox_username>`\n2. Claim routes on the `#flight-board`\n3. Earn Airpoints™ via flights & `/daily`, then purchase Koru status ranks via `/shop`!",
        color=discord.Color.green()
    )
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="remindunlinked", description="Staff: Remind unlinked members to run /link")
async def remindunlinked_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if not has_bot_privileges(interaction.user):
        await interaction.followup.send("❌ Permission denied. Requires 'Bot Privileges' role!", ephemeral=True)
        return

    unverified_role = discord.utils.get(interaction.guild.roles, name=UNVERIFIED_ROLE_NAME)
    if not unverified_role:
        await interaction.followup.send("❌ Unverified role not found.", ephemeral=True)
        return

    sent_count = 0
    for member in unverified_role.members:
        if not member.bot:
            try:
                await member.send(
                    f"Kia ora **{member.display_name}**! Welcome to **{interaction.guild.name}**.\n"
                    f"Please run the `/link <roblox_username>` command in the server to verify your account and get started!"
                )
                sent_count += 1
                await asyncio.sleep(1)
            except discord.Forbidden:
                pass

    await interaction.followup.send(f"📢 Reminder successfully sent to **{sent_count}** unlinked member(s) via DM.", ephemeral=True)


# --- LOCAL PC ENTRYPOINT ---
if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("DISCORD_TOKEN is not set. Add it to your .env file or PC environment variables.")

    retry_delay = 60
    while True:
        try:
            bot.run(TOKEN)
            break
        except discord.errors.HTTPException as e:
            if e.status == 429:
                print(f"Rate limited by Discord. Waiting {retry_delay} seconds before retrying...", flush=True)
                time.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 900)
            else:
                raise
        except KeyboardInterrupt:
            print("Bot stopped by user.", flush=True)
            break
