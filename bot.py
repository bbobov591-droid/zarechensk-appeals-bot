import discord
from discord import SelectOption
from discord.ext import commands, tasks
from discord.ui import Modal, TextInput, View, Button, Select
import datetime
import json
import os
import traceback
import aiohttp
from banner import create_banner, create_stamp_gif

# ================= НАСТРОЙКИ =================
import os

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
CONFIG_FILE = "appeals_config.json"

DEFAULT_CONFIG = {
    "category_id": 1585681330916556820,
    "log_channel_id": 1585696578595852349,
    "role_appeal_specialist": 1585696782866849842,
    "role_main_appeal_specialist": 1585696696078434384,
    "role_faction_supervisor": 1585696902349988072,
    "role_project_leadership": 1585696819877511249,
    "cooldown_hours": 24,
    "blacklist": [],
    "telegram_token": "9205260592:AAHZDaa_lSWCkfI0QkKGSpqvROgBbd0q_P8"
}

config = DEFAULT_CONFIG.copy()
if os.path.exists(CONFIG_FILE):
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            config.update(json.load(f))
    except Exception:
        pass
else:
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

def save_config():
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

GAME_BAN_TYPES = ["Вечный бан", "Долгий бан"]
COMMUNITY_BAN_TYPES = [
    "Чёрный список проекта",
    "Перманентная блокировка",
    "Чёрный список администрации",
    "Чёрный список фракций",
    "Чёрный список медиа"
]
EMOJI_BY_TYPE = {
    "Вечный бан": "🎮", "Долгий бан": "🎮",
    "Чёрный список проекта": "⚫",
    "Перманентная блокировка": "🔒",
    "Чёрный список администрации": "⚖️",
    "Чёрный список фракций": "🏴",
    "Чёрный список медиа": "📺"
}

appeal_counter = 1
active_appeals = {}
appeal_history = {}
appeal_cooldowns = {}
stats = {"total": 0, "amnesty": 0, "decline": 0, "expired": 0, "by_staff": {}}

# ================= УТИЛИТЫ =================
def has_role(member, role_id):
    return role_id != 0 and any(r.id == role_id for r in member.roles)

def is_leadership(member):
    return has_role(member, config["role_project_leadership"])

def can_consider(member, ban_type):
    if is_leadership(member):
        return True
    if has_role(member, config["role_main_appeal_specialist"]):
        return True
    if has_role(member, config["role_faction_supervisor"]) and ban_type == "Чёрный список фракций":
        return True
    if has_role(member, config["role_appeal_specialist"]) and ban_type in ("Вечный бан", "Долгий бан"):
        return True
    return False

def is_blacklisted(user_id):
    return user_id in config.get("blacklist", [])

def status_line(status):
    return {
        "Ожидает рассмотрения": "🕒 Ожидает рассмотрения",
        "В работе": "⏳ В работе",
        "Вердикт вынесен": "⚖️ Вердикт вынесен"
    }.get(status, "📦 Закрыта")

def format_duration(delta):
    total = int(delta.total_seconds())
    h, rem = divmod(total, 3600)
    m = rem // 60
    return f"{h} ч. {m} мин."

async def check_bot_permissions(guild):
    me = guild.me
    missing = []
    if not me.guild_permissions.manage_channels:
        missing.append("Manage Channels")
    if not me.guild_permissions.send_messages:
        missing.append("Send Messages")
    if not me.guild_permissions.read_message_history:
        missing.append("Read Message History")
    if missing:
        return f"⚠️ У бота не хватает прав: {', '.join(missing)}"
    return None

async def send_telegram(text):
    token = config.get("telegram_token")
    chat_id = config.get("telegram_chat_id")
    if not token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    try:
        async with aiohttp.ClientSession() as session:
            await session.post(url, json=payload, timeout=5)
    except Exception:
        pass

async def send_log(embed, file=None, telegram_text=None):
    log_ch = bot.get_channel(config["log_channel_id"])
    if log_ch:
        try:
            if file:
                await log_ch.send(embed=embed, file=file)
            else:
                await log_ch.send(embed=embed)
        except Exception as e:
            print(f"[LOG] Ошибка отправки: {e}")
    else:
        print(f"[LOG] Канал {config['log_channel_id']} не найден")
    if telegram_text:
        await send_telegram(telegram_text)

