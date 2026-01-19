import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont, ImageOps
import io
import os
import aiohttp 
import asyncio
import random # Thêm thư viện random
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
import traceback

# --- MONGODB DRIVER ---
import motor.motor_asyncio

# --- KEEP ALIVE (ĐÃ BẬT LẠI CHO RENDER) ---
try:
    from keep_alive import keep_alive
    keep_alive()
except ImportError:
    pass

# --- 1. CẤU HÌNH & KẾT NỐI DB ---
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')
MONGO_URI = os.getenv('MONGO_URI')

if not MONGO_URI:
    print("❌ Lỗi: Chưa có MONGO_URI trong file .env")

# Kết nối MongoDB
# Thêm tlsAllowInvalidCertificates=True để tránh lỗi SSL trên một số mạng
try:
    cluster = motor.motor_asyncio.AsyncIOMotorClient(MONGO_URI)
    db = cluster["DiscordBotDB"]
    users_col = db["users"]
    wars_col = db["wars"]
    config_col = db["config"]
    print("✅ MongoDB Connected!")
except Exception as e:
    print(f"❌ MongoDB Connection Error: {e}")

ADMIN_USER_ID = 626404653139099648 # Thay bằng ID của bạn
VN_TZ = timezone(timedelta(hours=7))
active_ping_tasks = {}

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# --- 2. CONFIG ROLES & MODES ---
RANK_ADMIN_ROLES = []
WAR_ADMIN_ROLES = []

DEFAULT_RANK_ROLES = [
    1457773603339898910, 1457773886450962493, 1457773982895046829, 
    1457774045037727745, 1457773412872359997
]
DEFAULT_WAR_ROLES = [
    1453756074439086164, 
    1457777246524932236
]

GAME_MODES = ["Regular", "Semi", "Full-Rush", "Full Passive", "Prime", "Flow State"]

async def update_role_config(type_role, role_id):
    global RANK_ADMIN_ROLES, WAR_ADMIN_ROLES
    if type_role == "rank":
        if role_id not in RANK_ADMIN_ROLES:
            RANK_ADMIN_ROLES.append(role_id)
            await config_col.update_one(
                {"_id": "main_config"}, 
                {"$set": {"rank_roles": RANK_ADMIN_ROLES}}, 
                upsert=True
            )
            return True
    elif type_role == "war":
        if role_id not in WAR_ADMIN_ROLES:
            WAR_ADMIN_ROLES.append(role_id)
            await config_col.update_one(
                {"_id": "main_config"}, 
                {"$set": {"war_roles": WAR_ADMIN_ROLES}}, 
                upsert=True
            )
            return True
    return False

# --- 3. COLORS & STATS SYSTEM ---

# Danh sách Rank để tính điểm (Index càng cao điểm càng cao)
RANK_ORDER = [
    "F", "D", "C", "B", "A", "S", "SS", "SSS", "SSS+", 
    "SR", "SR+", "SSR", "SSR+", "UR", "UR+", "LR", "LR+", 
    "MR", "MR+", "X", "XX", "XXX", "EX", "DX", 
    "UNMEASURABLE", "UNDETECTABLE"
]

RANK_COLORS = {
    "D": "#808080", "C": "#FFA500", "F": "#FFFFFF", "B": "#DC143C",
    "A": "#00008B", "S": "#87CEEB", "SS": "#FF4500", "SSS": "#000000", "SSS+": "#000000",
    "SR": "#800080", "SR+": "#9932CC",
    "SSR": "#FFD700", "SSR+": "#DAA520",
    "UR": "#FF0000", "UR+": "#8B0000",
    "LR": "#00FFFF", "LR+": "#00CED1",
    "MR": "#FF00FF", "MR+": "#C71585",
    "X": "#000000", "XX": "#000000", "XXX": "#000000",
    "EX": "#000000", "DX": "#000000",
    "UNMEASURABLE": "#000000", "UNDETECTABLE": "#000000"
}

LIST_STATS = [
    "Counter Dash", "Rush", "Passive", "M1 Trade", "M1 Catch", "Tech",
    "Block", "Reflex", "Combat IQ", "Creativity"
]

# --- 4. ROBLOX API ---
async def get_roblox_avatar(username):
    async with aiohttp.ClientSession() as session:
        try:
            payload = {"usernames": [username], "excludeBannedUsers": True}
            async with session.post("https://users.roblox.com/v1/usernames/users", json=payload) as resp:
                data = await resp.json()
                if not data['data']: return None
                user_id = data['data'][0]['id']
            thumb_url = f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={user_id}&size=420x420&format=Png&isCircular=false"
            async with session.get(thumb_url) as resp:
                data = await resp.json()
                image_url = data['data'][0]['imageUrl']
            async with session.get(image_url) as resp: return await resp.read()
        except: return None

