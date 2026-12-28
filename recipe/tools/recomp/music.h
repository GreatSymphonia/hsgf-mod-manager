// Music from other Hot Shots Golf games, chosen in the Options menu.
//
// music_files.py puts Hot Shots Golf 3's songs into archives with the names of Hot
// Shots Golf Fore!'s, in HSGF_FILES/MUSIC/HSG3. The game plays them itself; this file
// only points its file table at them shortly before a song is loaded. The CD player in
// the Options menu (HSG CD/Music) names Fore!'s songs, so it keeps them.
//
// See docs/analysis/assets/hsg3-music.md.
#pragma once

extern int musicChoice; // 0: this game's, 1: Hot Shots Golf 3's; kept in video.txt

namespace music
{
    using golfer_page::bytes;
    using golfer_page::word;

    // MENU.BIN's object for menu songs: the one playing and the one wanted, -1 for none
    constexpr uint32_t kSong = 0x50u, kNext = 0x54u;
    constexpr uint32_t kAskSong = 0x548E90u, kAskSongNow = 0x548ED0u, kCdPlayer = 0x592730u; // where it returns to
    constexpr uint32_t kLoadSequence = 0x568B90u;           // GAME.BIN
    constexpr uint32_t kPlayer = 0x513D10u, kLoaded = 0x20Cu; // the player object's name of the loaded song
    constexpr uint32_t kSeason = 0x6CD7B8u;                 // spring, summer, fall, winter; while GAME.BIN is there

    struct Place { uint32_t sectors[3] = {}; }; // first, last, count
    struct Song
    {
        Place disc;
        std::map<int, Place> other; // by season, or -1 for any
    };
    std::map<uint32_t, Song> songs; // by address in the file table

    PS2Runtime::RecompiledFunction askSong, askSongNow, loadSequence;
    uint32_t menuSongs = 0u; // the object
    bool cdPlayer = false;

    bool available() { return !songs.empty(); }

    // `name`: MUSIC\HSG3\ANY\SND\BGM\S_04.XB. Gives the season and the name on the disc.
    bool parseName(const std::string &name, int &season, std::string &onDisc)
    {
        constexpr std::string_view kHome = "MUSIC\\HSG3\\";
        const size_t end = name.find('\\', kHome.size());
        if (!name.starts_with(kHome) || end == std::string::npos)
            return false;
        const std::string folder = name.substr(kHome.size(), end - kHome.size());
        season = folder.starts_with("SEASON") && folder.size() == 7u ? folder[6] - '0' : -1;
        onDisc = name.substr(end + 1u);
        return folder == "ANY" || (season >= 0 && season < 4);
    }

    void use(uint8_t *rdram, int season)
    {
        bool changed = false;
        for (const auto &[entry, song] : songs)
        {
            const Place *place = &song.disc;
            if (musicChoice == 1 && !cdPlayer)
                for (int which : {-1, season})
                    if (const auto found = song.other.find(which); found != song.other.end())
                        place = &found->second;
            for (uint32_t i = 0u; i < 3u; ++i)
            {
                auto &sector = word(rdram, entry + 8u + 8u * i);
                if (sector != place->sectors[i])
                {
                    sector = place->sectors[i];
                    changed = true;
                }
            }
        }
        // Preserve the game's same-song cache across holes unless the
        // archive behind a song name actually changed.
        if (const uint32_t player = word(rdram, kPlayer); changed && player)
            *bytes(rdram, player + kLoaded) = 0u;
    }

    // Some screens have their song in their own archive and ask for it "now", while that is
    // open. Another game's song is in a file of its own: only note it, for the next frame.
    template <PS2Runtime::RecompiledFunction &ask>
    void onAskSong(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (available())
        {
            menuSongs = GPR_U32(ctx, 4);
            const bool was = cdPlayer;
            cdPlayer = GPR_U32(ctx, 31) == kCdPlayer;
            const bool waiting = static_cast<int32_t>(word(rdram, menuSongs + kNext)) >= 0;
            if (cdPlayer != was && musicChoice != 0 && !waiting)
                word(rdram, menuSongs + kSong) = ~0u; // the same number is now another song
            if (GPR_U32(ctx, 5) != word(rdram, menuSongs + (waiting ? kNext : kSong)))
                use(rdram, -1);
        }
        if (&ask == &askSongNow && available() && musicChoice != 0)
        {
            if (GPR_U32(ctx, 5) != word(rdram, menuSongs + kSong))
                word(rdram, menuSongs + kNext) = GPR_U32(ctx, 5);
            ctx->pc = GPR_U32(ctx, 31);
            return;
        }
        ask(rdram, ctx, runtime);
    }

    // After the choice changed: ask for the present song again. Hands over to the game's
    // function, which returns to where the caller would have.
    void restart(uint8_t *rdram, R5900Context *ctx)
    {
        const uint32_t song = menuSongs ? word(rdram, menuSongs + kSong) : ~0u;
        if (cdPlayer || static_cast<int32_t>(song) < 0)
            return;
        word(rdram, menuSongs + kSong) = ~0u;
        SET_GPR_U32(ctx, 4, menuSongs);
        SET_GPR_U32(ctx, 5, song);
        ctx->pc = kAskSong;
    }

    void onLoadSequence(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (available())
        {
            cdPlayer = false;
            const int season = static_cast<int>(word(rdram, kSeason) & 3u);
            use(rdram, season);
            std::cerr << "\n[HSGF] song " << reinterpret_cast<const char *>(bytes(rdram, GPR_U32(ctx, 5))) << ", season " << season
                      << (musicChoice == 1 ? ", Hot Shots Golf 3 where there is one" : "") << std::endl;
        }
        loadSequence(rdram, ctx, runtime);
    }

    void install(PS2Runtime &runtime)
    {
        askSong = runtime.lookupFunction(kAskSong);
        runtime.replaceFunction(kAskSong, onAskSong<askSong>);
        askSongNow = runtime.lookupFunction(kAskSongNow);
        runtime.replaceFunction(kAskSongNow, onAskSong<askSongNow>);
    }

    template <typename Slots>
    void installInGame(Slots slotOf)
    {
        loadSequence = slotOf(kLoadSequence);
        slotOf(kLoadSequence) = onLoadSequence;
    }
}