async def notify_user(user, title, description, color=discord.Color.blurple()):
    try:
        embed = discord.Embed(title=title, description=description, color=color, timestamp=datetime.datetime.now())
        embed.set_footer(text="Zarechensk RP • Апелляции")
        await user.send(embed=embed)
    except discord.Forbidden:
        pass

async def ensure_category(guild):
    cat = bot.get_channel(config["category_id"])
    if not cat:
        cat = discord.utils.get(guild.categories, name="Апелляции")
        if not cat:
            cat = await guild.create_category("Апелляции")
        config["category_id"] = cat.id
        save_config()
    return cat

async def ensure_working_role(guild):
    role = discord.utils.get(guild.roles, name="Работает в апелляции")
    if not role:
        role = await guild.create_role(name="Работает в апелляции", color=discord.Color.gold())
    return role

async def remove_working_role_if_no_active(guild, member):
    if not member:
        return
    still_active = any(d.get("taken_by") == member.id for d in active_appeals.values())
    if not still_active:
        role = discord.utils.get(guild.roles, name="Работает в апелляции")
        if role and role in member.roles:
            await member.remove_roles(role, reason="Нет активных апелляций")

async def log_audit(action, actor, channel, details=""):
    embed = discord.Embed(
        title="🧾 Аудит действий",
        description=f"**Действие:** {action}\n**Сотрудник:** {actor.mention if actor else 'Система'}\n**Канал:** {channel.mention if channel else '—'}\n**Детали:** {details}",
        color=discord.Color.orange(),
        timestamp=datetime.datetime.now()
    )
    await send_log(embed)

async def archive_and_delete_channel(channel, verdict, actor, ban_type, applicant, expired=False, verdict_author=None):
    lines = []
    async for msg in channel.history(limit=200, oldest_first=True):
        time_str = msg.created_at.strftime("%d.%m.%Y %H:%M")
        author = f"{msg.author.display_name} ({msg.author.id})"
        content = msg.content or ""
        if msg.embeds:
            for e in msg.embeds:
                if e.title:
                    content += f" [EMBED: {e.title}]"
        lines.append(f"[{time_str}] {author}: {content}")
    full_history = "\n".join(lines)[-3500:]

    stats["total"] += 1
    if "Амнистия" in verdict: stats["amnesty"] += 1
    elif "Отказ" in verdict: stats["decline"] += 1
    if expired: stats["expired"] += 1
    if actor: stats["by_staff"][actor.id] = stats["by_staff"].get(actor.id, 0) + 1

    embed = discord.Embed(
        title="📦 Архив закрытой апелляции",
        description=f"**Канал:** `{channel.name}`\n**Закрыл:** {actor.mention if actor else 'Система'}\n**Вердикт вынес:** {verdict_author.mention if verdict_author else '—'}\n**Тип:** `{ban_type}`\n**Вердикт:** {verdict}",
        color=discord.Color.dark_grey(), timestamp=datetime.datetime.now()
    )
    chunks = [full_history[i:i+1000] for i in range(0, len(full_history), 1000)]
    for i, chunk in enumerate(chunks[:4]):
        embed.add_field(name=f"История {i+1}", value=chunk, inline=False)

    banner_file = create_banner(applicant.display_name, ban_type, "Закрыта", avatar_url=applicant.display_avatar.url, verdict=verdict)
    file = discord.File(banner_file, filename="appeal_verdict.png")
    embed.set_image(url="attachment://appeal_verdict.png")

    await send_log(embed, file, telegram_text=f"Апелляция закрыта: {ban_type} — {verdict}")

    appeal_history.setdefault(applicant.id, []).append({
        "type": ban_type, "date": datetime.datetime.now().isoformat(), "result": verdict
    })

    await notify_user(applicant, "📦 Апелляция закрыта",
        f"Ваша апелляция по типу «**{ban_type}**» рассмотрена.\n\n**Вердикт:**\n```{verdict}```",
        discord.Color.dark_grey())

    data = active_appeals.pop(channel.id, None)
    if data and data.get("taken_by"):
        member = channel.guild.get_member(data["taken_by"])
        await remove_working_role_if_no_active(channel.guild, member)
    await channel.delete(reason=f"Апелляция закрыта: {verdict}")