# --- 5. HÀM VẼ ẢNH (LOGIC MỚI) ---
def draw_text_with_shadow(draw, pos, text, font, text_color, shadow_color, offset=(2,2), align="left", anchor=None):
    x, y = pos
    draw.text((x + offset[0], y + offset[1]), text, font=font, fill=shadow_color, align=align, anchor=anchor)
    draw.text((x, y), text, font=font, fill=text_color, align=align, anchor=anchor)

def draw_aura_text(draw, pos, text, font):
    x, y = pos
    for off_x in range(-4, 5, 2):
        for off_y in range(-4, 5, 2):
            draw.text((x + off_x, y + off_y), text, font=font, fill="#696969") 
    draw.text((x, y), text, font=font, fill="black")
    draw.text((x, y), text, font=font, fill=None, stroke_width=1, stroke_fill="white")

def get_rank_points(rank_str):
    """Tính điểm dựa trên vị trí trong RANK_ORDER (F=1, D=2...)"""
    clean = rank_str.replace("Rank ", "").strip()
    if clean in RANK_ORDER:
        return RANK_ORDER.index(clean) + 1 
    return 0

def generate_stats_card(username, display_name, guild_name, stats_dict, feat_text, mode_name, avatar_bytes):
    try:
        # --- 1. TÍNH ĐIỂM & CHỌN BACKGROUND ---
        total_points = 0
        undetect_count = 0
        
        for label in LIST_STATS:
            raw_rank = stats_dict.get(label, "F")
            clean_rank = raw_rank.replace("Rank ", "").strip()
            
            points = get_rank_points(raw_rank)
            total_points += points
            
            if clean_rank == "UNDETECTABLE":
                undetect_count += 1

        # Logic chọn Background
        bg_path = "assets/bg.png" 
        is_totally_hidden = False
        
        if undetect_count == len(LIST_STATS): 
            # Nếu 10 dòng đều là UNDETECTABLE -> Dùng bg bí ẩn và ẩn hết info
            bg_path = "assets/BgUndetect.png"
            is_totally_hidden = True 
        elif total_points >= 100:
            bg_path = "assets/Bg100Point.png"
        elif total_points >= 75:
            bg_path = "assets/Bg75Point.png"
        elif total_points >= 50:
            bg_path = "assets/Bg50Point.png"
        elif total_points >= 25:
            bg_path = "assets/Bg25Point.png"
        
        # Fallback về bg mặc định nếu file không tồn tại
        if not os.path.exists(bg_path): bg_path = "assets/bg.png"

        font_path = "assets/font.ttf"
        if not os.path.exists(bg_path): return None, f"❌ Thiếu file: {bg_path}"
        if not os.path.exists(font_path): return None, "❌ Thiếu file: assets/font.ttf"

        base_img = Image.open(bg_path).convert("RGBA").resize((1920, 1080))
        draw = ImageDraw.Draw(base_img)
        
        try:
            font_name = ImageFont.truetype(font_path, 55)
            font_label_small = ImageFont.truetype(font_path, 35) 
            font_rank_small = ImageFont.truetype(font_path, 38)
            font_feat = ImageFont.truetype(font_path, 35) 
            font_label = ImageFont.truetype(font_path, 40) 
            font_mode = ImageFont.truetype(font_path, 45)
        except Exception as e:
            return None, f"❌ Lỗi Font: {e}"

        # --- 2. VẼ THÔNG TIN (CHỈ VẼ NẾU KHÔNG BỊ ẨN) ---
        if not is_totally_hidden:
            
            # A. AVATAR
            avatar_x = 320
            avatar_y = 70
            avatar_size = (350, 285) 

            if avatar_bytes:
                try:
                    avatar_img = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
                    avatar_img = avatar_img.resize(avatar_size) 
                    base_img.paste(avatar_img, (avatar_x, avatar_y), avatar_img)
                except: pass
            else:
                draw_text_with_shadow(draw, (avatar_x + 50, avatar_y + 100), "(No Avatar)", font_label, "gray", "black")

            # B. TÊN & MODE
            draw_text_with_shadow(draw, (1000, 120), username, font_name, "white", "black")
            draw_text_with_shadow(draw, (1000, 200), display_name, font_name, "yellow", "black") 
            
            # Tên Mode
            draw_text_with_shadow(draw, (1000, 280), f"Mode: {mode_name}", font_mode, "#00FFFF", "black")

            # C. FEAT (Global)
            if feat_text:
                draw_text_with_shadow(draw, (200, 460), feat_text, font_feat, "orange", "black")

            # D. STATS BARS
            start_x_small = 930 
            start_y_small = 460 
            row_gap_small = 55 
            
            for i, label in enumerate(LIST_STATS):
                current_y = start_y_small + (i * row_gap_small)
                raw_rank = stats_dict.get(label, "F")
                clean_rank = raw_rank.replace("Rank ", "").strip()
                
                draw_text_with_shadow(draw, (start_x_small, current_y), f"{label}:", font_label_small, "white", "black")
                
                rank_img_x_small = 1190 
                rank_text_x_small = 1500 
                vertical_offset_small = 5

                # Icon Rank nhỏ
                rank_img_path = f"assets/Rank{clean_rank}.png"
                if os.path.exists(rank_img_path):
                    rank_img = Image.open(rank_img_path).convert("RGBA")
                    r_w, r_h = rank_img.size
                    target_h = 30
                    ratio = target_h / r_h
                    rank_img = rank_img.resize((int(r_w * ratio), target_h))
                    base_img.paste(rank_img, (rank_img_x_small, current_y + vertical_offset_small), rank_img)
                else:
                    draw_text_with_shadow(draw, (rank_img_x_small, current_y), "(No Img)", font_label_small, "gray", "black")

                # Chữ Rank
                if clean_rank in ["SSS+", "X", "XX", "XXX", "EX", "DX", "UNMEASURABLE", "UNDETECTABLE"]:
                    draw_aura_text(draw, (rank_text_x_small, current_y + vertical_offset_small), raw_rank, font_rank_small)
                else:
                    draw_text_with_shadow(draw, (rank_text_x_small, current_y + vertical_offset_small), raw_rank, font_rank_small, RANK_COLORS.get(clean_rank, "white"), "black")

        # NẾU BỊ ẨN -> CHỈ TRẢ VỀ ẢNH NỀN TRỐNG

        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            # FIX: Trả về 2 giá trị (bytes, None) để khớp với code gọi
            return image_binary.read(), None
            
    except Exception as e:
        traceback.print_exc()
        return None, f"❌ Lỗi Code: {e}"

