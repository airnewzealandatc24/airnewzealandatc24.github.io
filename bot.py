import os
import time
import json
import random
import asyncio
import io
import requests
import discord
from discord.ext import commands, tasks
from discord import app_commands
from datetime import datetime, timezone, timedelta
from collections import Counter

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

    async def setup_hook(self):
        self.add_view(SeniorCareersTicketView())
        self.add_view(CareersTicketView())
        self.add_view(SupportTicketView())
        self.add_view(TicketControlView())
        self.add_view(ShopPersistentView())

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
import asyncio
import calendar
import io
import json
import os
import random
from collections import Counter
from datetime import datetime, time as dt_time, timedelta, timezone

import discord
from aiohttp import web
from discord import app_commands
from discord.ext import commands, tasks
import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# --- CONFIGURATION ---
TOKEN = os.getenv("DISCORD_TOKEN")
JSONBIN_BIN_ID = os.getenv("JSONBIN_BIN_ID", "6ae1812eac6210605a581731")
JSONBIN_API_KEY = os.getenv("JSONBIN_API_KEY")
JSONBIN_ACCESS_KEY = os.getenv("JSONBIN_ACCESS_KEY", JSONBIN_API_KEY)
JSONBIN_MASTER_KEY = os.getenv("JSONBIN_MASTER_KEY", JSONBIN_API_KEY)