def build_overwrites(guild, ban_type, applicant):
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, embed_links=True, read_message_history=True)
    }
    for rid, cond in [
        (config["role_main_appeal_specialist"], True),
        (config["role_appeal_specialist"], ban_type in ("Вечный бан", "Долгий бан")),
        (config["role_faction_supervisor"], ban_type == "Чёрный список фракций"),
        (config["role_project_leadership"], True),
    ]:
        if cond and rid:
            role = guild.get_role(rid)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
    if applicant:
        overwrites[applicant] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)
    return overwrites

def get_ping_roles(guild, ban_type):
    pings = []
    for rid, cond in [
        (config["role_main_appeal_specialist"], True),
        (config["role_appeal_specialist"], ban_type in ("Вечный бан", "Долгий бан")),
        (config["role_faction_supervisor"], ban_type == "Чёрный список фракций"),
    ]:
        if cond and rid:
            role = guild.get_role(rid)
            if role: pings.append(role.mention)
    return " ".join(pings)

async def create_appeal_channel(guild, ban_type, applicant, embed, nickname):
    global appeal_counter
    perm_err = await check_bot_permissions(guild)
    if perm_err:
        await send_log(discord.Embed(title="⚠️ Ошибка прав", description=perm_err, color=discord.Color.red()))
        raise RuntimeError(perm_err)

    cat = await ensure_category(guild)
    while True:
        channel_name = f"🕒・апелляция-{appeal_counter:04d}"
        existing = discord.utils.get(guild.text_channels, name=channel_name)
        if not existing:
            break
        appeal_counter += 1
    appeal_number = f"#A-{appeal_counter:04d}"
    appeal_counter += 1

    overwrites = build_overwrites(guild, ban_type, applicant)
    channel = await guild.create_text_channel(
        name=channel_name, category=cat, overwrites=overwrites,
        topic=f"Заявка {appeal_number} | {ban_type} | Заявитель: {applicant} | Ник: {nickname}"
    )

    active_appeals[channel.id] = {
        "user_id": applicant.id,
        "nickname": nickname,
        "type": ban_type,
        "taken_by": None,
        "verdict_author": None,
        "status": "Ожидает рассмотрения",
        "created_at": datetime.datetime.now(),
        "taken_at": None,
        "deadline": datetime.datetime.now() + datetime.timedelta(days=7)
    }

    try:
        thread = await channel.create_thread(name="Внутренние заметки комиссии", type=discord.ChannelType.private_thread, invitable=False)
        await thread.send("📝 Внутренние заметки (заявитель не видит).")
    except Exception:
        pass

    view = AcceptOnlyView(ban_type, appeal_number)
    banner_file = create_banner(applicant.display_name, ban_type, "Ожидает рассмотрения", avatar_url=applicant.display_avatar.url)
    file = discord.File(banner_file, filename="appeal_banner.png")
    embed.set_image(url="attachment://appeal_banner.png")
    embed.title = f"⚖️ Апелляция {appeal_number}"
    embed.set_footer(text=status_line("Ожидает рассмотрения"))

    pings = f"{applicant.mention} " + get_ping_roles(guild, ban_type)
    await channel.send(content=pings.strip(), embed=embed, view=view, file=file)
    return channel

# ================= МОДАЛКИ =================
class GameAppealModal(Modal, title="Игровая апелляция"):
    nickname = TextInput(label="Точный никнейм в Roblox", required=True, max_length=50)
    reason = TextInput(label="Почему вы заслуживаете амнистии", required=True, style=discord.TextStyle.paragraph, max_length=500)
    extra = TextInput(label="Доп. сведения / ссылки", required=False, max_length=300)

    def __init__(self, ban_type):
        super().__init__()
        self.ban_type = ban_type

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if is_blacklisted(interaction.user.id):
            await interaction.followup.send("⛔ Вы в чёрном списке на подачу апелляций.", ephemeral=True)
            return
        key = (interaction.user.id, self.ban_type)
        now = datetime.datetime.now()
        if key in appeal_cooldowns and (now - appeal_cooldowns[key]).total_seconds() < config["cooldown_hours"] * 3600:
            left = config["cooldown_hours"] * 3600 - (now - appeal_cooldowns[key]).total_seconds()
            await interaction.followup.send(f"⛔ Кулдаун: попробуйте через {int(left//3600)} ч. {int((left%3600)//60)} мин.", ephemeral=True)
            return
        appeal_cooldowns[key] = now

        embed = discord.Embed(title="🎮 Игровая апелляция", color=discord.Color.blurple(), timestamp=datetime.datetime.now())
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="👤 Заявитель:", value=interaction.user.mention, inline=False)
        embed.add_field(name="🎮 Никнейм в Roblox:", value=self.nickname.value, inline=False)
        embed.add_field(name="🔒 Тип ограничения:", value=self.ban_type, inline=False)
        embed.add_field(name="📝 Аргументация:", value=self.reason.value, inline=False)
        embed.add_field(name="📎 Доп. сведения:", value=self.extra.value or "—", inline=False)
        embed.set_footer(text="Zarechensk RP • Апелляции")
        channel = await create_appeal_channel(interaction.guild, self.ban_type, interaction.user, embed, self.nickname.value)
        await interaction.followup.send(f"✅ Апелляция создана: {channel.mention}", ephemeral=True)

