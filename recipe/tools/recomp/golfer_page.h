// A third Character Select page: 12 more golfers, 36 in all.
//
// The game's golfer number can not go past 23: the golfer records are followed
// by other data, and saves, voices and computer opponents are sized for 24. So
// each golfer on the third page borrows the number of the golfer in the same
// place on page two (12 to 23), its "host", and this file swaps in what is
// different while the third-page golfer is picked: disc files, the stats record
// and the name. The host is itself again as soon as it is picked instead.
//
// A golfer is the folder HSGF_FILES/PAGE3/<host number>, laid out like the disc,
// with an optional golfer.bin (stats record, 32 bytes), name.txt and about.txt
// (two lines for the bottom of the screen). Portraits and name pictures are in spare corners of MENU06.XB; tools/recomp/third_page.py
// makes both the folder and that file.
//
// Addresses are OFFMN.BIN's Character Select screen; see
// docs/analysis/functions/character-select.md.
#pragma once

namespace golfer_page
{
    constexpr uint32_t kFirstHost = 12u, kCells = 12u;
    constexpr uint32_t kRecords = 0x363110u, kRecordSize = 32u;
    constexpr uint32_t kNames = 0x365458u, kNameSize = 8u; // "Mel" to "Jak", 7 letters at most
    constexpr uint32_t kUnlocked = 0x51BF70u;               // in the save data, one byte per golfer

    // MENU.BIN's list of texts; each golfer has two lines. Ours go to free memory
    // below the program, past the start-up arguments at 0xFF000.
    constexpr uint32_t kTexts = 0x554E20u, kFirstText = 0x16Au, kAbout = 0xFF100u, kLineSize = 80u;

    struct FileSwap { uint32_t entry, mine[3], disc[3]; }; // table address; first, last, count
    struct Golfer
    {
        bool present = false, active = false;
        std::vector<FileSwap> files;
        std::string record, name, about[2], hostRecord, hostName;
    };
    Golfer golfers[kCells];

    PS2Runtime::RecompiledFunction initScreen, updateScreen, setState, selectionChanged, drawScreen, drawGrid,
        drawSprite, loadPicks, storePicks;

    // The screen object
    constexpr uint32_t kState = 0x40u, kSprites = 0x5Cu, kPlayers = 0x104u, kPlayer = 0x108u, kPage = 0x10Cu,
                       kSlide = 0x114u, kArrows = 0x11Cu, kGolfer = 0x126u, kPlayerSize = 0x12u,
                       kAvailable = 0x178u, kOutfits = 0x184u + 8u * kFirstHost;
    constexpr int kOffScreen = 0x160, kSlideStep = 0x20;

    bool third[4] = {};         // this player's golfer is on the third page
    bool stored[2][4] = {};     // the same for the picks the game remembers: one player, several
    bool costumes = false, guards = false;
    bool shown = false;         // the object's lists hold the third page's golfers
    uint8_t available[kCells], outfits[8u * kCells]; // page two's, while `shown`
    int slide = kOffScreen;     // third page, distance from its place
    int before = -1;            // golfer before this frame's buttons
    uint32_t lists[4] = {};     // sprite lists, one per picture sheet
    enum class Draw { none, screen, firstPages, thirdPage } drawing = Draw::none;

    uint32_t &word(uint8_t *rdram, uint32_t a) { return *reinterpret_cast<uint32_t *>(rdram + (a & 0x1FFFFFCu)); }
    float &real(uint8_t *rdram, uint32_t a) { return *reinterpret_cast<float *>(rdram + (a & 0x1FFFFFCu)); }
    uint8_t *bytes(uint8_t *rdram, uint32_t a) { return rdram + (a & 0x1FFFFFFu); }
    int16_t &golferOf(uint8_t *rdram, uint32_t screen, uint32_t player)
    {
        return *reinterpret_cast<int16_t *>(rdram + ((screen + kGolfer + kPlayerSize * player) & 0x1FFFFFEu));
    }
    uint32_t playerOf(uint8_t *rdram, uint32_t screen) { return std::min(word(rdram, screen + kPlayer), 3u); }

    // Files, stats and name of the golfer on the third page, or its host's.
    void applyFiles(uint8_t *rdram, const Golfer &golfer)
    {
        for (const FileSwap &file : golfer.files)
        {
            const uint32_t *use = golfer.active ? file.mine : file.disc;
            word(rdram, file.entry + 8u) = use[0];
            word(rdram, file.entry + 16u) = use[1];
            word(rdram, file.entry + 24u) = use[2];
        }
    }

