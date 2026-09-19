from discord.ext import commands

from music.controller import (
    DEFAULT_LOOP_QUEUE,
    MAX_PLAYLIST_SONGS,
    MusicPlayer,
    extract_song,
    has_human_members,
    is_real_playlist,
    playlist_songs,
    probe,
)
from music.playlists import save_playlist, load_playlist, list_playlists, delete_playlist


class Music(commands.Cog):
    def __init__(self, client):
        self.client = client
        self.players: dict[int, MusicPlayer] = {}

    def get_player(self, guild_id: int) -> MusicPlayer:
        if guild_id not in self.players:
            self.players[guild_id] = MusicPlayer(guild_id)
        return self.players[guild_id]

    @commands.hybrid_command(brief="Joins your voice channel")
    @commands.guild_only()
    async def join(self, ctx):
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            await ctx.send("You need to be in a voice channel first.")
            return

        player = self.get_player(ctx.guild.id)
        channel = ctx.author.voice.channel
        player.last_text_channel = ctx.channel

        if player.is_connected:
            await player.voice_client.move_to(channel)
        else:
            player.voice_client = await channel.connect()

        await ctx.send(f"Joined {channel.mention}")

    @commands.hybrid_command(brief="Leaves the voice channel")
    @commands.guild_only()
    async def leave(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.voice_client is None:
            await ctx.send("I'm not in a voice channel.")
            return

        player._cancel_idle_timer()
        player._cancel_empty_channel_timer()
        vc, player.voice_client = player.voice_client, None
        await vc.disconnect()
        player.queue.clear()
        player.history.clear()
        player.loop_queue = DEFAULT_LOOP_QUEUE
        player.current = None
        await ctx.send("Left the voice channel.")

    @commands.hybrid_command(name='play', aliases=['p'], brief="Plays a song (URL or search)")
    @commands.guild_only()
    async def play(self, ctx, *, query: str):
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            await ctx.send("You need to be in a voice channel first.")
            return

        player = self.get_player(ctx.guild.id)
        channel = ctx.author.voice.channel
        player.last_text_channel = ctx.channel

        if not player.is_connected:
            player.voice_client = await channel.connect()
        elif player.voice_client.channel != channel:
            await player.voice_client.move_to(channel)

        async with ctx.typing():
            try:
                info = await probe(query, self.client.loop)
            except Exception as e:
                await ctx.send(f"Couldn't find or play that: {e}")
                return

            if is_real_playlist(info):
                songs = playlist_songs(info, ctx.author)
                if not songs:
                    await ctx.send("That playlist doesn't have any playable entries.")
                    return
                was_idle = not player.is_playing
                for song in songs:
                    player.add(song)
                title = info.get('title', 'playlist')
                total = len(info.get('entries', []))
                if total > len(songs):
                    await ctx.send(
                        f"Queued {len(songs)} of {total} songs from playlist: **{title}** "
                        f"(capped at {MAX_PLAYLIST_SONGS})"
                    )
                else:
                    await ctx.send(f"Queued {len(songs)} songs from playlist: **{title}**")
                if was_idle:
                    player.play_next(self.client.loop)
                return

            try:
                song = await extract_song(query, ctx.author, self.client.loop)
            except Exception as e:
                await ctx.send(f"Couldn't find or play that: {e}")
                return

        player.add(song)
        if player.is_playing:
            await ctx.send(f"Queued: **{song.title}**")
        else:
            await ctx.send(f"Now playing: **{song.title}**")
            player.play_next(self.client.loop)

    @commands.hybrid_command(brief="Pauses playback")
    @commands.guild_only()
    async def pause(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.voice_client is not None and player.voice_client.is_playing():
            player.voice_client.pause()
            await ctx.send("Paused.")
        else:
            await ctx.send("Nothing is playing.")

    @commands.hybrid_command(brief="Resumes playback")
    @commands.guild_only()
    async def resume(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.voice_client is not None and player.voice_client.is_paused():
            player.voice_client.resume()
            await ctx.send("Resumed.")
        else:
            await ctx.send("Nothing is paused.")

    @commands.hybrid_command(brief="Skips the current song")
    @commands.guild_only()
    async def skip(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.skip(self.client.loop):
            await ctx.send("Skipped.")
        else:
            await ctx.send("Nothing is playing.")

    @commands.hybrid_command(brief="Stops playback, clears the queue, and leaves")
    @commands.guild_only()
    async def stop(self, ctx):
        player = self.get_player(ctx.guild.id)
        player.queue.clear()
        player.history.clear()
        player.loop_current = False
        player.loop_queue = DEFAULT_LOOP_QUEUE
        player._cancel_idle_timer()
        player._cancel_empty_channel_timer()
        vc, player.voice_client = player.voice_client, None
        if vc is not None:
            await vc.disconnect()
        player.current = None
        await ctx.send("Stopped and cleared the queue.")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.bot:
            return

        player = self.players.get(member.guild.id)
        if player is None or not player.is_connected:
            return

        bot_channel = player.voice_client.channel
        if before.channel != bot_channel and after.channel != bot_channel:
            return

        if has_human_members(bot_channel):
            player._cancel_empty_channel_timer()
        else:
            player.start_empty_channel_timer(self.client.loop)

    @commands.hybrid_command(name='queue', aliases=['q'], brief="Shows the current queue")
    @commands.guild_only()
    async def queue_(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.current is None and not player.queue and not player.history:
            await ctx.send("The queue is empty.")
            return

        # Discord caps message content at 2000 chars -- a fixed "show 20"
        # cap per section can still blow past that with long titles (never
        # truncated elsewhere; this broke the command in practice: "In
        # data.content: Must be 2000 or fewer in length."), so stop adding
        # entries once we're near the limit instead of at a fixed count.
        CONTENT_BUDGET = 1800

        def fits(candidate_lines):
            return sum(len(l) + 1 for l in candidate_lines) <= CONTENT_BUDGET

        lines = []
        if player.current is not None:
            lines.append(f"**Now playing:** {player.current.title} (requested by {player.current.requester_name})")

        shown = 0
        for song in player.queue:
            entry = f"{shown + 1}. {song.title} (requested by {song.requester_name})"
            if not fits(lines + [entry]):
                break
            lines.append(entry)
            shown += 1

        remaining = len(player.queue) - shown
        if remaining > 0:
            lines.append(f"...and {remaining} more")

        if player.loop_queue and player.history:
            # Numbered continuing on from the upcoming list above, since
            # that's the same combined index space /remove accepts -- this
            # list isn't play order though, just whatever's queued up to be
            # reshuffled back in.
            header = "🔁 Already played (will reshuffle back in):"
            if fits(lines + [header]):
                lines.append(header)
                shown_history = 0
                for i, song in enumerate(player.history, start=len(player.queue) + 1):
                    entry = f"{i}. {song.title} (requested by {song.requester_name})"
                    if not fits(lines + [entry]):
                        break
                    lines.append(entry)
                    shown_history += 1
                remaining_history = len(player.history) - shown_history
                if remaining_history > 0:
                    lines.append(f"...and {remaining_history} more")
        elif player.loop_queue:
            lines.append("🔁 Queue loop is on -- it'll reshuffle and replay once this runs out.")

        content = "\n".join(lines)
        if len(content) > 2000:
            content = content[:1997] + "..."
        await ctx.send(content)

    @commands.hybrid_command(name='nowplaying', aliases=['np'], brief="Shows the current song")
    @commands.guild_only()
    async def nowplaying(self, ctx):
        player = self.get_player(ctx.guild.id)
        if player.current is None:
            await ctx.send("Nothing is playing.")
            return
        await ctx.send(f"**Now playing:** {player.current.title} (requested by {player.current.requester_name})")

    @commands.hybrid_command(name='clearqueue', brief="Clears the upcoming queue without stopping playback")
    @commands.guild_only()
    async def clearqueue(self, ctx):
        player = self.get_player(ctx.guild.id)
        if not player.queue and not player.history:
            await ctx.send("The queue is already empty.")
            return
        count = len(player.queue)
        player.queue.clear()
        player.history.clear()
        await ctx.send(f"Cleared {count} song(s) from the queue.")

    @commands.hybrid_command(brief="Removes a song from the queue by position, or the current song if no position is given")
    @commands.guild_only()
    async def remove(self, ctx, index: int = None):
        player = self.get_player(ctx.guild.id)
        if index is None:
            song = player.remove_current(self.client.loop)
            if song is None:
                await ctx.send("Nothing is playing.")
            else:
                await ctx.send(f"Removed: **{song.title}**")
            return

        song = player.remove(index - 1)
        if song is None:
            await ctx.send("No song at that position.")
        else:
            await ctx.send(f"Removed: **{song.title}**")

    @commands.hybrid_command(brief="Shuffles the queue")
    @commands.guild_only()
    async def shuffle(self, ctx):
        player = self.get_player(ctx.guild.id)
        if not player.queue:
            await ctx.send("The queue is empty.")
            return
        player.shuffle()
        await ctx.send("Queue shuffled.")

    @commands.hybrid_command(brief="Toggles looping the current song")
    @commands.guild_only()
    async def loop(self, ctx):
        player = self.get_player(ctx.guild.id)
        player.loop_current = not player.loop_current
        await ctx.send(f"Loop {'enabled' if player.loop_current else 'disabled'}.")

    @commands.hybrid_command(brief="Toggles looping the whole queue (reshuffled each time it loops)")
    @commands.guild_only()
    async def loopqueue(self, ctx):
        player = self.get_player(ctx.guild.id)
        player.loop_queue = not player.loop_queue
        if not player.loop_queue:
            player.history.clear()
        await ctx.send(f"Queue loop {'enabled -- it will reshuffle each time it loops' if player.loop_queue else 'disabled'}.")

    @commands.hybrid_group(brief="Save and load music playlists")
    async def playlist(self, ctx):
        pass

    @playlist.command(name='save', brief="Saves the current queue as a playlist")
    @commands.guild_only()
    async def playlist_save(self, ctx, name: str):
        player = self.get_player(ctx.guild.id)
        songs = ([player.current] if player.current is not None else []) + list(player.queue)
        if not songs:
            await ctx.send("Nothing to save -- the queue is empty.")
            return
        save_playlist(ctx.author.id, name, songs)
        await ctx.send(f"Saved **{name}** ({min(len(songs), MAX_PLAYLIST_SONGS)} song(s)).")

    @playlist.command(name='load', brief="Queues up a saved playlist")
    @commands.guild_only()
    async def playlist_load(self, ctx, name: str):
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            await ctx.send("You need to be in a voice channel first.")
            return

        songs = load_playlist(ctx.author.id, name, ctx.author)
        if songs is None:
            await ctx.send(f"No playlist called **{name}** found.")
            return
        if not songs:
            await ctx.send(f"**{name}** is empty.")
            return

        player = self.get_player(ctx.guild.id)
        channel = ctx.author.voice.channel
        player.last_text_channel = ctx.channel

        if not player.is_connected:
            player.voice_client = await channel.connect()
        elif player.voice_client.channel != channel:
            await player.voice_client.move_to(channel)

        was_idle = not player.is_playing
        for song in songs:
            player.add(song)
        await ctx.send(f"Queued {len(songs)} song(s) from playlist: **{name}**")
        if was_idle:
            player.play_next(self.client.loop)

    @playlist.command(name='list', brief="Lists your saved playlists")
    async def playlist_list(self, ctx):
        playlists = list_playlists(ctx.author.id)
        if not playlists:
            await ctx.send("You don't have any saved playlists.")
            return
        lines = [f"**{name}** — {count} song(s)" for name, count in playlists]
        await ctx.send("\n".join(lines))

    @playlist.command(name='delete', brief="Deletes a saved playlist")
    async def playlist_delete(self, ctx, name: str):
        removed = delete_playlist(ctx.author.id, name)
        if removed:
            await ctx.send(f"Deleted playlist **{name}**.")
        else:
            await ctx.send(f"No playlist called **{name}** found.")


async def setup(client):
    await client.add_cog(Music(client))