class CommunityAppealModal(Modal, title="Апелляция сообщества"):
    nickname = TextInput(label="Ваш никнейм (Discord / Roblox)", required=True, max_length=50)
    reason = TextInput(label="Почему вы заслуживаете амнистии", required=True, style=discord.TextStyle.paragraph, max_length=500)
    extra = TextInput(label="Доп. сведения / ссылки", required=False, max_length=300)

    def __init__(self, ban_type):
        super().__init__()
        self.ban_type = ban_type

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if is_blacklisted(interaction.user.id):
            await interaction.followup.send("⛔ Вы в чёрном списке на подачу апелляций.", ephemeral=True)
            return
        key = (interaction.user.id, self.ban_type)
        now = datetime.datetime.now()
        if key in appeal_cooldowns and (now - appeal_cooldowns[key]).total_seconds() < config["cooldown_hours"] * 3600:
            left = config["cooldown_hours"] * 3600 - (now - appeal_cooldowns[key]).total_seconds()
            await interaction.followup.send(f"⛔ Кулдаун: попробуйте через {int(left//3600)} ч. {int((left%3600)//60)} мин.", ephemeral=True)
            return
        appeal_cooldowns[key] = now

        embed = discord.Embed(title="💬 Апелляция сообщества", color=discord.Color.purple(), timestamp=datetime.datetime.now())
        embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
        embed.add_field(name="👤 Заявитель:", value=interaction.user.mention, inline=False)
        embed.add_field(name="🎮 Никнейм:", value=self.nickname.value, inline=False)
        embed.add_field(name="🔒 Тип ограничения:", value=self.ban_type, inline=False)
        embed.add_field(name="📝 Аргументация:", value=self.reason.value, inline=False)
        embed.add_field(name="📎 Доп. сведения:", value=self.extra.value or "—", inline=False)
        embed.set_footer(text="Zarechensk RP • Апелляции")
        channel = await create_appeal_channel(interaction.guild, self.ban_type, interaction.user, embed, self.nickname.value)
        await interaction.followup.send(f"✅ Апелляция создана: {channel.mention}", ephemeral=True)

class GameBanTypeSelect(View):
    @discord.ui.select(placeholder="Выберите тип ограничения", options=[SelectOption(label=t, value=t) for t in GAME_BAN_TYPES])
    async def select_callback(self, interaction: discord.Interaction, select: Select):
        await interaction.response.send_modal(GameAppealModal(select.values[0]))

class CommunityBanTypeSelect(View):
    @discord.ui.select(placeholder="Выберите тип ограничения", options=[SelectOption(label=t, value=t) for t in COMMUNITY_BAN_TYPES])
    async def select_callback(self, interaction: discord.Interaction, select: Select):
        await interaction.response.send_modal(CommunityAppealModal(select.values[0]))