JSONBIN_URL = f"https://api.jsonbin.io/v3/b/{JSONBIN_BIN_ID}"
HEADERS = {
    "Content-Type": "application/json",
    "X-Master-Key": JSONBIN_MASTER_KEY or "",
}
READ_HEADERS = {
    "Content-Type": "application/json",
    "X-Access-Key": JSONBIN_ACCESS_KEY or "",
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

TICKET_CATEGORY_ID = 1586155552755556383
QUOTA_REVIEW_CHANNEL_ID = 1586151469810327685

VERIFIED_ROLE_NAME = "Verified"
UNVERIFIED_ROLE_NAME = "Unverified"
STARTING_AIRPOINTS = 1000
MONTHLY_QUOTA_TARGET = 2

# Role Names
ROLE_CEO = "CEO"
ROLE_COO = "COO"
ROLE_OPS = "Operations Officer"
ROLE_EVENTS = "Events Manager"
ROLE_INTERNAL = "Internal Relations"
ROLE_RECRUITMENT = "Recruitment Department"
ROLE_ATC24_PILOT = "ATC24 Pilot"

EXEC_ROLES = {ROLE_CEO, ROLE_COO}
GROUP_FLIGHT_ROLES = {ROLE_CEO, ROLE_COO, ROLE_OPS, ROLE_EVENTS}

PRIORITY_EMOJIS = {
    "High": "🔴",
    "Normal": "🟡",
    "Low": "🟢",
}

SHOP_ITEMS = {
    "bronze": {"price": 1000, "role_name": "Koru Bronze", "desc": "Entry status tier."},
    "silver": {"price": 2500, "role_name": "Koru Silver", "desc": "+10% Airpoints bonus & Lounge Access."},
    "gold": {"price": 5000, "role_name": "Koru Gold", "desc": "+30% Airpoints bonus."},
    "platinum": {"price": 10000, "role_name": "Koru Platinum", "desc": "+50% Airpoints bonus & Special Access."},
    "black": {"price": 20000, "role_name": "Koru Black", "desc": "+60% Airpoints bonus & Direct Dispatch permissions."},
}

# In-Memory Storage & Route Database
user_data = {}
flight_data = {}
route_database = {}
group_flights_data = {}
board_config = {"channel_id": BOARD_CHANNEL_ID, "message_id": None}


PUBLIC_FLIGHT_STATUSES = {
    "available": "Available",
    "claimed": "Claimed",
    "pending": "Pending verification",
    "completed": "Completed",
    "approved": "Completed",
}
FLIGHT_API_ALLOWED_ORIGINS = {
    origin.strip()
    for origin in os.getenv(
        "FLIGHT_API_ALLOWED_ORIGINS",
        "https://airnewzealandatc24.github.io,http://127.0.0.1:8765,http://localhost:8765",
    ).split(",")
    if origin.strip()
}


def create_flight_api_app() -> web.Application:
    async def list_flights(request: web.Request) -> web.Response:
        origin = request.headers.get("Origin")
        headers = {"Cache-Control": "no-store", "Vary": "Origin"}
        if origin in FLIGHT_API_ALLOWED_ORIGINS:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"

        if JSONBIN_BIN_ID and (JSONBIN_ACCESS_KEY or JSONBIN_MASTER_KEY):
            try:
                read_headers = (
                    {"X-Access-Key": JSONBIN_ACCESS_KEY}
                    if JSONBIN_ACCESS_KEY
                    else {"X-Master-Key": JSONBIN_MASTER_KEY}
                )
                res = await asyncio.to_thread(
                    requests.get,
                    f"{JSONBIN_URL}/latest",
                    headers=read_headers,
                    timeout=10,
                )
                if res.status_code == 200:
                    record = res.json().get("record", {})
                    if isinstance(record.get("flights"), dict):
                        flight_data.clear()
                        flight_data.update(record["flights"])
            except Exception as e:
                print(f"Flight API JSONBin refresh error: {e}", flush=True)

        flights = []
        for flight_id, flight in flight_data.items():
            status = PUBLIC_FLIGHT_STATUSES.get(flight.get("status", "available"))
            if not status:
                continue

            route_parts = (
                str(flight.get("route", ""))
                .upper()
                .replace("->", " ")
                .replace("→", " ")
                .replace("-", " ")
                .split()
            )
            route = (
                f"{route_parts[0]} → {route_parts[-1]}"
                if len(route_parts) >= 2
                else " ".join(route_parts) or "Unknown route"
            )
            flights.append(
                {
                    "flight": str(flight_id),
                    "route": route,
                    "aircraft": str(flight.get("aircraft", "Unknown")),
                    "status": status,
                }
            )

        return web.json_response(
            {
                "flights": flights,
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            },
            headers=headers,
        )

    async def options(request: web.Request) -> web.Response:
        origin = request.headers.get("Origin")
        headers = {"Cache-Control": "no-store", "Vary": "Origin"}
        if origin in FLIGHT_API_ALLOWED_ORIGINS:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        return web.Response(headers=headers)

    app = web.Application()
    app.router.add_get("/api/flights", list_flights)
    app.router.add_options("/api/flights", options)
    return app


def current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


# --- HELPER FUNCTIONS & PERMISSION CHECKS ---
def get_default_user(roblox_username="Unlinked"):
    return {
        "roblox_username": roblox_username,
        "baseline_minutes": None,
        "logged_minutes": 0,
        "airpoints": STARTING_AIRPOINTS,
        "completed_flights": 0,
        "monthly_flights": {},  # {"YYYY-MM": count}
        "flight_history": [],
        "last_daily": None,
        "daily_streak": 0,
    }


def ensure_user_record(user_id: int) -> dict:
    if user_id not in user_data:
        user_data[user_id] = get_default_user()
    u = user_data[user_id]
    u.setdefault("monthly_flights", {})
    u.setdefault("flight_history", [])
    u.setdefault("completed_flights", 0)
    u.setdefault("airpoints", STARTING_AIRPOINTS)
    return u


def get_monthly_flight_count(user_id: int, month_key: str | None = None) -> int:
    m = month_key or current_month_key()
    u = user_data.get(user_id)
    if not u:
        return 0
    monthly = u.get("monthly_flights", {})
    if m in monthly:
        return int(monthly[m])
    # Fallback to counting matching YYYY-MM entries in flight_history if present
    hist_count = sum(
        1 for entry in u.get("flight_history", [])
        if str(entry.get("date", "")).startswith(m)
    )
    return hist_count


def add_monthly_flight(user_id: int, amount: int = 1, month_key: str | None = None) -> int:
    m = month_key or current_month_key()
    u = ensure_user_record(user_id)
    current = get_monthly_flight_count(user_id, m)
    u["monthly_flights"][m] = max(0, current + amount)
    return u["monthly_flights"][m]


def is_exec_or_admin(member: discord.Member) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    return any(r.name in EXEC_ROLES for r in member.roles)


def can_manage_group_flights(member: discord.Member) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
        return True
    return any(r.name in GROUP_FLIGHT_ROLES for r in member.roles)


def is_atc24_pilot(member: discord.Member) -> bool:
    return any(r.name == ROLE_ATC24_PILOT for r in member.roles)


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
        pair_key = f"{parts[0]}-{parts[-1]}"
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
        timestamp=discord.utils.utcnow(),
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
    global user_data, flight_data, route_database, group_flights_data, board_config
    if not JSONBIN_BIN_ID or not (JSONBIN_ACCESS_KEY or JSONBIN_MASTER_KEY):
        print("⚠️ JSONBin credentials missing! Starting with empty data.", flush=True)
        return
    try:
        read_headers = (
            {"X-Access-Key": JSONBIN_ACCESS_KEY}
            if JSONBIN_ACCESS_KEY
            else {"X-Master-Key": JSONBIN_MASTER_KEY}
        )
        res = requests.get(f"{JSONBIN_URL}/latest", headers=read_headers, timeout=10)
        if res.status_code == 200:
            record = res.json().get("record", {})
            raw_users = record.get("users", {})
            user_data = {int(k): v for k, v in raw_users.items()}
            flight_data = record.get("flights", {})
            route_database = record.get("routes", {})
            group_flights_data = record.get("group_flights", {})
            saved_board = record.get("board_config")
            if saved_board and isinstance(saved_board, dict):
                board_config["channel_id"] = saved_board.get("channel_id", BOARD_CHANNEL_ID)
                board_config["message_id"] = saved_board.get("message_id")
            print("✅ Data, Routes, Group Flights & Board Config loaded from JSONBin!", flush=True)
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
            "group_flights": group_flights_data,
            "board_config": board_config,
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


# --- FLIGHT BOARD RENDERER ---
async def update_flight_board(guild: discord.Guild | None):
    if not guild:
        return
    ch_id = board_config.get("channel_id") or BOARD_CHANNEL_ID
    msg_id = board_config.get("message_id")
    channel = guild.get_channel(ch_id)
    if not channel or not msg_id:
        return
    try:
        msg = await channel.fetch_message(msg_id)
    except discord.NotFound:
        return

    lines = []
    for fid, f in flight_data.items():
        status = f.get("status", "available")
        route = format_short_route(f.get("route", "N/A"))
        ac = f.get("aircraft", "N/A")
        pilot_id = f.get("pilot")
        if status == "available":
            lines.append(f"🟢 **`{fid}`** | {route} | `{ac}` — *Available*")
        elif status == "claimed":
            lines.append(f"🟡 **`{fid}`** | {route} | `{ac}` — Claimed by <@{pilot_id}>")
        elif status == "pending":
            lines.append(f"🔵 **`{fid}`** | {route} | `{ac}` — Pending Review (<@{pilot_id}>)")
        elif status == "approved":
            lines.append(f"✅ **`{fid}`** | {route} | `{ac}` — Completed (<@{pilot_id}>)")

    embed = discord.Embed(
        title="🛫 Air New Zealand | ATC24 Flight Board",
        description="\n".join(lines) if lines else "*No flights currently scheduled on the board.*",
        color=discord.Color.teal(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text=f"Only @{ROLE_ATC24_PILOT} members can claim flights.")
    await msg.edit(embed=embed)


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
            timestamp=discord.utils.utcnow(),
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
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Closed By", value=closed_by.display_name, inline=True)
    if reason:
        embed.add_field(name="Reason", value=reason, inline=False)
    embed.set_footer(text="Air New Zealand | ATC24")

    try:
        await applicant.send(embed=embed)
    except discord.Forbidden:
        pass


async def open_ticket_with_embeds(
    interaction: discord.Interaction,
    prefix: str,
    embeds: list[discord.Embed],
    priority: str = "Normal",
    handler_text: str | None = None,
):
    guild = interaction.guild
    user = interaction.user
    p_emoji = PRIORITY_EMOJIS.get(priority, "🟡")

    safe_name = "".join(c for c in user.name.lower() if c.isalnum() or c in "-_")[:20] or "member"
    channel_name = f"{p_emoji}-{prefix}-{safe_name}"[:90]

    for ch in guild.text_channels:
        if ch.name.endswith(f"-{prefix}-{safe_name}") and ch.category_id == TICKET_CATEGORY_ID:
            await interaction.followup.send(f"❌ You already have an open ticket/application: {ch.mention}", ephemeral=True)
            return

    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
    }

    for role_name in ("Bot Privileges", ROLE_CEO, ROLE_COO, ROLE_RECRUITMENT, ROLE_INTERNAL):
        role = discord.utils.get(guild.roles, name=role_name)
        if role:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True)

    category = guild.get_channel(TICKET_CATEGORY_ID) or interaction.channel.category

    try:
        ticket_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            topic=f"Priority: {priority} | Applicant ID: {user.id}",
            overwrites=overwrites,
            reason=f"Ticket/Application opened by {user} ({prefix}) [{priority}]",
        )
    except discord.Forbidden:
        await interaction.followup.send("❌ Bot lacks `Manage Channels` permission to create ticket channels.", ephemeral=True)
        return

    meta_embed = discord.Embed(
        description=(
            f"**Priority:** {p_emoji} **{priority}**\n"
            f"**Assigned Team:** {handler_text or '**Staff Team**'}"
        ),
        color=discord.Color.red() if priority == "High" else discord.Color.gold() if priority == "Normal" else discord.Color.green(),
    )

    staff_role = discord.utils.get(guild.roles, name="Bot Privileges")
    staff_ping = staff_role.mention if staff_role else ""
    await ticket_channel.send(
        content=f"{user.mention} {staff_ping}".strip(),
        embeds=[*embeds, meta_embed],
        view=TicketControlView(),
    )
    await interaction.followup.send(f"✅ Your application/ticket has been created: {ticket_channel.mention}", ephemeral=True)