def generate_war_card(guild_name, guild_icon_bytes, enemy_name, enemy_icon_bytes, time_str):
    try:
        bg_path = "assets/warbg.png" 
        font_path = "assets/font.ttf"

        if not os.path.exists(bg_path): return None, "❌ Thiếu file: assets/warbg.png"
        
        base_img = Image.open(bg_path).convert("RGBA").resize((1920, 1080))
        draw = ImageDraw.Draw(base_img)

        try:
            font_big = ImageFont.truetype(font_path, 40) 
            font_time = ImageFont.truetype(font_path, 90) 
        except:
            font_big = font_time = ImageFont.load_default()

        # Left Side
        draw_text_with_shadow(draw, (480, 200), guild_name, font_big, "white", "black", anchor="mm")
        if guild_icon_bytes:
            try:
                icon_img = Image.open(io.BytesIO(guild_icon_bytes)).convert("RGBA")
                icon_img = icon_img.resize((400, 400))
                base_img.paste(icon_img, (280, 350), icon_img)
            except: pass

        # Right Side
        draw_text_with_shadow(draw, (1440, 200), enemy_name, font_big, "white", "black", anchor="mm")
        if enemy_icon_bytes:
            try:
                enemy_img = Image.open(io.BytesIO(enemy_icon_bytes)).convert("RGBA")
                enemy_img = enemy_img.resize((400, 400))
                base_img.paste(enemy_img, (1240, 350), enemy_img)
            except: pass

        # Center
        draw_text_with_shadow(draw, (960, 540), time_str, font_time, "yellow", "black", anchor="mm")

        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            # FIX: Trả về 2 giá trị (bytes, None) để khớp với code gọi
            return image_binary.read(), None

    except Exception as e:
        traceback.print_exc()
        return None, f"❌ Lỗi War Image: {e}"