class AppealSelectView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🎮 Игровая апелляция", style=discord.ButtonStyle.primary, custom_id="appeal_game")
    async def game_btn(self, interaction, button):
        await interaction.response.send_message("Выберите тип ограничения:", view=GameBanTypeSelect(), ephemeral=True)

    @discord.ui.button(label="💬 Апелляция сообщества", style=discord.ButtonStyle.secondary, custom_id="appeal_community")
    async def community_btn(self, interaction, button):
        await interaction.response.send_message("Выберите тип ограничения:", view=CommunityBanTypeSelect(), ephemeral=True)

    @discord.ui.button(label="📜 Правила подачи", style=discord.ButtonStyle.success, custom_id="appeal_rules")
    async def rules_btn(self, interaction, button):
        embed = discord.Embed(title="📜 Правила подачи апелляции", description="1. Подаётся один раз.\n2. Без спама.\n3. Реальный ник.\n4. По существу.\n5. До 7 рабочих дней.\n6. Решение окончательное.", color=discord.Color.gold())
        await interaction.response.send_message(embed=embed, ephemeral=True)

class AcceptOnlyView(View):
    def __init__(self, ban_type, appeal_number):
        super().__init__(timeout=None)
        self.ban_type = ban_type
        self.appeal_number = appeal_number

    @discord.ui.button(label="✅ Принять заявку", style=discord.ButtonStyle.success, custom_id="appeal_accept")
    async def accept_btn(self, interaction, button):
        if not can_consider(interaction.user, self.ban_type):
            await interaction.response.send_message("⛔ У вас нет прав принять эту заявку.", ephemeral=True)
            return

        role = await ensure_working_role(interaction.guild)
        if role and role not in interaction.user.roles:
            await interaction.user.add_roles(role, reason="Взял апелляцию в работу")

        data = active_appeals.get(interaction.channel.id)
        if data:
            data["taken_by"] = interaction.user.id
            data["taken_at"] = datetime.datetime.now()
            data["status"] = "В работе"

        embed = interaction.message.embeds[0]
        embed.add_field(name="👤 Принял заявку:", value=interaction.user.mention, inline=False)
        embed.add_field(name="🕒 В работе с:", value=datetime.datetime.now().strftime("%d.%m.%Y %H:%M"), inline=False)
        embed.set_footer(text=status_line("В работе"))
        embed.color = discord.Color.green()

        try:
            await interaction.channel.edit(name=interaction.channel.name.replace("🕒", "⏳"))
        except Exception:
            pass

        panel_view = AppealPanelView(self.ban_type, interaction.user, self.appeal_number)
        await interaction.message.edit(embed=embed, view=panel_view)
        await interaction.response.send_message("✅ Заявка принята. Панель открыта.", ephemeral=True)
        await log_audit("Взял заявку в работу", interaction.user, interaction.channel, self.ban_type)

        if data:
            member = interaction.guild.get_member(data["user_id"])
            if member:
                await notify_user(member, "📩 Апелляция принята в работу",
                    f"Вашу апелляцию взял в работу сотрудник {interaction.user.mention}.\n\nОжидайте вынесения вердикта.",
                    discord.Color.green())

class VerdictModal(Modal, title="Вердикт по апелляции"):
    verdict_text = TextInput(label="Вердикт (обязательно)", style=discord.TextStyle.paragraph, required=True, max_length=500, placeholder="Причина амнистии/отказа...")

    def __init__(self, decision, ban_type, taken_by):
        super().__init__()
        self.decision = decision
        self.ban_type = ban_type
        self.taken_by = taken_by

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True)
        embed = interaction.message.embeds[0]
        label = "✅ Амнистия" if self.decision == "amnesty" else "❌ Отказ"
        embed.color = discord.Color.green() if self.decision == "amnesty" else discord.Color.red()
        embed.add_field(name="⚖️ Вердикт:", value=f"{label}\n```{self.verdict_text.value}```", inline=False)
        embed.add_field(name="✍️ Вердикт вынес:", value=interaction.user.mention, inline=False)
        embed.set_footer(text=status_line("Вердикт вынесен"))

        data = active_appeals.get(interaction.channel.id)
        if data:
            data["verdict_author"] = interaction.user.id
            data["status"] = "Вердикт вынесен"

        try:
            await interaction.channel.edit(name=interaction.channel.name.replace("⏳", "⚖️"))
        except Exception:
            pass

        gif = create_stamp_gif("ОДОБРЕНО" if self.decision == "amnesty" else "ОТКАЗАНО", (60, 200, 100) if self.decision == "amnesty" else (255, 60, 60))
        file = discord.File(gif, filename="verdict_stamp.gif")
        embed.set_image(url="attachment://verdict_stamp.gif")

        view = CloseOnlyView(self.ban_type, self.taken_by, self.decision, self.verdict_text.value, interaction.user)
        await interaction.message.edit(embed=embed, view=view, attachments=[file])
        await interaction.followup.send("Вердикт сохранён. Нажмите «🔒 Закрыть заявку».", ephemeral=True)
        await log_audit(f"Вынес вердикт: {label}", interaction.user, interaction.channel, self.verdict_text.value)

