import discord
from discord import app_commands
from discord.ext import commands
import motor.motor_asyncio
import os
import aiohttp
import io
import asyncio
from PIL import Image, ImageDraw # Thư viện xử lý ảnh
from dotenv import load_dotenv

# Load env để lấy kết nối DB riêng cho Cog này
load_dotenv()
MONGO_URI = os.getenv('MONGO_URI')

# Link ảnh đường kẻ (Line GIF)
LINE_IMG_URL = "https://cdn.discordapp.com/attachments/1394724894637428849/1462685639421198409/53253253252.gif?ex=696f17a7&is=696dc627&hm=e2636acbc8884770c0179631b7b2c244a0d3e934eb31853d88d4d474f0bbd8b6&" 
# Link ảnh Banner cho Header
BANNER_IMG_URL = "https://cdn.discordapp.com/attachments/1394724894637428849/1462693915382513696/65463453423432.png?ex=696f1f5c&is=696dcddc&hm=5a03f16df59fbf666991b091b36a5fc404da6cfcb2183ea48dc3f24ba28cea4d&"

# Hàm vẽ ảnh Top 10 Banner (Chạy sync trong executor)
def generate_top10_banner(avatars_bytes):
    try:
        # Cấu hình kích thước
        slot_width = 200 # Chiều rộng mỗi người
        height = 600     # Chiều cao ảnh
        
        # Tính toán chiều rộng dựa trên số lượng avatar thực tế (tối đa 10)
        num_players = min(len(avatars_bytes), 10)
        if num_players == 0: return None
        
        total_width = slot_width * num_players 
        
        # Tạo nền đen
        base_img = Image.new('RGB', (total_width, height), color=(0, 0, 0))
        draw = ImageDraw.Draw(base_img)
        
        for i, avatar_data in enumerate(avatars_bytes):
            if i >= 10: break 
            
            if avatar_data:
                try:
                    # Load Avatar
                    p_img = Image.open(io.BytesIO(avatar_data)).convert("RGBA")
                    p_img = p_img.resize((height, height)) # Resize vuông
                    
                    # Cắt lấy phần giữa (Center Crop)
                    center_x = p_img.width // 2
                    left = center_x - (slot_width // 2)
                    right = center_x + (slot_width // 2)
                    
                    strip = p_img.crop((left, 0, right, height))
                    
                    # Dán vào vị trí tương ứng
                    x_offset = i * slot_width
                    base_img.paste(strip, (x_offset, 0))
                    
                    # Vẽ thanh kẽ điện ngăn cách
                    if i < num_players - 1:
                        line_x = x_offset + slot_width
                        draw.line([(line_x, 0), (line_x, height)], fill="#00FFFF", width=5)
                        
                except Exception as e:
                    print(f"Error processing avatar {i}: {e}")

        # Xuất ảnh ra bytes
        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            return image_binary.read()
    except Exception as e:
        print(f"Generate Top10 Banner Error: {e}")
        return None

class TopPlayer(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # Kết nối DB
        self.cluster = motor.motor_asyncio.AsyncIOMotorClient(MONGO_URI)
        self.db = self.cluster["DiscordBotDB"]
        self.top_col = self.db["topplayers"]
        self.config_col = self.db["config"] # Collection lưu quyền hạn
        
    async def get_top_list(self):
        doc = await self.top_col.find_one({"_id": "vn_ranking"})
        if not doc:
            await self.top_col.insert_one({"_id": "vn_ranking", "players": []})
            return []
        return doc.get("players", [])

    async def save_top_list(self, players):
        await self.top_col.update_one(
            {"_id": "vn_ranking"},
            {"$set": {"players": players}},
            upsert=True
        )

    # --- HÀM KIỂM TRA QUYỀN HẠN ---
    async def check_permissions(self, interaction: discord.Interaction) -> bool:
        # 1. Luôn cho phép Administrator
        if interaction.user.guild_permissions.administrator:
            return True
            
        # 2. Lấy danh sách manager từ DB
        config = await self.config_col.find_one({"_id": "top_player_config"})
        if not config:
            return False
            
        manager_roles = config.get("manager_roles", [])
        manager_users = config.get("manager_users", [])
        
        # 3. Kiểm tra User ID
        if interaction.user.id in manager_users:
            return True
            
        # 4. Kiểm tra Role ID
        user_role_ids = [role.id for role in interaction.user.roles]
        for role_id in manager_roles:
            if role_id in user_role_ids:
                return True
                
        return False

    # --- HÀM HỖ TRỢ LẤY URL ẢNH ROBLOX ---
    async def get_roblox_avatar_url(self, roblox_id):
        async with aiohttp.ClientSession() as session:
            try:
                url = f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={roblox_id}&size=420x420&format=Png&isCircular=false"
                async with session.get(url) as resp:
                    data = await resp.json()
                    if data.get('data') and data['data'][0].get('imageUrl'):
                        return data['data'][0]['imageUrl']
            except:
                return None
        return None

    # --- HÀM HỖ TRỢ LẤY BYTES ẢNH ROBLOX (CHO BANNER) ---
    async def fetch_avatar_bytes(self, session, roblox_id):
        if not roblox_id: return None
        try:
            url = f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={roblox_id}&size=420x420&format=Png&isCircular=false"
            async with session.get(url) as resp:
                data = await resp.json()
                if data.get('data') and data['data'][0].get('imageUrl'):
                    img_url = data['data'][0]['imageUrl']
                    async with session.get(img_url) as img_resp:
                        if img_resp.status == 200:
                            return await img_resp.read()
        except:
            return None
        return None

    # --- COMMAND: QUẢN LÝ QUYỀN HẠN ---
    @app_commands.command(name="top_add_manager", description="Thêm Role/User quản lý Top Player")
    @app_commands.describe(role="Chọn Role (Optional)", user="Chọn User (Optional)")
    async def top_add_manager(self, interaction: discord.Interaction, role: discord.Role = None, user: discord.Member = None):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Chỉ Administrator mới được dùng lệnh này.", ephemeral=True)
            
        if not role and not user:
            return await interaction.response.send_message("❌ Vui lòng chọn Role hoặc User để thêm.", ephemeral=True)

        config = await self.config_col.find_one({"_id": "top_player_config"})
        if not config:
            config = {"_id": "top_player_config", "manager_roles": [], "manager_users": []}

        msg = ""
        if role:
            if role.id not in config["manager_roles"]:
                config["manager_roles"].append(role.id)
                msg += f"✅ Đã thêm Role {role.mention} làm quản lý.\n"
            else:
                msg += f"ℹ️ Role {role.mention} đã là quản lý.\n"
        
        if user:
            if user.id not in config["manager_users"]:
                config["manager_users"].append(user.id)
                msg += f"✅ Đã thêm User {user.mention} làm quản lý.\n"
            else:
                msg += f"ℹ️ User {user.mention} đã là quản lý.\n"

        await self.config_col.update_one(
            {"_id": "top_player_config"},
            {"$set": {"manager_roles": config["manager_roles"], "manager_users": config["manager_users"]}},
            upsert=True
        )
        await interaction.response.send_message(msg)

    @app_commands.command(name="top_remove_manager", description="Xóa Role/User quản lý Top Player")
    @app_commands.describe(role="Chọn Role (Optional)", user="Chọn User (Optional)")
    async def top_remove_manager(self, interaction: discord.Interaction, role: discord.Role = None, user: discord.Member = None):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ Chỉ Administrator mới được dùng lệnh này.", ephemeral=True)

        if not role and not user:
            return await interaction.response.send_message("❌ Vui lòng chọn Role hoặc User để xóa.", ephemeral=True)

        config = await self.config_col.find_one({"_id": "top_player_config"})
        if not config:
            return await interaction.response.send_message("ℹ️ Chưa có cấu hình quản lý nào.", ephemeral=True)

        msg = ""
        if role:
            if role.id in config.get("manager_roles", []):
                config["manager_roles"].remove(role.id)
                msg += f"🗑️ Đã xóa quyền của Role {role.mention}.\n"
            else:
                msg += f"ℹ️ Role {role.mention} không phải là quản lý.\n"
        
        if user:
            if user.id in config.get("manager_users", []):
                config["manager_users"].remove(user.id)
                msg += f"🗑️ Đã xóa quyền của User {user.mention}.\n"
            else:
                msg += f"ℹ️ User {user.mention} không phải là quản lý.\n"

        await self.config_col.update_one(
            {"_id": "top_player_config"},
            {"$set": {"manager_roles": config["manager_roles"], "manager_users": config["manager_users"]}},
            upsert=True
        )
        await interaction.response.send_message(msg)

    @app_commands.command(name="top_list_managers", description="Xem danh sách quản lý Top Player")
    async def top_list_managers(self, interaction: discord.Interaction):
        # Ai cũng có thể xem list manager
        config = await self.config_col.find_one({"_id": "top_player_config"})
        if not config:
            return await interaction.response.send_message("ℹ️ Chưa có cấu hình quản lý nào.", ephemeral=True)
            
        roles_mentions = [f"<@&{rid}>" for rid in config.get("manager_roles", [])]
        users_mentions = [f"<@{uid}>" for uid in config.get("manager_users", [])]
        
        embed = discord.Embed(title="🛡️ Top Player Managers", color=0x3498db)
        embed.add_field(name="Roles", value="\n".join(roles_mentions) if roles_mentions else "None", inline=False)
        embed.add_field(name="Users", value="\n".join(users_mentions) if users_mentions else "None", inline=False)
        
        await interaction.response.send_message(embed=embed)


    # --- COMMAND: XEM BẢNG XẾP HẠNG ---
    @app_commands.command(name="topplayer", description="Xem bảng xếp hạng TOP FAS RANKING")
    async def topplayer(self, interaction: discord.Interaction):
        await interaction.response.defer()
        
        players = await self.get_top_list()
        embeds_to_send = []
        files_to_send = []

        # --- TẠO ẢNH TOP 10 BANNER ---
        banner_task = None
        if players:
            top10_players = players[:10]
            async def prepare_banner():
                async with aiohttp.ClientSession() as session:
                    tasks = []
                    for p in top10_players:
                        rid = p.get('roblox_id')
                        tasks.append(self.fetch_avatar_bytes(session, rid))
                    avatars_bytes = await asyncio.gather(*tasks)
                return await self.bot.loop.run_in_executor(None, generate_top10_banner, avatars_bytes)
            banner_task = asyncio.create_task(prepare_banner())

        # --- 1. GỬI HEADER TRƯỚC ---
        embed_header = discord.Embed(
            # Sử dụng cú pháp Markdown '# ' để làm tiêu đề lớn hơn trong description
            description="# TOP PLAYERS RANKING\n> <:globe:1462695169647448065>  The Most Strongest Viet Players <:globe:1462695169647448065> \n> The One Going Beyond Prodigy - <a:bluepresent:1462695627191484553>",
            color=0x000000
        )
        embed_header.set_image(url=BANNER_IMG_URL)
        embeds_to_send.append(embed_header)

        if not players:
            embeds_to_send.append(discord.Embed(description="⚠️ Bảng xếp hạng hiện đang trống.", color=0x000000))
        else:
            # --- 2. TẠO EMBED CHO TỪNG NGƯỜI (TOP 1 -> TOP 20) ---
            # Giới hạn 20 người để tránh quá tải tin nhắn
            display_players = players[:20]
            
            # Hàm lấy avatar song song
            async def prepare_player_embed(i, p):
                rank_pos = i + 1
                user_id = p['user_id']
                custom_name = p.get('custom_name', p.get('name'))
                roblox_name = p.get('roblox_name', 'Unknown')
                roblox_id = p.get('roblox_id')
                game_rank = p.get('game_rank', 'Unknown')
                country = p.get('country', '🇻🇳')
                region = p.get('region', 'Southern')

                profile_link = None
                avatar_url = None
                if roblox_id:
                    profile_link = f"https://www.roblox.com/users/{roblox_id}/profile"
                    avatar_url = await self.get_roblox_avatar_url(roblox_id)

                # Tạo Embed riêng cho người này
                embed = discord.Embed(
                    # Cũng sử dụng Markdown '# ' để tiêu đề lớn hơn nếu Discord hỗ trợ (thường title đã lớn rồi)
                    title=f"{rank_pos} - {custom_name}",
                    url=profile_link, 
                    description=(
                        f"**`|  ⋆⋅@{roblox_name}⋅⋆ |`**\n"
                        f"≪≪ | ・Information・ | ≫≫\n"
                        f"<:whitearrow:1462687290487738428> Country : {country}\n"
                        f"<:whitearrow:1462687290487738428> Mention: <@{user_id}>\n"
                        f"<:whitearrow:1462687290487738428> Region: {region}\n"
                        f"<:whitearrow:1462687290487738428> Rank: {game_rank}"
                    ),
                    color=0x000000
                )
                if avatar_url:
                    embed.set_thumbnail(url=avatar_url)
                embed.set_image(url=LINE_IMG_URL)
                return embed

            # Chạy task tạo embed
            embed_tasks = [prepare_player_embed(i, p) for i, p in enumerate(display_players)]
            player_embeds_results = await asyncio.gather(*embed_tasks)
            embeds_to_send.extend(player_embeds_results)

        # --- GỬI TIN NHẮN (CHIA BATCH 10 EMBED) ---
        for i, embed in enumerate(embeds_to_send):
            if i == 0:
                await interaction.followup.send(embed=embed)
            else:
                await interaction.channel.send(embed=embed)

        # --- 4. GỬI ẢNH BANNER CUỐI CÙNG ---
        if banner_task:
            banner_data = await banner_task
            if banner_data:
                banner_file = discord.File(io.BytesIO(banner_data), filename="top10_banner.png")
                await interaction.channel.send(file=banner_file)

    # --- CÁC LỆNH QUẢN LÝ ---
    @app_commands.command(name="topplayeradded", description="Thêm người chơi vào bảng xếp hạng")
    @app_commands.describe(
        user="Người chơi", 
        rank="Vị trí Top", 
        custom_name="Tên hiển thị (VD: MAXIMUM)",
        roblox_name="Tên Roblox (VD: maxxxxkh)",
        roblox_id="ID Roblox (Số ID của profile)",
        game_rank="Rank sức mạnh (VD: 1 Low Strong)", 
        country="Quốc kỳ/Quốc gia (VD: 🇻🇳)", 
        region="Khu vực (VD: Southern)"
    )
    async def topplayeradded(self, interaction: discord.Interaction, user: discord.Member, rank: int, custom_name: str, roblox_name: str, roblox_id: str, game_rank: str, country: str = "🇻🇳", region: str = "Southern"):
        if not await self.check_permissions(interaction):
            return await interaction.response.send_message("❌ Bạn không có quyền sử dụng lệnh này.", ephemeral=True)

        if rank < 1:
            return await interaction.response.send_message("❌ Rank phải từ 1 trở lên.", ephemeral=True)

        players = await self.get_top_list()
        
        new_player = {
            "user_id": user.id,
            "name": user.display_name,
            "custom_name": custom_name,
            "roblox_name": roblox_name,
            "roblox_id": roblox_id,
            "game_rank": game_rank,
            "country": country,
            "region": region
        }

        insert_index = rank - 1
        if insert_index > len(players):
            insert_index = len(players) 
            
        players.insert(insert_index, new_player)
        
        await self.save_top_list(players)
        await interaction.response.send_message(f"✅ Đã thêm **{custom_name}** vào **TOP {insert_index + 1}**.")

    @app_commands.command(name="topplayeredit", description="Chỉnh sửa thông tin người chơi trong bảng xếp hạng")
    @app_commands.describe(
        rank="Vị trí Top muốn sửa",
        user="Người chơi mới (Optional)", 
        custom_name="Tên hiển thị mới (Optional)",
        roblox_name="Tên Roblox mới (Optional)",
        roblox_id="ID Roblox mới (Optional)",
        game_rank="Rank sức mạnh mới (Optional)", 
        country="Quốc kỳ/Quốc gia mới (Optional)", 
        region="Khu vực mới (Optional)"
    )
    async def topplayeredit(self, interaction: discord.Interaction, rank: int, user: discord.Member = None, custom_name: str = None, roblox_name: str = None, roblox_id: str = None, game_rank: str = None, country: str = None, region: str = None):
        if not await self.check_permissions(interaction):
            return await interaction.response.send_message("❌ Bạn không có quyền sử dụng lệnh này.", ephemeral=True)

        players = await self.get_top_list()
        target_index = rank - 1
        if target_index < 0 or target_index >= len(players):
            return await interaction.response.send_message(f"❌ Không tìm thấy người chơi ở Top {rank}.", ephemeral=True)

        current_player = players[target_index]

        if user:
            current_player['user_id'] = user.id
            current_player['name'] = user.display_name
        if custom_name: current_player['custom_name'] = custom_name
        if roblox_name: current_player['roblox_name'] = roblox_name
        if roblox_id: current_player['roblox_id'] = roblox_id
        if game_rank: current_player['game_rank'] = game_rank
        if country: current_player['country'] = country
        if region: current_player['region'] = region

        players[target_index] = current_player
        await self.save_top_list(players)
        
        updated_name = current_player.get('custom_name', current_player.get('name'))
        await interaction.response.send_message(f"✅ Đã cập nhật thông tin cho **Top {rank}** ({updated_name}).")

    @app_commands.command(name="topplayerremove", description="Xóa người chơi tại vị trí cụ thể")
    @app_commands.describe(rank="Vị trí muốn xóa (VD: 1 là xóa Top 1)")
    async def topplayerremove(self, interaction: discord.Interaction, rank: int):
        if not await self.check_permissions(interaction):
            return await interaction.response.send_message("❌ Bạn không có quyền sử dụng lệnh này.", ephemeral=True)

        players = await self.get_top_list()
        target_index = rank - 1
        if target_index < 0 or target_index >= len(players):
            return await interaction.response.send_message(f"❌ Không tìm thấy người chơi ở Top {rank}.", ephemeral=True)

        removed_player = players.pop(target_index)
        await self.save_top_list(players)
        
        name_removed = removed_player.get('custom_name', removed_player['name'])
        await interaction.response.send_message(f"🗑️ Đã xóa **{name_removed}** khỏi Top {rank}.")

    @app_commands.command(name="topplayerswap", description="Hoán đổi vị trí hai người chơi")
    @app_commands.describe(rank1="Vị trí người thứ nhất", rank2="Vị trí người thứ hai")
    async def topplayerswap(self, interaction: discord.Interaction, rank1: int, rank2: int):
        if not await self.check_permissions(interaction):
            return await interaction.response.send_message("❌ Bạn không có quyền sử dụng lệnh này.", ephemeral=True)

        players = await self.get_top_list()
        idx1 = rank1 - 1
        idx2 = rank2 - 1
        
        if idx1 < 0 or idx1 >= len(players) or idx2 < 0 or idx2 >= len(players):
            return await interaction.response.send_message("❌ Vị trí nhập không hợp lệ.", ephemeral=True)

        players[idx1], players[idx2] = players[idx2], players[idx1]
        
        await self.save_top_list(players)
        await interaction.response.send_message(f"🔄 Đã hoán đổi vị trí **Top {rank1}** và **Top {rank2}**.")

    @app_commands.command(name="topplayersync", description="Tải lại dữ liệu (Refresh)")
    async def topplayersync(self, interaction: discord.Interaction):
        if not await self.check_permissions(interaction):
            return await interaction.response.send_message("❌ Bạn không có quyền sử dụng lệnh này.", ephemeral=True)
            
        players = await self.get_top_list()
        await interaction.response.send_message(f"✅ Đã đồng bộ dữ liệu. Hiện có {len(players)} người trong bảng xếp hạng.")

async def setup(bot):
    await bot.add_cog(TopPlayer(bot))