class CloseWithReasonModal(discord.ui.Modal, title="Close Ticket With Reason"):
    reason = discord.ui.TextInput(
        label="Reason for closing",
        placeholder="Enter the reason for closing this ticket/application...",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=500,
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
        label="What Senior position are you applying for?",
        placeholder="COO, Operations Officer, Internal Relations, Marketing Manager, Events Manager...",
        style=discord.TextStyle.short,
        required=True,
        max_length=300,
    )
    experience = discord.ui.TextInput(
        label="Experience & Fit",
        placeholder="Provide your experience level and explain why you are a good fit for this role.",
        style=discord.TextStyle.paragraph,
        required=True,
        max_length=1500,
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        header_embed = discord.Embed(
            title="🔴 Air New Zealand | Senior Careers",
            description="Thank you for applying to Air New Zealand Senior Careers. Leadership will review your application shortly.",
            color=discord.Color.red(),
        )
        header_embed.set_footer(text="Air New Zealand | Senior Careers")

        answers_embed = discord.Embed(
            description=(
                f"**Position Applied For**\n{self.positions.value}\n\n"
                f"**Experience & Fit**\n{self.experience.value}"
            ),
            color=discord.Color.red(),
        )
        answers_embed.set_footer(text=f"Applicant: {interaction.user.display_name}")

        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="senior-app",
            embeds=[header_embed, answers_embed],
            priority="High",
            handler_text=f"**{ROLE_CEO} / {ROLE_COO}**",
        )