class CloseOnlyView(View):
    def __init__(self, ban_type, taken_by, decision, verdict, verdict_author):
        super().__init__(timeout=None)
        self.ban_type = ban_type
        self.taken_by = taken_by
        self.decision = decision
        self.verdict = verdict
        self.verdict_author = verdict_author

    def can_use(self, member):
        return member.id == self.taken_by.id or is_leadership(member)

    @discord.ui.button(label="🔒 Закрыть заявку", style=discord.ButtonStyle.danger, custom_id="appeal_close")
    async def close_btn(self, interaction, button):
        if not self.can_use(interaction.user):
            await interaction.response.send_message("⛔ Закрыть может только принявший или Руководство.", ephemeral=True)
            return
        await interaction.response.send_message("🔒 Закрывается...", ephemeral=True)
        data = active_appeals.get(interaction.channel.id)
        applicant = interaction.guild.get_member(data["user_id"]) if data else interaction.user
        label = "Амнистия" if self.decision == "amnesty" else "Отказ"
        await archive_and_delete_channel(interaction.channel, f"{label} — {self.verdict}", interaction.user, self.ban_type, applicant, verdict_author=self.verdict_author)

class AppealPanelView(View):
    def __init__(self, ban_type, taken_by, appeal_number):
        super().__init__(timeout=None)
        self.ban_type = ban_type
        self.taken_by = taken_by
        self.appeal_number = appeal_number

    def can_use(self, member):
        return member.id == self.taken_by.id or is_leadership(member)

    @discord.ui.button(label="✅ Амнистировать", style=discord.ButtonStyle.primary, custom_id="appeal_amnesty")
    async def amnesty_btn(self, interaction, button):
        if not self.can_use(interaction.user):
            await interaction.response.send_message("⛔ Панель доступна только принявшему и Руководству.", ephemeral=True)
            return
        await interaction.response.send_modal(VerdictModal("amnesty", self.ban_type, self.taken_by))

    @discord.ui.button(label="❌ Отказать", style=discord.ButtonStyle.danger, custom_id="appeal_decline")
    async def decline_btn(self, interaction, button):
        if not self.can_use(interaction.user):
            await interaction.response.send_message("⛔ Панель доступна только принявшему и Руководству.", ephemeral=True)
            return
        await interaction.response.send_modal(VerdictModal("decline", self.ban_type, self.taken_by))

    @discord.ui.button(label="🔄 Вернуть в очередь", style=discord.ButtonStyle.secondary, custom_id="appeal_requeue")
    async def requeue_btn(self, interaction, button):
        if not self.can_use(interaction.user):
            await interaction.response.send_message("⛔ Панель доступна только принявшему и Руководству.", ephemeral=True)
            return
        embed = interaction.message.embeds[0]
        embed.fields = [f for f in embed.fields if not f.name.startswith("👤") and not f.name.startswith("⚖️") and not f.name.startswith("✍️") and not f.name.startswith("🕒")]
        embed.color = discord.Color.blurple()
        embed.set_footer(text=status_line("Ожидает рассмотрения"))
        accept_view = AcceptOnlyView(self.ban_type, self.appeal_number)
        await interaction.message.edit(embed=embed, view=accept_view)
        await interaction.response.send_message("🔄 Возвращено в очередь.", ephemeral=True)
        await log_audit("Вернул в очередь", interaction.user, interaction.channel, self.ban_type)

    @discord.ui.button(label="📎 Запросить доказательства", style=discord.ButtonStyle.secondary, custom_id="appeal_request_proof")
    async def request_proof_btn(self, interaction, button):
        if not self.can_use(interaction.user):
            await interaction.response.send_message("⛔ Нет прав.", ephemeral=True)
            return
        data = active_appeals.get(interaction.channel.id)
        if data:
            user = interaction.guild.get_member(data["user_id"])
            if user:
                await interaction.channel.send(f"📎 {user.mention}, пришлите доказательства в этот канал.")
        await interaction.response.send_message("📎 Запрос отправлен.", ephemeral=True)