# 🔥 TÍNH NĂNG MỚI: TẠO ẢNH SHIP 🔥
def generate_ship_image(avatar1_bytes, avatar2_bytes, score):
    try:
        width, height = 800, 300
        # Màu nền tối
        bg_color = (44, 47, 51) 
        base_img = Image.new("RGBA", (width, height), bg_color)
        draw = ImageDraw.Draw(base_img)
        
        # Load font
        try:
            font_path = "assets/font.ttf"
            font_score = ImageFont.truetype(font_path, 60)
        except:
            font_score = ImageFont.load_default()

        # Xử lý Avatar (Tròn hoặc Vuông tùy ý, ở đây để Vuông bo góc nhẹ)
        size = (250, 250)
        
        # Avatar 1
        if avatar1_bytes:
            try:
                p1 = Image.open(io.BytesIO(avatar1_bytes)).convert("RGBA").resize(size)
            except:
                p1 = Image.new("RGBA", size, (100, 100, 100))
        else:
            p1 = Image.new("RGBA", size, (100, 100, 100))
            
        # Avatar 2
        if avatar2_bytes:
            try:
                p2 = Image.open(io.BytesIO(avatar2_bytes)).convert("RGBA").resize(size)
            except:
                p2 = Image.new("RGBA", size, (100, 100, 100))
        else:
            p2 = Image.new("RGBA", size, (100, 100, 100))

        # Paste Avatar
        base_img.paste(p1, (25, 25))
        base_img.paste(p2, (525, 25))

        # Vẽ số điểm ở giữa
        color = "red"
        if score < 50: color = "gray"
        elif score == 100: color = "gold"
        
        text = f"{score}%"
        draw_text_with_shadow(draw, (400, 130), text, font_score, color, "black", anchor="mm")

        # Vẽ thanh Bar ở dưới
        bar_x = 25
        bar_y = 280
        bar_w = 750
        bar_h = 15
        
        # Background bar
        draw.rectangle((bar_x, bar_y, bar_x + bar_w, bar_y + bar_h), fill=(80, 80, 80))
        # Fill bar
        fill_w = int(bar_w * (score / 100))
        if fill_w > 0:
            draw.rectangle((bar_x, bar_y, bar_x + fill_w, bar_y + bar_h), fill=color)

        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            return image_binary.read()
    except Exception as e:
        print(f"Ship image error: {e}")
        return None

# --- 6. PING TASK & HELPER ---
async def schedule_war_ping(channel, delay_seconds, mentions, war_time_str, server_id):
    try:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
            
        ping_msg = f"📢 **WAR STARTED!** ({war_time_str})\nGet ready fighters!\n{mentions}"
        try:
            if channel: await channel.send(ping_msg)
        except: pass
        
        if server_id in active_ping_tasks:
            del active_ping_tasks[server_id]
            
        # FIX: KHÔNG XÓA DATA SAU KHI PING ĐỂ GIỮ CHO RESULTS
        # await wars_col.delete_one({"_id": str(server_id)})
            
    except asyncio.CancelledError:
        pass
    except Exception as e:
        print(f"Ping error: {e}")

# 🔥 TÍNH NĂNG MỚI: RESTORE PING (HỒI SINH DATA) 🔥
async def restore_active_wars():
    print("🔄 Restoring active wars from DB...")
    count = 0
    # Quét DB tìm các war chưa diễn ra
    async for war in wars_col.find():
        try:
            server_id = war["_id"]
            timestamp = war.get("timestamp")
            channel_id = war.get("channel_id")
            mentions_str = war.get("mentions_str", "") # Lấy chuỗi mention đã lưu
            display_time = war.get("display_time", "")
            
            # Kiểm tra thời gian còn lại
            if timestamp and channel_id:
                now_ts = datetime.now().timestamp()
                delay = timestamp - now_ts
                
                if delay > 0:
                    # Nếu còn thời gian -> Lên lịch lại
                    channel = bot.get_channel(channel_id)
                    # Nếu channel chưa có trong cache (bot vừa bật), fetch nó
                    if not channel:
                        try:
                            channel = await bot.fetch_channel(channel_id)
                        except:
                            pass
                    
                    if channel:
                        task = bot.loop.create_task(schedule_war_ping(channel, delay, mentions_str, display_time, server_id))
                        active_ping_tasks[server_id] = task
                        count += 1
                        print(f"   -> Restored ping for Server {server_id} in {int(delay)}s")
                    else:
                        print(f"   -> Channel {channel_id} not found for Server {server_id}")
                else:
                    # Nếu đã quá hạn trong lúc bot tắt -> KHÔNG XÓA DATA, CHỈ IN LOG
                    # await wars_col.delete_one({"_id": server_id})
                    print(f"   -> War already started for Server {server_id} (Data kept for results)")
        except Exception as e:
            print(f"❌ Error restoring war {war.get('_id')}: {e}")
    print(f"✅ Restored {count} active ping tasks.")