    void setActive(uint8_t *rdram, uint32_t cell, bool active)
    {
        Golfer &golfer = golfers[cell];
        if (golfer.active == active)
            return;
        golfer.active = active;
        applyFiles(rdram, golfer);
        const auto swap = [&](uint32_t address, const std::string &mine, std::string &host, size_t size) {
            if (mine.empty())
                return;
            char *at = reinterpret_cast<char *>(bytes(rdram, address));
            if (active)
                host.assign(at, size);
            std::memcpy(at, (active ? mine : host).data(), size);
        };
        swap(kRecords + kRecordSize * (kFirstHost + cell), golfer.record, golfer.hostRecord, kRecordSize);
        swap(kNames + kNameSize * cell, golfer.name, golfer.hostName, kNameSize);
        std::cerr << "\n[HSGF] golfer " << kFirstHost + cell << ": " << (active ? "third page" : "original") << std::endl;
    }

    // Did an earlier player pick the other golfer with this number?
    // The two share files and stats, so they can not play the same round.
    bool taken(uint8_t *rdram, uint32_t screen, uint32_t cell, bool onThird)
    {
        for (uint32_t p = 0u; p < playerOf(rdram, screen); ++p)
            if (golferOf(rdram, screen, p) == static_cast<int>(kFirstHost + cell) && third[p] != onThird)
                return true;
        return false;
    }

    // Put page two's or page three's golfers in the object's lists.
    void show(uint8_t *rdram, uint32_t screen, bool onThird)
    {
        uint8_t *list = bytes(rdram, screen + kAvailable), *dress = bytes(rdram, screen + kOutfits);
        // Some contests allow only certain golfers; the host's rule then counts.
        const bool limited = std::memcmp(available, bytes(rdram, kUnlocked + kFirstHost), kCells) != 0;
        shown = onThird;
        std::memcpy(dress, outfits, sizeof(outfits));
        for (uint32_t cell = 0u; cell < kCells; ++cell)
        {
            const bool there = onThird ? golfers[cell].present && (!limited || available[cell]) : available[cell];
            list[cell] = there && !taken(rdram, screen, cell, onThird);
            if (onThird)
            {
                std::fill_n(dress + 8u * cell, 8, 0u);
                dress[8u * cell] = 1u;
                if (guards && cell == 11)
                    dress[8u * cell + 1] = dress[8u * cell + 2] = 1u;
            }
        }
    }

    // Lists, files, stats and names for the players' present choices.
    void sync(uint8_t *rdram, uint32_t screen)
    {
        const uint32_t player = playerOf(rdram, screen);
        show(rdram, screen, third[player]);
        bool wanted[kCells] = {};
        bool restored = false;
        for (uint32_t cell = 0u; cell < kCells; ++cell)
        {
            bool active = false, fixed = false;
            for (uint32_t p = 0u; p <= player; ++p)
                if (!fixed && golferOf(rdram, screen, p) == static_cast<int>(kFirstHost + cell))
                {
                    active = third[p] && golfers[cell].present;
                    fixed = p < player; // an earlier player's pick stays
                }
            wanted[cell] = active;
            if (!active && golfers[cell].active)
            {
                setActive(rdram, cell, false);
                restored = true;
            }
        }
        // Restore shared entries (especially MENU0C.XB) before installing
        // the next pick, even when moving toward a lower host number.
        for (uint32_t cell = 0u; cell < kCells; ++cell)
            if (wanted[cell])
            {
                if (restored && golfers[cell].active)
                    applyFiles(rdram, golfers[cell]);
                setActive(rdram, cell, true);
            }
    }

    void onInit(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        shown = false;
        slide = kOffScreen;
        before = -1;
        initScreen(rdram, ctx, runtime);
    }