@bot.command(name="appeals_my")
async def appeals_my(ctx):
    results = []
    for ch_id, data in active_appeals.items():
        if data.get("taken_by") == ctx.author.id:
            ch = bot.get_channel(ch_id)
            if ch:
                results.append(f"• {ch.mention} — {data['type']} ({data['status']})")
    if not results:
        await ctx.send("У вас нет активных заявок.")
    else:
        await ctx.send("\n".join(results[:15]))

@bot.command(name="appeals_history")
async def appeals_history(ctx, user: discord.User):
    hist = appeal_history.get(user.id, [])
    if not hist:
        await ctx.send("У пользователя пока нет истории апелляций.")
        return
    embed = discord.Embed(title=f"История апелляций {user.display_name}", color=discord.Color.blurple())
    for item in hist[-10:]:
        date = datetime.datetime.fromisoformat(item["date"]).strftime("%d.%m.%Y %H:%M")
        embed.add_field(name=date, value=f"Тип: `{item['type']}`\nВердикт: {item['result']}", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="appeals_find")
async def appeals_find(ctx, query: str):
    results = []
    for ch_id, data in active_appeals.items():
        if query.lower() in str(data.get("nickname", "")).lower() or query in str(data.get("user_id", "")):
            ch = bot.get_channel(ch_id)
            if ch:
                results.append(f"• {ch.mention} — {data['type']} ({data['status']})")
    if not results:
        await ctx.send("Активных заявок по запросу не найдено.")
    else:
        await ctx.send("\n".join(results[:10]))

@bot.command(name="appeals_stats")
@commands.has_permissions(administrator=True)
async def appeals_stats(ctx):
    embed = discord.Embed(title="📊 Статистика апелляций", color=discord.Color.gold())
    embed.add_field(name="Всего заявок", value=str(stats["total"]), inline=True)
    embed.add_field(name="Амнистий", value=str(stats["amnesty"]), inline=True)
    embed.add_field(name="Отказов", value=str(stats["decline"]), inline=True)
    embed.add_field(name="Просрочено", value=str(stats["expired"]), inline=True)
    await ctx.send(embed=embed)

@bot.command(name="appeals_blacklist")
@commands.has_permissions(administrator=True)
async def appeals_blacklist(ctx, user: discord.User, action: str = "add"):
    bl = config.get("blacklist", [])
    if action == "add" and user.id not in bl:
        bl.append(user.id)
        config["blacklist"] = bl
        save_config()
        await ctx.send(f"✅ {user.mention} добавлен в чёрный список подачи.")
    elif action == "remove" and user.id in bl:
        bl.remove(user.id)
        config["blacklist"] = bl
        save_config()
        await ctx.send(f"✅ {user.mention} убран из чёрного списка.")
    else:
        await ctx.send("Использование: `!appeals_blacklist @user add|remove`")

@bot.command(name="appeals_panel")
@commands.has_permissions(administrator=True)
async def appeals_panel(ctx):
    overwrites = ctx.channel.overwrites_for(ctx.guild.default_role)
    overwrites.send_messages = False
    overwrites.add_reactions = False
    await ctx.channel.set_permissions(ctx.guild.default_role, overwrite=overwrites)

    async for msg in ctx.channel.history(limit=50):
        if msg.author == bot.user:
            try:
                await msg.delete()
            except discord.Forbidden:
                pass

    embed = discord.Embed(
        title="⚖️ Апелляции • Zarechensk RP",
        description=(
            "Этот раздел предназначен **только для амнистии глобальных и бессрочных ограничений**.\n\n"
            "**Выберите направление:**\n"
            "• 🎮 **Игровая апелляция** — перманентные и длительные блокировки в Roblox.\n"
            "• 💬 **Апелляция сообщества** — пермбан Discord, ЧСП, ЧСА, ЧСФ.\n\n"
            "Технические вопросы, баги, идеи и надзор на форуме не рассматриваются. Срок рассмотрения — до 7 рабочих дней."
        ),
        color=discord.Color.blurple()
    )
    await ctx.send(embed=embed, view=AppealSelectView())