# 🔥 TÍNH NĂNG MỚI: TÍNH GIỜ THEO ZONE 🔥
def calculate_war_datetime(day_choice: str, time_str: str, offset_hours: int = 7):
    # Tạo timezone target (VNT hoặc SGT)
    target_tz = timezone(timedelta(hours=offset_hours))
    now_target = datetime.now(target_tz)
    target_date = now_target.date()
    
    d = day_choice.lower()
    
    if d == "tomorrow" or d == "tmrw":
        target_date += timedelta(days=1)
    elif d == "next week":
        target_date += timedelta(days=7)
    elif d in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]:
        weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        target_weekday_index = weekdays.index(d)
        current_weekday_index = now_target.weekday()
        days_ahead = target_weekday_index - current_weekday_index
        if days_ahead <= 0: days_ahead += 7
        target_date += timedelta(days=days_ahead)
    
    try:
        t_struct = datetime.strptime(time_str, "%H:%M").time()
        final_dt = datetime.combine(target_date, t_struct).replace(tzinfo=target_tz)
        if d == "today" and final_dt < now_target:
             final_dt += timedelta(days=1)
        return final_dt
    except ValueError:
        return None

# --- 7. BOT EVENTS ---

@bot.event
async def on_ready():
    global RANK_ADMIN_ROLES, WAR_ADMIN_ROLES
    print(f'Bot Online: {bot.user}')
    
    # Load Config từ DB
    config = await config_col.find_one({"_id": "main_config"})
    if config:
        RANK_ADMIN_ROLES = config.get("rank_roles", DEFAULT_RANK_ROLES)
        WAR_ADMIN_ROLES = config.get("war_roles", DEFAULT_WAR_ROLES)
        print(f"✅ Config loaded.")
    else:
        await config_col.insert_one({
            "_id": "main_config",
            "rank_roles": DEFAULT_RANK_ROLES,
            "war_roles": DEFAULT_WAR_ROLES
        })
        RANK_ADMIN_ROLES = DEFAULT_RANK_ROLES
        WAR_ADMIN_ROLES = DEFAULT_WAR_ROLES
        print(f"⚠️ Created default config.")

    # Chạy hồi sinh War
    await restore_active_wars()
    
    # LOAD EXTENSIONS (MUSIC & TOPPLAYER)
    loaded_cogs = []
    try:
        # Load Music Cog (Nếu chưa load)
        if "music_cog" not in bot.extensions:
            await bot.load_extension("music_cog")
            loaded_cogs.append("Music")
    except Exception as e: print(f"❌ Music Cog error: {e}")

    try:
        # Load TopPlayer Cog (Nếu chưa load)
        if "topplayer_cog" not in bot.extensions:
            await bot.load_extension("topplayer_cog")
            loaded_cogs.append("TopPlayer")
    except Exception as e: print(f"❌ TopPlayer Cog error: {e}")

    print(f"✅ Loaded Cogs: {', '.join(loaded_cogs)}")

    print('⏳ Syncing commands...')
    try:
        await bot.tree.sync()
        print('✅ Commands synced!')
    except Exception as e:
        print(f'❌ Failed to sync: {e}')

@bot.command()
async def cleardupes(ctx):
    if ctx.author.id != ADMIN_USER_ID: return
    bot.tree.clear_commands(guild=ctx.guild)
    await bot.tree.sync(guild=ctx.guild)
    await ctx.send("✅ Cleared Guild Commands.")

@bot.command()
async def sync(ctx):
    if ctx.author.id != ADMIN_USER_ID: return
    await ctx.send("⏳ Syncing...")
    try:
        await bot.tree.sync()
        await ctx.send("✅ Global Sync Done!")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command()
async def clear_slash(ctx):
    if ctx.author.id != ADMIN_USER_ID: return
    bot.tree.clear_commands(guild=None)
    await bot.tree.sync()
    await ctx.send("🗑️ Cleared ALL Global commands.")

# --- 8. QUẢN LÝ QUYỀN ---

@bot.tree.command(name="add_war_manager", description="Add role for War commands")
@app_commands.describe(role="Select role")
async def add_war_manager(interaction: discord.Interaction, role: discord.Role):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ Admin only.", ephemeral=True)
    if await update_role_config("war", role.id):
        await interaction.response.send_message(f"✅ Added {role.mention} to War Managers.")
    else:
        await interaction.response.send_message(f"ℹ️ Already added.", ephemeral=True)

@bot.tree.command(name="add_rank_manager", description="Add role for Rank commands")
@app_commands.describe(role="Select role")
async def add_rank_manager(interaction: discord.Interaction, role: discord.Role):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ Admin only.", ephemeral=True)
    if await update_role_config("rank", role.id):
        await interaction.response.send_message(f"✅ Added {role.mention} to Rank Managers.")
    else:
        await interaction.response.send_message(f"ℹ️ Already added.", ephemeral=True)

