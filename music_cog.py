import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp
import asyncio
import os
import random

class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # Cấu trúc data: {guild_id: [{'url': '...', 'title': '...', 'user': 'user_name'}]}
        self.queues = {} 
        self.voice_clients = {} 
        self.loop_modes = {} # {guild_id: 'off' | 'song' | 'queue'}
        self.now_playing = {} # {guild_id: current_song_info_dict}
        
        # --- TỰ ĐỘNG TÌM FFMPEG ---
        if os.path.exists("ffmpeg.exe"):
            self.ffmpeg_path = "./ffmpeg.exe"
            print("✅ Found local ffmpeg.exe")
        else:
            self.ffmpeg_path = "ffmpeg" 

        # CẤU HÌNH YOUTUBE DL
        self.yt_dlp_options = {
            'format': 'bestaudio/best',
            'outtmpl': '%(extractor)s-%(id)s-%(title)s.%(ext)s',
            'restrictfilenames': True,
            'noplaylist': True,
            'nocheckcertificate': True,
            'ignoreerrors': False,
            'logtostderr': False,
            'quiet': True,
            'no_warnings': True,
            'default_search': 'auto',
            'source_address': '0.0.0.0',
            'extract_flat': True, 
            'http_headers': {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                'Accept-Language': 'en-us,en;q=0.5',
                'Sec-Fetch-Mode': 'navigate',
            }
        }
        
        self.ffmpeg_options = {
            'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
            'options': '-vn'
        }
        self.ytdl = yt_dlp.YoutubeDL(self.yt_dlp_options)

    # --- HÀM HỖ TRỢ PHÁT NHẠC (CORE) ---
    def play_next(self, interaction):
        guild_id = interaction.guild_id
        
        # Kiểm tra loop mode
        mode = self.loop_modes.get(guild_id, "off")
        current_song = self.now_playing.get(guild_id)

        if mode == "song" and current_song:
            # Nếu loop 1 bài -> Chèn lại bài vừa hát vào đầu hàng đợi
            if guild_id not in self.queues: self.queues[guild_id] = []
            self.queues[guild_id].insert(0, current_song)
        elif mode == "queue" and current_song:
            # Nếu loop queue -> Chèn bài vừa hát xuống cuối hàng đợi
            if guild_id not in self.queues: self.queues[guild_id] = []
            self.queues[guild_id].append(current_song)

        # Kiểm tra hàng đợi
        if guild_id in self.queues and len(self.queues[guild_id]) > 0:
            # Lấy bài tiếp theo
            song_info = self.queues[guild_id].pop(0)
            self.now_playing[guild_id] = song_info
            
            url = song_info['url']
            title = song_info['title']
            voice_client = self.voice_clients[guild_id]
            
            try:
                # Lấy link stream thực tế (Fix 403)
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                
                # Tái tạo object ytdl để lấy link tươi
                stream_opts = self.yt_dlp_options.copy()
                stream_opts['extract_flat'] = False
                with yt_dlp.YoutubeDL(stream_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    real_url = info['url']

                source = discord.FFmpegPCMAudio(real_url, executable=self.ffmpeg_path, **self.ffmpeg_options)
                voice_client.play(source, after=lambda e: self.play_next(interaction))
                
                # Gửi thông báo bài đang hát (Optional - có thể spam kênh chat)
                # asyncio.run_coroutine_threadsafe(interaction.channel.send(f"▶️ Now Playing: **{title}**"), self.bot.loop)
                
            except Exception as e:
                print(f"Error playing next song: {e}")
                self.play_next(interaction) # Thử bài tiếp theo nếu lỗi
        else:
            # Hết nhạc
            self.now_playing[guild_id] = None

    # --- LỆNH PLAY ---
    @app_commands.command(name="play", description="Play music from YouTube")
    @app_commands.describe(query="Link or Song Name")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()
        
        try:
            if not interaction.user.voice:
                return await interaction.followup.send("❌ You must be in a voice channel first!")
            
            channel = interaction.user.voice.channel
            guild_id = interaction.guild_id

            if guild_id not in self.voice_clients or not self.voice_clients[guild_id].is_connected():
                voice_client = await channel.connect()
                self.voice_clients[guild_id] = voice_client
            else:
                voice_client = self.voice_clients[guild_id]
                if voice_client.channel != channel:
                    await voice_client.move_to(channel)

            loop = asyncio.get_event_loop()
            data = await loop.run_in_executor(None, lambda: self.ytdl.extract_info(query, download=False))

            song_info = {}
            if 'entries' in data:
                data = data['entries'][0]
            
            song_info = {
                'url': data['url'], # Link gốc youtube
                'title': data['title'],
                'user': interaction.user.display_name,
                'duration': data.get('duration_string', 'Unknown')
            }

            if guild_id not in self.queues:
                self.queues[guild_id] = []

            if voice_client.is_playing():
                self.queues[guild_id].append(song_info)
                
                # Embed thông báo thêm vào hàng đợi
                embed = discord.Embed(title="✅ Added to Queue", description=f"[{song_info['title']}]({song_info['url']})", color=0x00ff00)
                embed.add_field(name="Position", value=str(len(self.queues[guild_id])), inline=True)
                embed.add_field(name="Requested by", value=song_info['user'], inline=True)
                await interaction.followup.send(embed=embed)
            else:
                # Nếu chưa phát gì -> đẩy vào list ảo rồi gọi play_next để nó tự pop ra và xử lý
                self.queues[guild_id].append(song_info)
                self.play_next(interaction)
                await interaction.followup.send(f"▶️ Starting: **{song_info['title']}**")

        except Exception as e:
            print(f"Play error: {e}")
            if "ffmpeg was not found" in str(e):
                await interaction.followup.send("❌ **Lỗi FFmpeg:** Bot không tìm thấy file `ffmpeg.exe`.")
            else:
                await interaction.followup.send(f"❌ Error: `{e}`")

    # --- LỆNH QUEUE (EMBED) ---
    @app_commands.command(name="queue", description="Show current music queue")
    async def queue(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id not in self.queues or not self.queues[guild_id]:
            return await interaction.response.send_message("ℹ️ Queue is empty.")

        queue_list = self.queues[guild_id]
        current = self.now_playing.get(guild_id)
        
        embed = discord.Embed(title="🎶 Music Queue", color=0x3498db)
        
        # Bài đang phát
        if current:
            embed.add_field(name="▶️ Now Playing", value=f"**{current['title']}** (By {current['user']})", inline=False)

        # Danh sách chờ (Lấy 10 bài đầu)
        desc = ""
        for i, song in enumerate(queue_list[:10]):
            desc += f"`{i+1}.` **{song['title']}** | *Req: {song['user']}*\n"
        
        if len(queue_list) > 10:
            desc += f"\n*...and {len(queue_list) - 10} more songs.*"
            
        embed.description = desc
        
        # Footer hiển thị chế độ Loop
        loop_status = self.loop_modes.get(guild_id, "off").upper()
        embed.set_footer(text=f"Loop Mode: {loop_status} | Total songs: {len(queue_list)}")
        
        await interaction.response.send_message(embed=embed)

    # --- LỆNH REMOVE ---
    @app_commands.command(name="remove", description="Remove a song from queue by number")
    @app_commands.describe(index="The number of the song in queue (1, 2, 3...)")
    async def remove(self, interaction: discord.Interaction, index: int):
        guild_id = interaction.guild_id
        if guild_id not in self.queues or not self.queues[guild_id]:
            return await interaction.response.send_message("❌ Queue is empty.", ephemeral=True)
        
        real_index = index - 1
        if 0 <= real_index < len(self.queues[guild_id]):
            removed_song = self.queues[guild_id].pop(real_index)
            await interaction.response.send_message(f"🗑️ Removed: **{removed_song['title']}**")
        else:
            await interaction.response.send_message("❌ Invalid number.", ephemeral=True)

    # --- LỆNH LOOP ---
    @app_commands.command(name="loop", description="Set loop mode")
    @app_commands.choices(mode=[
        app_commands.Choice(name="Off", value="off"),
        app_commands.Choice(name="Current Song", value="song"),
        app_commands.Choice(name="All Queue", value="queue")
    ])
    async def loop(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        guild_id = interaction.guild_id
        self.loop_modes[guild_id] = mode.value
        await interaction.response.send_message(f"🔁 Loop mode set to: **{mode.name}**")

    # --- LỆNH SHUFFLE ---
    @app_commands.command(name="shuffle", description="Shuffle the queue")
    async def shuffle(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id in self.queues and len(self.queues[guild_id]) > 0:
            random.shuffle(self.queues[guild_id])
            await interaction.response.send_message("🔀 Queue shuffled!")
        else:
            await interaction.response.send_message("ℹ️ Not enough songs to shuffle.", ephemeral=True)

    # --- LỆNH NOW PLAYING ---
    @app_commands.command(name="nowplaying", description="Show current song")
    async def nowplaying(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        current = self.now_playing.get(guild_id)
        if current:
            embed = discord.Embed(title="▶️ Now Playing", description=f"[{current['title']}]({current['url']})", color=0xff0000)
            embed.add_field(name="Requested by", value=current['user'])
            # embed.set_thumbnail(url="link_thumbnail_neu_co") 
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("ℹ️ Nothing is playing.")

    @app_commands.command(name="stop", description="Stop and clear queue")
    async def stop(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id in self.voice_clients:
            try:
                self.queues[guild_id] = [] # Xóa hàng đợi
                self.now_playing[guild_id] = None
                self.voice_clients[guild_id].stop()
                await self.voice_clients[guild_id].disconnect()
                del self.voice_clients[guild_id]
                await interaction.response.send_message("🛑 Stopped and cleared queue.")
            except:
                await interaction.response.send_message("❌ Error disconnecting.")
        else:
            await interaction.response.send_message("ℹ️ Not in voice.")

    @app_commands.command(name="skip", description="Skip current song")
    async def skip(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id in self.voice_clients and self.voice_clients[guild_id].is_playing():
            self.voice_clients[guild_id].stop() 
            await interaction.response.send_message("⏭️ Skipped!")
        else:
            await interaction.response.send_message("ℹ️ Nothing is playing.")

async def setup(bot):
    await bot.add_cog(Music(bot))