    void onUpdate(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4);
        before = word(rdram, screen + kState) == 1u ? golferOf(rdram, screen, playerOf(rdram, screen)) : -1;
        updateScreen(rdram, ctx, runtime);
    }

    // Runs right after the buttons changed the golfer. The game steps between
    // two pages; make it three.
    void onSelectionChanged(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4), player = playerOf(rdram, screen);
        int16_t &golfer = golferOf(rdram, screen, player);
        if (before >= 0 && golfer != before && word(rdram, screen + kState) == 1u)
        {
            if ((golfer >= 12) != (before >= 12))
            {
                const int page = third[player] ? 2 : before >= 12 ? 1 : 0;
                const int next = (page + (before % 4 == 3 ? 1 : 2)) % 3; // off the right edge, or the left
                golfer = static_cast<int16_t>(golfer % 12 + (next != 0 ? 12 : 0));
                word(rdram, screen + kPage) = next != 0;
                third[player] = next == 2;
            }
            sync(rdram, screen);
        }
        before = -1;

        // Shows the golfer's lines, taking them from the list: put ours there meanwhile.
        const uint32_t cell = static_cast<uint32_t>(golfer) - kFirstHost;
        if (!third[player] || cell >= kCells || golfers[cell].about[0].empty())
            return selectionChanged(rdram, ctx, runtime);
        uint32_t *list = &word(rdram, kTexts + 4u * (kFirstText + 2u * static_cast<uint32_t>(golfer)));
        const uint32_t was[2] = {list[0], list[1]};
        for (uint32_t i = 0u; i < 2u; ++i)
        {
            list[i] = kAbout + kLineSize * (2u * cell + i);
            std::memcpy(bytes(rdram, list[i]), golfers[cell].about[i].data(), kLineSize);
        }
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        selectionChanged(rdram, ctx, runtime);
        std::copy_n(was, 2, list);
    }

    void onSetState(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4), state = GPR_U32(ctx, 5);
        if (state == 1u || state == 2u) // also when the turn passes to another player
        {
            const uint32_t player = playerOf(rdram, screen);
            if (golferOf(rdram, screen, player) < 12)
                third[player] = false;
            if (state == 1u)
                slide = third[player] ? 0 : kOffScreen;
            sync(rdram, screen);
        }
        setState(rdram, ctx, runtime);
    }

    void onLoadPicks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        // The game has just filled the lists.
        const uint32_t screen = GPR_U32(ctx, 4);
        std::memcpy(available, bytes(rdram, screen + kAvailable), sizeof(available));
        std::memcpy(outfits, bytes(rdram, screen + kOutfits), sizeof(outfits));
        shown = false;
        std::copy_n(stored[word(rdram, screen + kPlayers) > 1u], 4, third);
        loadPicks(rdram, ctx, runtime);
    }

    void onStorePicks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        std::copy_n(third, 4, stored[word(rdram, GPR_U32(ctx, 4) + kPlayers) > 1u]);
        storePicks(rdram, ctx, runtime);
    }

    // Where third_page.py puts the pictures: portraits in chara_chipset3 from
    // tile 50 on, names in the free places of chara_chipset2.
    constexpr uint32_t kFirstTile = 50u;
    constexpr float kNamePlace[kCells][2] = {{416, 288}, {416, 320}, {416, 352}, {416, 384}, {416, 416}, {416, 448},
                                             {416, 480}, {0, 480}, {80, 480}, {160, 480}, {240, 480}, {320, 480}};

    // Add one picture to a sprite list. The list keeps the next picture's place,
    // size, texture place, depth and colour at +0xE024.
    void onSprite(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (drawing == Draw::none)
            return drawSprite(rdram, ctx, runtime);
        const uint32_t list = GPR_U32(ctx, 4);
        float &u = real(rdram, list + 0xE034u), &v = real(rdram, list + 0xE038u), &depth = real(rdram, list + 0xE044u);
        const float width = real(rdram, list + 0xE03Cu), height = real(rdram, list + 0xE040u), wasDepth = depth;
        if (drawing == Draw::firstPages && shown && depth == 96.0f)
        {
            ctx->pc = GPR_U32(ctx, 31); // the cursor, which is on the third page
            return;
        }
        if (drawing == Draw::thirdPage)
        {
            if (depth > 98.5f || (depth == 96.0f && !shown)) // page one, or a cursor elsewhere
            {
                ctx->pc = GPR_U32(ctx, 31);
                return;
            }
            depth -= 6.0f; // in front of page two
        }
        const bool mine = drawing == Draw::thirdPage || (drawing == Draw::screen && shown);
        // OFFMN's outfit grid calls drawSprite with s0 = slot and s1 = golfer.
        if (GPR_U32(ctx, 31) == 0x57443Cu)
        {
            const uint32_t slot = GPR_U32(ctx, 16), g = GPR_U32(ctx, 17);
            if ((!shown && costumes && (g == 22 || g == 23) && slot == 1) ||
                (shown && guards && g == 23 && (slot == 1 || slot == 2)))
            {
                const uint32_t index = shown ? slot + 1 : (g == 22 ? 1 : 0);
                u = 384 + 32 * (index % 4);
                v = 448 + 32 * (index / 4);
                real(rdram, list + 0xE03Cu) = real(rdram, list + 0xE040u) = 32.0f;
                drawSprite(rdram, ctx, runtime);
                real(rdram, list + 0xE03Cu) = width;
                real(rdram, list + 0xE040u) = height;
                return;
            }
        }
        if (mine && list == lists[3] && width == 64.0f && v < 384.0f)
        {
            const uint32_t golfer = (static_cast<uint32_t>(v) / 64u * 8u + static_cast<uint32_t>(u) / 64u) / 2u;
            if (golfer >= kFirstHost)
            {
                const uint32_t tile = kFirstTile + golfer - kFirstHost;
                u = static_cast<float>(tile % 8u * 64u);
                v = static_cast<float>(tile / 8u * 64u);
            }
        }
        if (mine && list == lists[0] && width == 80.0f && height == 32.0f && u == 416.0f)
        {
            // the name: same place on the screen, from another sheet
            uint32_t saved[16];
            uint8_t *from = bytes(rdram, list + 0xE024u), *to = bytes(rdram, lists[1] + 0xE024u);
            const float *place = kNamePlace[static_cast<uint32_t>(v - 48.0f) / 32u % kCells];
            std::memcpy(saved, to, sizeof(saved));
            std::memcpy(to, from, sizeof(saved));
            real(rdram, lists[1] + 0xE034u) = place[0];
            real(rdram, lists[1] + 0xE038u) = place[1];
            SET_GPR_U32(ctx, 4, lists[1]);
            const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
            drawSprite(rdram, ctx, runtime);
            std::memcpy(to, saved, sizeof(saved));
            return;
        }
        drawSprite(rdram, ctx, runtime);
        depth = wasDepth;
    }

    void onDrawScreen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t sprites = word(rdram, GPR_U32(ctx, 4) + kSprites);
        for (uint32_t i = 0u; i < 4u; ++i)
            lists[i] = word(rdram, sprites + 4u * i);
        drawing = Draw::screen;
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        drawScreen(rdram, ctx, runtime);
        drawing = Draw::none;
    }

    // The game draws page one and, sliding over it, page two. Draw page two once
    // more as page three, sliding over both.
    void onDrawGrid(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4), back = GPR_U32(ctx, 31);
        const bool onThird = shown;
        const int target = onThird ? 0 : kOffScreen;
        slide += slide < target ? kSlideStep : slide > target ? -kSlideStep : 0;

        if (onThird)
            show(rdram, screen, false);
        shown = onThird; // for the cursor
        drawing = Draw::firstPages;
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        drawGrid(rdram, ctx, runtime);
        if (slide < kOffScreen && ctx->pc == back)
        {
            show(rdram, screen, true);
            shown = onThird;
            drawing = Draw::thirdPage;
            const uint32_t wasSlide = word(rdram, screen + kSlide), arrows = word(rdram, screen + kArrows);
            word(rdram, screen + kSlide) = static_cast<uint32_t>(slide);
            word(rdram, screen + kArrows) = 0u; // drawn already
            SET_GPR_U32(ctx, 4, screen);
            const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
            drawGrid(rdram, ctx, runtime);
            word(rdram, screen + kSlide) = wasSlide;
            word(rdram, screen + kArrows) = arrows;
        }
        show(rdram, screen, onThird);
        drawing = Draw::screen;
    }

    // Look for golfer folders, and hook the screen only if there are any.
    void install(PS2Runtime &runtime)
    {
        const char *folder = std::getenv("HSGF_FILES");
        if (folder == nullptr)
            return;
        const auto read = [](const std::filesystem::path &path) {
            std::ifstream in(path, std::ios::binary);
            return std::string(std::istreambuf_iterator<char>(in), {});
        };
        bool any = false;
        for (uint32_t cell = 0u; cell < kCells; ++cell)
        {
            const std::filesystem::path home = std::filesystem::path(folder) / "PAGE3" / std::to_string(kFirstHost + cell);
            if (!std::filesystem::is_directory(home))
                continue;
            Golfer &golfer = golfers[cell];
            golfer.present = any = true;
            golfer.record = read(home / "golfer.bin");
            if (golfer.record.size() != kRecordSize)
                golfer.record.clear();
            golfer.name = read(home / "name.txt");
            golfer.name = golfer.name.substr(0, std::min<size_t>(golfer.name.find_first_of("\r\n"), kNameSize - 1u));
            std::istringstream about(read(home / "about.txt"));
            for (std::string &line : golfer.about)
            {
                std::getline(about, line);
                line = "\aZ" + line.substr(0, std::min<size_t>(line.find('\r'), kLineSize - 3u)); // as the game's own
                line.resize(kLineSize, '\0');
            }
            if (golfer.about[0][2] == '\0')
                golfer.about[0].clear();
            if (!golfer.name.empty())
                golfer.name.resize(kNameSize, '\0');
        }
        if (!any)
            return;
        const auto hook = [&](uint32_t address, PS2Runtime::RecompiledFunction &was, PS2Runtime::RecompiledFunction now) {
            was = runtime.lookupFunction(address);
            runtime.replaceFunction(address, now);
        };
        hook(0x571B00u, initScreen, onInit);
        hook(0x575BE0u, updateScreen, onUpdate);
        hook(0x576FA0u, setState, onSetState);
        hook(0x577150u, selectionChanged, onSelectionChanged);
        hook(0x571E20u, drawScreen, onDrawScreen);
        hook(0x5737B0u, drawGrid, onDrawGrid);
        hook(0x2DCC30u, drawSprite, onSprite);
        hook(0x5784C0u, loadPicks, onLoadPicks);
        hook(0x578600u, storePicks, onStorePicks);
    }
}