# --- 9. LỆNH NGƯỜI DÙNG (CÓ MODE) ---

@bot.tree.command(name="mystats", description="View stats with Mode")
@app_commands.describe(user="Select User", username="Roblox Username", mode="Select Mode (Default: Regular)")
@app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in GAME_MODES])
async def mystats(interaction: discord.Interaction, user: discord.Member = None, username: str = None, mode: app_commands.Choice[str] = None):
    await interaction.response.defer()
    try:
        target = user or interaction.user
        user_id = str(target.id) 
        guild_name = interaction.guild.name if interaction.guild else "DM"
        roblox_name = username if username else target.display_name
        
        selected_mode = mode.value if mode else "Regular"

        avatar_bytes = await get_roblox_avatar(roblox_name)
        
        user_doc = await users_col.find_one({"_id": user_id})
        if not user_doc: user_doc = {}
        
        # Feat Global, Stats theo Mode
        feat_text = user_doc.get("feat", "")
        mode_stats = user_doc.get(selected_mode, {})
        final_stats = {stat: mode_stats.get(stat, "F") for stat in LIST_STATS}

        img_data, error_msg = await bot.loop.run_in_executor(None, generate_stats_card, target.name, roblox_name, guild_name, final_stats, feat_text, selected_mode, avatar_bytes)
        
        if img_data: 
            await interaction.followup.send(content=f"Stats for {target.mention} | Mode: **{selected_mode}**", file=discord.File(io.BytesIO(img_data), filename="stats.png"))
        else: 
            await interaction.followup.send(f"❌ {error_msg}")
    except Exception as e:
        print(f"Error in mystats: {e}")
        await interaction.followup.send(f"❌ An error occurred: {e}")

@bot.tree.command(name="setfeat", description="Set Feat (Global for all modes)")
@app_commands.describe(user="Select User", feat="Feat Text")
async def setfeat(interaction: discord.Interaction, user: discord.Member, feat: str):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    await users_col.update_one({"_id": str(user.id)}, {"$set": {"feat": feat}}, upsert=True)
    await interaction.response.send_message(f"✅ Set feat for {user.mention}: **{feat}**")

# Moved rank_autocomplete here to be available for setrank
async def rank_autocomplete(interaction: discord.Interaction, current: str):
    ranks = list(RANK_COLORS.keys())
    return [app_commands.Choice(name=r, value=r) for r in ranks if current.lower() in r.lower()][:25]

@bot.tree.command(name="setrank", description="Set Rank for a specific Mode")
@app_commands.describe(user="Select User", stat="Stat Name", rank="Rank Value", mode="Select Mode (Default: Regular)")
@app_commands.choices(stat=[app_commands.Choice(name=s, value=s) for s in LIST_STATS])
@app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in GAME_MODES])
@app_commands.autocomplete(rank=rank_autocomplete)
async def setrank(interaction: discord.Interaction, user: discord.Member, stat: app_commands.Choice[str], rank: str, mode: app_commands.Choice[str] = None):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator): return await interaction.response.send_message("❌ No.", ephemeral=True)
    
    if rank not in RANK_COLORS:
        if f"Rank {rank}" in RANK_COLORS: rank = f"Rank {rank}"
        elif rank.replace("Rank ", "") in RANK_COLORS: rank = rank.replace("Rank ", "")
        else: return await interaction.response.send_message(f"❌ Invalid rank.", ephemeral=True)

    selected_mode = mode.value if mode else "Regular"

    # Lưu theo key nested: "Regular.Combat IQ"
    await users_col.update_one(
        {"_id": str(user.id)}, 
        {"$set": {f"{selected_mode}.{stat.value}": rank}}, 
        upsert=True
    )
    await interaction.response.send_message(f"✅ Set {user.mention} | **{selected_mode}** | {stat.value} -> {rank}")

@bot.tree.command(name="resetrank", description="Reset Stats (Specific Mode or ALL)")
@app_commands.describe(user="Select User", mode="Select Mode to reset (Empty = RESET ALL)")
@app_commands.choices(mode=[app_commands.Choice(name=m, value=m) for m in GAME_MODES])
async def resetrank(interaction: discord.Interaction, user: discord.Member, mode: app_commands.Choice[str] = None):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator): return await interaction.response.send_message("❌ No.", ephemeral=True)
    
    if mode:
        # Xóa 1 mode cụ thể
        await users_col.update_one({"_id": str(user.id)}, {"$unset": {mode.value: ""}})
        await interaction.response.send_message(f"✅ Reset stats for mode **{mode.value}** of {user.mention}.")
    else:
        # Xóa toàn bộ user data
        result = await users_col.delete_one({"_id": str(user.id)})
        if result.deleted_count > 0:
            await interaction.response.send_message(f"✅ **FULL RESET** for {user.mention}.")
        else:
            await interaction.response.send_message("ℹ️ User data is already clean.")