@bot.command(name="selftest")
@commands.has_permissions(administrator=True)
async def selftest(ctx):
    results = []
    def ok(msg): results.append(f"✅ {msg}")
    def fail(msg): results.append(f"❌ {msg}")

    if config["category_id"] and bot.get_channel(config["category_id"]):
        ok("Категория апелляций настроена")
    else:
        fail("Категория апелляций не найдена")

    if config["log_channel_id"] and bot.get_channel(config["log_channel_id"]):
        ok("Лог-канал найден")
    else:
        fail("Лог-канал не найден")

    for name, key in [
        ("Специалист", "role_appeal_specialist"),
        ("Главная комиссия", "role_main_appeal_specialist"),
        ("Следящий за фракциями", "role_faction_supervisor"),
        ("Руководство", "role_project_leadership"),
    ]:
        rid = config.get(key)
        if rid and ctx.guild.get_role(rid):
            ok(f"Роль «{name}» найдена")
        else:
            fail(f"Роль «{name}» не найдена")

    me = ctx.guild.me
    if me.guild_permissions.manage_channels:
        ok("Право Manage Channels есть")
    else:
        fail("Нет права Manage Channels")

    try:
        b = create_banner("Тест", "Вечный бан", "Тест", avatar_url=ctx.author.display_avatar.url)
        if b.getbuffer().nbytes > 1000:
            ok("Баннер генерируется")
        else:
            fail("Баннер пустой")
    except Exception as e:
        fail(f"Ошибка баннера: {e}")

    try:
        g = create_stamp_gif("ТЕСТ")
        if g.getbuffer().nbytes > 500:
            ok("GIF-печать генерируется")
        else:
            fail("GIF-печать пустая")
    except Exception as e:
        fail(f"Ошибка GIF: {e}")

    try:
        bl = config.get("blacklist", [])
        bl.append(-999)
        config["blacklist"] = bl
        if is_blacklisted(-999):
            ok("Чёрный список работает")
        bl.remove(-999)
        config["blacklist"] = bl
    except Exception as e:
        fail(f"Ошибка чёрного списка: {e}")

    errors = [r for r in results if r.startswith("❌")]
    embed = discord.Embed(title="🧪 Отчёт самотестирования", description="\n".join(results), color=discord.Color.green() if not errors else discord.Color.red(), timestamp=datetime.datetime.now())
    embed.set_footer(text=f"Ошибок: {len(errors)}")
    try:
        await ctx.author.send(embed=embed)
        await ctx.send("✅ Отчёт отправлен в ЛС.")
    except discord.Forbidden:
        await ctx.send(embed=embed)

@tasks.loop(minutes=30)
async def reminder_task():
    now = datetime.datetime.now()
    for channel_id, data in list(active_appeals.items()):
        channel = bot.get_channel(channel_id)
        if not channel:
            continue
        if data["taken_by"] is None and (now - data["created_at"]).total_seconds() > 24 * 3600:
            await channel.send("⏰ Напоминание: заявка не взята в работу более 24 часов.")
        if data["taken_by"] is not None and data["status"] == "В работе" and (now - data["created_at"]).total_seconds() > 48 * 3600:
            member = channel.guild.get_member(data["taken_by"])
            if member:
                await channel.send(f"⏰ {member.mention}, напоминание: вердикт не вынесен более 48 часов.")
            lead = channel.guild.get_role(config["role_project_leadership"])
            if lead:
                await channel.send(f"🚨 Эскалация: {lead.mention}, заявка в работе более 48 часов.")
        if now > data["deadline"]:
            applicant = channel.guild.get_member(data["user_id"])
            await channel.send("⌛ Срок рассмотрения истёк. Заявка закрывается автоматически.")
            await archive_and_delete_channel(channel, "Истёк срок рассмотрения", None, data["type"], applicant, expired=True)

@bot.event
async def on_ready():
    print(f"Бот запущен: {bot.user}")
    bot.add_view(AppealSelectView())
    reminder_task.start()

@bot.event
async def on_message_delete(message):
    if message.channel.id in active_appeals and message.author != bot.user:
        embed = discord.Embed(
            title="🗑️ Удалённое сообщение в апелляции",
            description=f"Канал: {message.channel.mention}\nАвтор: {message.author.mention}\nСодержимое: {message.content[:500]}",
            color=discord.Color.red(),
            timestamp=datetime.datetime.now()
        )
        await send_log(embed)

bot.run(TOKEN)