class CareersModal(discord.ui.Modal, title="Junior Careers Application"):
    positions = discord.ui.TextInput(
        label="What position are you applying for?",
        placeholder="Pilot, ATC, Ground Crew, Passenger, or ATC24 Pilot",
        style=discord.TextStyle.short,
        required=True,
        max_length=250,
    )
    ptfs_minutes = discord.ui.TextInput(
        label="How many minutes do you have in PTFS?",
        placeholder="Required for Pilot / ATC24 Pilot roles (or N/A).",
        style=discord.TextStyle.short,
        required=False,
        max_length=100,
    )
    atc24_exp = discord.ui.TextInput(
        label="Do you have experience on ATC24?",
        placeholder="Required for ATC24 Pilot (or N/A).",
        style=discord.TextStyle.short,
        required=False,
        max_length=250,
    )
    attendance = discord.ui.TextInput(
        label="How often can you attend flights and events?",
        placeholder="Always / Often / Sometimes / Rarely",
        style=discord.TextStyle.short,
        required=True,
        max_length=100,
    )
    rules_agreement = discord.ui.TextInput(
        label="Rules Agreement (Yes / No)",
        placeholder="Do you agree to follow all rules, guidelines, and TOS?",
        style=discord.TextStyle.short,
        required=True,
        max_length=50,
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        header_embed = discord.Embed(
            title="🟡 Air New Zealand | Junior Careers",
            description="Thank you for applying to Air New Zealand Careers. A recruiter will review your application shortly.",
            color=discord.Color.gold(),
        )
        header_embed.set_footer(text="Air New Zealand | Junior Careers")

        mins_val = self.ptfs_minutes.value.strip() or "N/A"
        atc_val = self.atc24_exp.value.strip() or "N/A"

        answers_embed = discord.Embed(
            description=(
                f"**Position Applied For**\n{self.positions.value}\n\n"
                f"**PTFS Minutes**\n{mins_val}\n\n"
                f"**ATC24 Experience**\n{atc_val}\n\n"
                f"**Flight & Event Attendance**\n{self.attendance.value}\n\n"
                f"**Rules Agreement**\n{self.rules_agreement.value}"
            ),
            color=discord.Color.gold(),
        )
        answers_embed.set_footer(text=f"Applicant: {interaction.user.display_name}")

        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="career-app",
            embeds=[header_embed, answers_embed],
            priority="Normal",
            handler_text=f"**{ROLE_RECRUITMENT}**",
        )