# 🔥 LỆNH MỚI: SHIP COUPLE 🔥
@bot.tree.command(name="ship", description="Check love compatibility")
@app_commands.describe(user1="First user", user2="Second user (Optional)")
async def ship(interaction: discord.Interaction, user1: discord.Member, user2: discord.Member = None):
    await interaction.response.defer()
    
    # Nếu không chọn user2 -> Ship bản thân với user1
    if user2 is None:
        user2 = user1
        user1 = interaction.user

    # Tính điểm Random (Có thể thêm seed nếu muốn cố định)
    score = random.randint(0, 100)
    
    # Nhận xét
    comment = ""
    if score < 20: comment = "💔 No hope..."
    elif score < 50: comment = "😐 Friendzone?"
    elif score < 80: comment = "❤️ Cute couple!"
    elif score < 100: comment = "💖 Perfect match!"
    else: comment = "💍 GET MARRIED NOW!"

    # Lấy Avatar
    try:
        av1 = await user1.avatar.read() if user1.avatar else None
    except: av1 = None
    
    try:
        av2 = await user2.avatar.read() if user2.avatar else None
    except: av2 = None

    # Tạo ảnh
    img_data = await bot.loop.run_in_executor(None, generate_ship_image, av1, av2, score)

    if img_data:
        file = discord.File(io.BytesIO(img_data), filename="ship.png")
        embed = discord.Embed(title="💘 Matchmaking Result", description=f"**{user1.display_name}** 💞 **{user2.display_name}**\n**{score}%** - {comment}", color=0xff69b4)
        embed.set_image(url="attachment://ship.png")
        await interaction.followup.send(embed=embed, file=file)
    else:
        await interaction.followup.send(f"**{user1.display_name}** 💞 **{user2.display_name}**: **{score}%**\n{comment}")

# --- WAR COMMANDS ---
@bot.tree.command(name="setwar", description="Set War Info")
@app_commands.describe(
    enemy_logo="Upload Enemy Clan Logo",
    zone="Select Timezone (Default: VNT+7)"
)
@app_commands.choices(day=[
    app_commands.Choice(name="Today", value="Today"),
    app_commands.Choice(name="Tomorrow", value="Tomorrow"),
    app_commands.Choice(name="Monday", value="Monday"),
    app_commands.Choice(name="Tuesday", value="Tuesday"),
    app_commands.Choice(name="Wednesday", value="Wednesday"),
    app_commands.Choice(name="Thursday", value="Thursday"),
    app_commands.Choice(name="Friday", value="Friday"),
    app_commands.Choice(name="Saturday", value="Saturday"),
    app_commands.Choice(name="Sunday", value="Sunday"),
    app_commands.Choice(name="Next Week", value="Next Week")
])
@app_commands.choices(zone=[
    app_commands.Choice(name="VNT (UTC+7)", value="7"),
    app_commands.Choice(name="SGT (UTC+8)", value="8")
])
async def setwar(interaction: discord.Interaction, day: app_commands.Choice[str], time: str, enemy: str, enemy_logo: discord.Attachment, zone: app_commands.Choice[str] = None, m1: discord.Member = None, m2: discord.Member = None, m3: discord.Member = None, m4: discord.Member = None, m5: discord.Member = None):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    await interaction.response.defer()
    server_id = str(interaction.guild_id)
    if server_id in active_ping_tasks: active_ping_tasks[server_id].cancel()

    members = [m for m in [m1, m2, m3, m4, m5] if m is not None]
    lineup_names = [m.display_name for m in members]
    lineup_ids = [m.id for m in members]
    mentions_str = " ".join([m.mention for m in members])

    # Xác định Zone (Mặc định +7 nếu không chọn)
    offset = int(zone.value) if zone else 7
    zone_label = "SGT" if offset == 8 else "VNT"

    target_dt = calculate_war_datetime(day.value, time, offset)
    if not target_dt: return await interaction.followup.send("❌ Invalid time (HH:MM).")

    display_time_str = f"{target_dt.strftime('%A %H:%M')} ({zone_label})"
    
    guild_name = interaction.guild.name
    guild_icon_bytes = None
    if interaction.guild.icon:
        try: guild_icon_bytes = await interaction.guild.icon.read()
        except: pass
    
    enemy_icon_bytes = None
    try: enemy_icon_bytes = await enemy_logo.read()
    except: pass

    # Tạo ảnh War (Chỉ hiển thị giờ và phút, không cần kèm Zone vì dài quá)
    img_data, error = await bot.loop.run_in_executor(None, generate_war_card, guild_name, guild_icon_bytes, enemy, enemy_icon_bytes, time)

    # Lưu Data vào DB (Kèm channel_id và mentions_str để hồi sinh sau này)
    war_data = {
        "time": time, 
        "display_time": display_time_str, 
        "enemy": enemy,
        "lineup_names": lineup_names,
        "lineup_ids": lineup_ids,
        "timestamp": target_dt.timestamp(),
        "channel_id": interaction.channel_id, # Cần thiết để gửi tin nhắn sau restart
        "mentions_str": mentions_str          # Cần thiết để ping
    }
    await wars_col.update_one({"_id": server_id}, {"$set": war_data}, upsert=True)
    
    # Tính delay dựa trên thời gian thực (UTC)
    now_ts = datetime.now().timestamp()
    delay = target_dt.timestamp() - now_ts
    
    msg = f"✅ **WAR SET!**\n🆚 {enemy}\n🕒 {display_time_str}\n📋 Lineup: {mentions_str}\n*Ping in {int(delay/60)}m*"
    
    if img_data: await interaction.followup.send(content=msg, file=discord.File(io.BytesIO(img_data), filename="war_card.png"))
    else: await interaction.followup.send(f"{msg}\n(⚠️ Image Error: {error})")

    if delay > 0:
        task = bot.loop.create_task(schedule_war_ping(interaction.channel, delay, mentions_str, display_time_str, server_id))
        active_ping_tasks[server_id] = task