# --- PANEL BUTTON VIEWS ---
class SeniorCareersTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Apply for Senior Role", emoji="👑", style=discord.ButtonStyle.danger, custom_id="anz_senior_careers_apply_btn")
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

    @discord.ui.button(label="Open Ticket", emoji="🎫", style=discord.ButtonStyle.success, custom_id="anz_support_open_btn")
    async def open_support(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        support_embed = discord.Embed(
            title="🟢 Air New Zealand | Support",
            description=(
                f"Kia ora {interaction.user.mention}!\n\n"
                "Please describe your enquiry, suggestion, bug report, or conduct report in detail below.\n\n"
                "Our **Internal Relations** team will assist you as soon as possible."
            ),
            color=discord.Color.green(),
        )
        support_embed.set_footer(text="Air New Zealand | ATC24")
        await open_ticket_with_embeds(
            interaction=interaction,
            prefix="support",
            embeds=[support_embed],
            priority="Low",
            handler_text=f"**{ROLE_INTERNAL}**",
        )


def build_senior_careers_embed() -> discord.Embed:
    return discord.Embed(
        title="🔴 Air New Zealand | Senior Careers",
        description=(
            "Apply below for leadership and department roles.\n\n"
            "• 👑 **COO** — Executive operations & leadership\n"
            "• 📋 **Operations Officer** — Flight operations & airline management\n"
            "• 🤝 **Internal Relations** — Staff/member relations & support tickets\n"
            "• 📣 **Marketing Manager** — Social media, branding & promotion\n"
            "• 🎉 **Events Manager** — Planning & hosting group flights/events\n"
            "• 🧾 **Recruitment Department** — Reviewing junior career applications\n"
            "• 💻 **IT Department** — Bot, Discord & technical support\n"
            "• 🎓 **Training Department** — Pilot testing & training"
        ),
        color=discord.Color.red(),
    )


def build_careers_embed() -> discord.Embed:
    return discord.Embed(
        title="🟡 Air New Zealand | Careers",
        description=(
            "If you are a new member, apply here for the following positions.\n"
            "Upon opening your ticket, expect a short questionnaire to ensure you are fit to perform in your position.\n\n"
            "**__RP CAREERS__**\n"
            "Air New Zealand hosts event flights within the server. These use the following roles.\n"
            "• ✈️ **Pilot**\n"
            "• 🗼 **ATC**\n"
            "• 🦺 **Ground Crew**\n"
            "• 🧳 **Passenger**\n\n"
            "**__ATC24 CAREERS__**\n"
            "Air New Zealand also has a scheduled flight system for ATC24 pilots. See `#ℹ️atc24-info` for more information.\n"
            "• 🛫 **ATC24 Pilot**"
        ),
        color=discord.Color.gold(),
    )


def build_support_embed() -> discord.Embed:
    return discord.Embed(
        title="🟢 Air New Zealand | Support",
        description=(
            "Need assistance?\n"
            "Click the button below to open a support ticket.\n\n"
            "----------------------------------------\n"
            "• 🤝 Partnership Enquiries\n"
            "• ❗ Conduct Violation Reports\n"
            "• 🛠️ Bug Reports\n"
            "• 💡 Server Suggestions\n"
            "• ❓ General Support and Enquiries\n"
            "----------------------------------------\n\n"
            "Air New Zealand | ATC24 🇳🇿"
        ),
        color=discord.Color.green(),
    )


# --- GROUP FLIGHT SYSTEM ---
def build_group_flight_embed(flight: dict) -> discord.Embed:
    status = flight.get("status", "Open")
    if status == "Completed":
        color = discord.Color.green()
        status_label = "✅ Completed"
    elif status == "Cancelled":
        color = discord.Color.red()
        status_label = "❌ Cancelled"
    else:
        color = discord.Color.blurple()
        status_label = "🟢 Open for Signups"

    desc = f"**Status:** {status_label}"
    if flight.get("notes"):
        desc += f"\n\n{flight['notes']}"

    embed = discord.Embed(
        title=f"✈️ Group Flight | {flight['route']}",
        description=desc,
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="🕒 Departure", value=flight["time"], inline=True)
    embed.add_field(name="🛩️ Aircraft", value=flight["aircraft"], inline=True)
    embed.add_field(name="📡 Server / Callsign", value=flight["server"], inline=False)

    def fmt(role_key: str) -> str:
        uids = flight["signups"].get(role_key, [])
        return "\n".join(f"<@{uid}>" for uid in uids) if uids else "*None yet*"

    embed.add_field(name="✈️ Pilot", value=fmt("pilot"), inline=True)
    embed.add_field(name="🗼 ATC", value=fmt("atc"), inline=True)
    embed.add_field(name="🦺 Ground Crew", value=fmt("ground"), inline=True)
    embed.add_field(name="🧳 Passenger", value=fmt("passenger"), inline=True)
    embed.set_footer(text="Click a role button to sign up/switch • Staff: Mark Completed or Cancel Flight")
    return embed


class GroupFlightView(discord.ui.View):
    def __init__(self, disabled: bool = False):
        super().__init__(timeout=None)
        if disabled:
            for item in self.children:
                item.disabled = True

    async def _toggle_role(self, interaction: discord.Interaction, role_key: str, role_label: str):
        msg_id = str(interaction.message.id)
        flight = group_flights_data.get(msg_id)
        if not flight:
            await interaction.response.send_message("❌ Group flight data not found.", ephemeral=True)
            return
        if flight.get("status", "Open") != "Open":
            await interaction.response.send_message("❌ Signups for this group flight are closed.", ephemeral=True)
            return

        uid = interaction.user.id
        already_in = uid in flight["signups"][role_key]

        for key in ("pilot", "atc", "ground", "passenger"):
            if uid in flight["signups"][key]:
                flight["signups"][key].remove(uid)

        if not already_in:
            flight["signups"][role_key].append(uid)
            msg_text = f"✅ Signed up as **{role_label}**!"
        else:
            msg_text = f"Removed you from **{role_label}**."

        asyncio.create_task(save_data_to_cloud())
        await interaction.message.edit(embed=build_group_flight_embed(flight), view=GroupFlightView())
        await interaction.response.send_message(msg_text, ephemeral=True)

    async def _set_status(self, interaction: discord.Interaction, new_status: str):
        if not can_manage_group_flights(interaction.user):
            await interaction.response.send_message(
                f"❌ Only **{ROLE_CEO}**, **{ROLE_COO}**, **{ROLE_OPS}**, or **{ROLE_EVENTS}** can complete or cancel group flights.",
                ephemeral=True,
            )
            return

        msg_id = str(interaction.message.id)
        flight = group_flights_data.get(msg_id)
        if not flight:
            await interaction.response.send_message("❌ Group flight data not found.", ephemeral=True)
            return

        flight["status"] = new_status
        asyncio.create_task(save_data_to_cloud())
        await interaction.message.edit(embed=build_group_flight_embed(flight), view=GroupFlightView(disabled=True))
        await interaction.response.send_message(f"Group flight marked as **{new_status}**.", ephemeral=True)

    @discord.ui.button(label="Pilot", emoji="✈️", style=discord.ButtonStyle.primary, custom_id="anz_gf_pilot", row=0)
    async def btn_pilot(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle_role(interaction, "pilot", "Pilot")

    @discord.ui.button(label="ATC", emoji="🗼", style=discord.ButtonStyle.primary, custom_id="anz_gf_atc", row=0)
    async def btn_atc(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle_role(interaction, "atc", "ATC")

    @discord.ui.button(label="Ground Crew", emoji="🦺", style=discord.ButtonStyle.primary, custom_id="anz_gf_ground", row=0)
    async def btn_ground(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle_role(interaction, "ground", "Ground Crew")

    @discord.ui.button(label="Passenger", emoji="🧳", style=discord.ButtonStyle.primary, custom_id="anz_gf_passenger", row=0)
    async def btn_passenger(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._toggle_role(interaction, "passenger", "Passenger")

    @discord.ui.button(label="Mark Completed", emoji="✅", style=discord.ButtonStyle.success, custom_id="anz_gf_complete", row=1)
    async def btn_complete(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set_status(interaction, "Completed")

    @discord.ui.button(label="Cancel Flight", emoji="❌", style=discord.ButtonStyle.danger, custom_id="anz_gf_cancel", row=1)
    async def btn_cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set_status(interaction, "Cancelled")


class GroupFlightModal(discord.ui.Modal, title="Create Group Flight"):
    route = discord.ui.TextInput(label="Route", placeholder="e.g. NZAA → NZCH", required=True, max_length=150)
    departure_time = discord.ui.TextInput(label="Departure Date & Time", placeholder="e.g. Saturday 19:00 UTC", required=True, max_length=150)
    aircraft = discord.ui.TextInput(label="Aircraft", placeholder="e.g. A320neo / B787-9", required=True, max_length=150)
    server_info = discord.ui.TextInput(label="Server / Callsign Info", placeholder="e.g. Main ATC24 Server | ANZ123", required=True, max_length=200)
    notes = discord.ui.TextInput(
        label="Notes (Optional)",
        style=discord.TextStyle.paragraph,
        placeholder="Any extra instructions or briefing details...",
        required=False,
        max_length=1000,
    )

    async def on_submit(self, interaction: discord.Interaction):
        flight = {
            "route": self.route.value.strip(),
            "time": self.departure_time.value.strip(),
            "aircraft": self.aircraft.value.strip(),
            "server": self.server_info.value.strip(),
            "notes": (self.notes.value or "").strip(),
            "status": "Open",
            "signups": {"pilot": [], "atc": [], "ground": [], "passenger": []},
        }
        embed = build_group_flight_embed(flight)
        msg = await interaction.channel.send(embed=embed, view=GroupFlightView())
        group_flights_data[str(msg.id)] = flight
        asyncio.create_task(save_data_to_cloud())
        await interaction.response.send_message("✅ Group flight posted!", ephemeral=True)


# --- FLIGHT BOARD CLAIM VIEW (@ATC24 Pilot LOCK) ---
class FlightClaimView(discord.ui.View):
    def __init__(self, flight_id: str):
        super().__init__(timeout=None)
        self.add_item(ClaimFlightButton(flight_id))


class ClaimFlightButton(discord.ui.Button):
    def __init__(self, flight_id: str):
        super().__init__(label="🛫 Claim Flight", style=discord.ButtonStyle.success, custom_id=f"claim_flight:{flight_id}")
        self.flight_id = flight_id

    async def callback(self, interaction: discord.Interaction):
        if not is_atc24_pilot(interaction.user):
            await interaction.response.send_message(
                f"❌ Only members with the **@{ROLE_ATC24_PILOT}** role can claim scheduled flight board flights.",
                ephemeral=True,
            )
            return

        fid = self.flight_id
        f = flight_data.get(fid)
        if not f:
            await interaction.response.send_message("❌ Flight not found.", ephemeral=True)
            return
        if f.get("status") != "available":
            await interaction.response.send_message("❌ This flight is no longer available.", ephemeral=True)
            return

        f["status"] = "claimed"
        f["pilot"] = interaction.user.id
        f["claimed_at"] = discord.utils.utcnow().isoformat()
        f.pop("warned_15m", None)
        asyncio.create_task(save_data_to_cloud())

        briefing = generate_dispatch_briefing(fid, f.get("route", "N/A"), f.get("aircraft", "N/A"), interaction.user)
        await interaction.response.send_message(embed=briefing, view=LogFlightPromptView(fid), ephemeral=True)
        await update_flight_board(interaction.guild)


# --- QUOTA REVIEW VIEW (#quota-reviewing) ---
class QuotaReviewView(discord.ui.View):
    def __init__(self, target_user_id: int | None = None):
        super().__init__(timeout=None)
        self.target_user_id = target_user_id

    def _extract_target_id(self, interaction: discord.Interaction) -> int | None:
        if self.target_user_id:
            return self.target_user_id
        if interaction.message and interaction.message.embeds:
            footer = interaction.message.embeds[0].footer.text or ""
            if "User ID:" in footer:
                try:
                    return int(footer.split("User ID:")[1].strip().split()[0])
                except ValueError:
                    pass
        return None

    @discord.ui.button(label="Accept", emoji="✅", style=discord.ButtonStyle.success, custom_id="anz_quota_accept_btn")
    async def accept_quota(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_exec_or_admin(interaction.user):
            await interaction.response.send_message(f"❌ Only **{ROLE_CEO}** or **{ROLE_COO}** can review quotas.", ephemeral=True)
            return
        tid = self._extract_target_id(interaction)
        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)
        target_mention = f"<@{tid}>" if tid else "the pilot"
        await interaction.response.send_message(f"✅ Quota review **accepted** for {target_mention} by {interaction.user.mention}.")

    @discord.ui.button(label="Deny & Revoke Role", emoji="❌", style=discord.ButtonStyle.danger, custom_id="anz_quota_deny_btn")
    async def deny_quota(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_exec_or_admin(interaction.user):
            await interaction.response.send_message(f"❌ Only **{ROLE_CEO}** or **{ROLE_COO}** can review quotas.", ephemeral=True)
            return
        tid = self._extract_target_id(interaction)
        revoked = False
        if tid and interaction.guild:
            member = interaction.guild.get_member(tid)
            role = discord.utils.get(interaction.guild.roles, name=ROLE_ATC24_PILOT)
            if member and role and role in member.roles:
                await member.remove_roles(role, reason=f"Missed monthly ATC24 quota (denied by {interaction.user})")
                revoked = True
        for item in self.children:
            item.disabled = True
        await interaction.message.edit(view=self)
        target_mention = f"<@{tid}>" if tid else "the pilot"
        extra = f" and **@{ROLE_ATC24_PILOT}** role revoked" if revoked else ""
        await interaction.response.send_message(f"❌ Quota review **denied** for {target_mention}{extra} by {interaction.user.mention}.")


# --- SHOP VIEW (PLACEHOLDER FOR PERSISTENCE) ---
class ShopPersistentView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)


# --- FULLY PERSISTENT STAFF REVIEW & FLIGHT LOG VIEWS ---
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
        p_stats = ensure_user_record(self.pilot_id)
        p_stats["airpoints"] = p_stats.get("airpoints", STARTING_AIRPOINTS) + payout
        p_stats["completed_flights"] = p_stats.get("completed_flights", 0) + 1
        add_monthly_flight(self.pilot_id, 1)

        history = p_stats.setdefault("flight_history", [])
        history.append({
            "flight_id": fid,
            "route": f.get("route", "Unknown"),
            "aircraft": f.get("aircraft", "Unknown"),
            "payout": payout,
            "date": completed_iso,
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
        required=True,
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
                timestamp=discord.utils.utcnow(),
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
        await interaction.response.send_modal(LogFlightModal(flight_id=self.flight_id))


# --- CUSTOM BOT CLASS FOR PERSISTENT VIEWS ---
class AirNZBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.flight_api_runner = None

    async def setup_hook(self):
        load_data_from_cloud()
        self.add_view(SeniorCareersTicketView())
        self.add_view(CareersTicketView())
        self.add_view(SupportTicketView())
        self.add_view(TicketControlView())
        self.add_view(ShopPersistentView())
        self.add_view(GroupFlightView())
        self.add_view(QuotaReviewView())

        self.flight_api_runner = web.AppRunner(create_flight_api_app())
        await self.flight_api_runner.setup()
        api_site = web.TCPSite(
            self.flight_api_runner,
            "0.0.0.0",
            int(os.getenv("PORT", "8080")),
        )
        await api_site.start()

        guild_obj = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild_obj)
        await self.tree.sync(guild=guild_obj)

        daily_quota_task.start()
        sunday_admin_reminder.start()

    async def on_ready(self):
        print(f"✅ Logged in as {self.user} (ID: {self.user.id})", flush=True)

    async def close(self):
        if self.flight_api_runner:
            await self.flight_api_runner.cleanup()
        await super().close()


bot = AirNZBot()


# --- SLASH COMMANDS ---
ticket_group = app_commands.Group(name="ticket", description="Ticket management commands")


@ticket_group.command(name="priority", description="Update an open ticket's priority emoji (CEO/COO only)")
@app_commands.choices(level=[
    app_commands.Choice(name="High (🔴)", value="High"),
    app_commands.Choice(name="Normal (🟡)", value="Normal"),
    app_commands.Choice(name="Low (🟢)", value="Low"),
])
async def ticket_priority(interaction: discord.Interaction, level: app_commands.Choice[str]):
    if not is_exec_or_admin(interaction.user):
        await interaction.response.send_message(f"❌ Only **{ROLE_CEO}** or **{ROLE_COO}** can change ticket priority.", ephemeral=True)
        return
    if interaction.channel.category_id != TICKET_CATEGORY_ID:
        await interaction.response.send_message("❌ This command can only be used inside a ticket channel.", ephemeral=True)
        return

    emoji = PRIORITY_EMOJIS[level.value]
    base_name = interaction.channel.name
    for e in PRIORITY_EMOJIS.values():
        base_name = base_name.removeprefix(f"{e}-")
    new_name = f"{emoji}-{base_name}"[:90]

    await interaction.channel.edit(name=new_name)
    await interaction.response.send_message(f"✅ Ticket priority updated to **{emoji} {level.value}**.")


bot.tree.add_command(ticket_group)


groupflight_group = app_commands.Group(name="groupflight", description="Group flight management commands")


@groupflight_group.command(name="create", description="Create a group flight signup embed (CEO/COO/Ops/Events only)")
async def groupflight_create(interaction: discord.Interaction):
    if not can_manage_group_flights(interaction.user):
        await interaction.response.send_message(
            f"❌ Only **{ROLE_CEO}**, **{ROLE_COO}**, **{ROLE_OPS}**, or **{ROLE_EVENTS}** can create group flights.",
            ephemeral=True,
        )
        return
    await interaction.response.send_modal(GroupFlightModal())


bot.tree.add_command(groupflight_group)


quota_group = app_commands.Group(name="quota", description="ATC24 Pilot monthly quota commands")


@quota_group.command(name="check", description="Check your monthly ATC24 flight quota progress")
async def quota_check(interaction: discord.Interaction):
    month = current_month_key()
    done = get_monthly_flight_count(interaction.user.id, month)
    remaining = max(0, MONTHLY_QUOTA_TARGET - done)
    status = "✅ Quota Met" if done >= MONTHLY_QUOTA_TARGET else f"⏳ {remaining} flight(s) remaining"

    embed = discord.Embed(
        title=f"🛫 ATC24 Monthly Quota — {month}",
        color=discord.Color.green() if done >= MONTHLY_QUOTA_TARGET else discord.Color.gold(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Flights Logged", value=f"**{done} / {MONTHLY_QUOTA_TARGET}**", inline=True)
    embed.add_field(name="Status", value=status, inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@quota_group.command(name="log", description="Adjust a pilot's monthly quota flight count (CEO/COO only)")
async def quota_log(interaction: discord.Interaction, member: discord.Member, flights: int = 1):
    if not is_exec_or_admin(interaction.user):
        await interaction.response.send_message(f"❌ Only **{ROLE_CEO}** or **{ROLE_COO}** can log quota flights.", ephemeral=True)
        return
    month = current_month_key()
    new_total = add_monthly_flight(member.id, flights, month)
    asyncio.create_task(save_data_to_cloud())
    await interaction.response.send_message(f"✅ Updated {member.mention}'s `{month}` quota count to **{new_total} / {MONTHLY_QUOTA_TARGET}**.")


@quota_group.command(name="submit_review", description="Send a missed-quota explanation to #quota-reviewing")
async def quota_submit_review(interaction: discord.Interaction, reason: str):
    review_ch = interaction.guild.get_channel(QUOTA_REVIEW_CHANNEL_ID)
    if not review_ch:
        await interaction.response.send_message("❌ Quota reviewing channel not found.", ephemeral=True)
        return
    month = current_month_key()
    done = get_monthly_flight_count(interaction.user.id, month)
    embed = discord.Embed(
        title="📋 Quota Review Request",
        description=f"**Pilot:** {interaction.user.mention}\n**Month:** `{month}`\n**Flights:** `{done} / {MONTHLY_QUOTA_TARGET}`\n\n**Reason:**\n{reason}",
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text=f"User ID: {interaction.user.id}")
    await review_ch.send(embed=embed, view=QuotaReviewView(target_user_id=interaction.user.id))
    await interaction.response.send_message("✅ Your quota review request has been sent to `#quota-reviewing`.", ephemeral=True)


bot.tree.add_command(quota_group)


@bot.tree.command(name="panel_careers", description="Post the Junior Careers application panel")
async def panel_careers(interaction: discord.Interaction):
    if not is_exec_or_admin(interaction.user):
        await interaction.response.send_message("❌ Staff only.", ephemeral=True)
        return
    await interaction.channel.send(embed=build_careers_embed(), view=CareersTicketView())
    await interaction.response.send_message("✅ Junior Careers panel posted.", ephemeral=True)


@bot.tree.command(name="panel_senior_careers", description="Post the Senior Careers application panel")
async def panel_senior_careers(interaction: discord.Interaction):
    if not is_exec_or_admin(interaction.user):
        await interaction.response.send_message("❌ Staff only.", ephemeral=True)
        return
    await interaction.channel.send(embed=build_senior_careers_embed(), view=SeniorCareersTicketView())
    await interaction.response.send_message("✅ Senior Careers panel posted.", ephemeral=True)


@bot.tree.command(name="panel_support", description="Post the Support ticket panel")
async def panel_support(interaction: discord.Interaction):
    if not is_exec_or_admin(interaction.user):
        await interaction.response.send_message("❌ Staff only.", ephemeral=True)
        return
    await interaction.channel.send(embed=build_support_embed(), view=SupportTicketView())
    await interaction.response.send_message("✅ Support panel posted.", ephemeral=True)


@bot.tree.command(name="writtentest", description="Send an ATC24 written test prompt to a member")
async def writtentest(interaction: discord.Interaction, member: discord.Member, notes: str | None = None):
    embed = discord.Embed(
        title="📝 ATC24 Written Test",
        description=f"{member.mention}, please complete your written test.\n" + (f"\n**Notes:** {notes}" if notes else ""),
        color=discord.Color.blue(),
        timestamp=discord.utils.utcnow(),
    )
    await interaction.response.send_message(embed=embed)


calc_group = app_commands.Group(name="calculate", description="Calculation tools")


@calc_group.command(name="percentage", description="Calculate a percentage score")
async def calc_percentage(interaction: discord.Interaction, score: float, total: float):
    if total <= 0:
        await interaction.response.send_message("❌ Total must be greater than 0.", ephemeral=True)
        return
    pct = (score / total) * 100
    await interaction.response.send_message(f"📊 **{score}/{total}** = **{pct:.1f}%**")


bot.tree.add_command(calc_group)


# --- BACKGROUND TASKS ---
@tasks.loop(time=dt_time(hour=12, minute=0, tzinfo=timezone.utc))
async def daily_quota_task():
    now = datetime.now(timezone.utc)
    last_day = calendar.monthrange(now.year, now.month)[1]
    days_left = last_day - now.day

    if days_left == 2:
        month = current_month_key()
        for guild in bot.guilds:
            role = discord.utils.get(guild.roles, name=ROLE_ATC24_PILOT)
            if not role:
                continue
            for member in role.members:
                done = get_monthly_flight_count(member.id, month)
                if done < MONTHLY_QUOTA_TARGET:
                    try:
                        await member.send(
                            f"✈️ **Air New Zealand | ATC24 Quota Reminder**\n"
                            f"There are **2 days left** in `{month}` and you have logged **{done}/{MONTHLY_QUOTA_TARGET}** flights. "
                            f"Please complete your remaining quota before the month ends!"
                        )
                    except discord.Forbidden:
                        pass


@tasks.loop(time=dt_time(hour=12, minute=0, tzinfo=timezone.utc))
async def sunday_admin_reminder():
    now = datetime.now(timezone.utc)
    if now.weekday() != 6:  # Sunday
        return
    for guild in bot.guilds:
        for role_name in EXEC_ROLES:
            role = discord.utils.get(guild.roles, name=role_name)
            if not role:
                continue
            for member in role.members:
                try:
                    await member.send(
                        "🗓️ **Weekly Admin Reminder (Sunday 12:00 UTC)**\n"
                        "Please review open tickets, career applications, flight logs, and `#quota-reviewing`."
                    )
                except discord.Forbidden:
                    pass


if __name__ == "__main__":
    if not TOKEN:
        raise ValueError("DISCORD_TOKEN is missing from your environment.")
    bot.run(TOKEN)