async def results_autocomplete(interaction: discord.Interaction, current: str):
    server_id = str(interaction.guild_id)
    war = await wars_col.find_one({"_id": server_id})
    if war: return [app_commands.Choice(name=f"Result vs: {war.get('enemy', 'Unknown')}", value=server_id)]
    return []

@bot.tree.command(name="results", description="Post Match Results")
@app_commands.describe(score="e.g. 5-0 to FAS", mvps="Mention the MVPs", image="Match Result Screenshot")
@app_commands.autocomplete(enemy=results_autocomplete)
async def results(interaction: discord.Interaction, enemy: str, score: str, mvps: str, image: discord.Attachment = None):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    server_id = str(interaction.guild_id)
    war = await wars_col.find_one({"_id": server_id})

    valid = False
    if enemy == server_id and war: valid = True
    elif war and war.get('enemy', '').strip().lower() == enemy.strip().lower(): valid = True

    if not valid:
        if war: return await interaction.response.send_message(f"❌ Active war is vs **{war.get('enemy')}**.", ephemeral=True)
        else: return await interaction.response.send_message("❌ No active war.", ephemeral=True)

    enemy_name = war.get("enemy", "Unknown")
    guild_name = interaction.guild.name

    if server_id in active_ping_tasks:
        active_ping_tasks[server_id].cancel()
        del active_ping_tasks[server_id]

    await wars_col.delete_one({"_id": server_id})

    content = f"# {guild_name} VS {enemy_name}\n{score}\nMVP {mvps}"
    if image:
        try:
            file = await image.to_file()
            await interaction.response.send_message(content=content, file=file)
        except:
            await interaction.response.send_message(content=content + "\n*(Image upload failed)*")
    else:
        await interaction.response.send_message(content=content)

async def cancelwar_autocomplete(interaction: discord.Interaction, current: str):
    server_id = str(interaction.guild_id)
    war = await wars_col.find_one({"_id": server_id})
    if war: return [app_commands.Choice(name=f"Cancel War: {war.get('enemy')}", value=server_id)]
    return []

@bot.tree.command(name="cancelwar", description="Cancel active war")
@app_commands.autocomplete(confirm=cancelwar_autocomplete)
async def cancelwar(interaction: discord.Interaction, confirm: str):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    server_id = str(interaction.guild_id)
    if confirm != server_id: return await interaction.response.send_message("❌ Invalid.", ephemeral=True)

    war = await wars_col.find_one({"_id": server_id})
    if war:
        enemy = war.get("enemy", "Unknown")
        await wars_col.delete_one({"_id": server_id})
        if server_id in active_ping_tasks:
            active_ping_tasks[server_id].cancel()
            del active_ping_tasks[server_id]
        await interaction.response.send_message(f"✅ Cancelled war against **{enemy}**.")
    else:
        await interaction.response.send_message("❌ No active war found.", ephemeral=True)

if TOKEN:
    bot.run(TOKEN)
