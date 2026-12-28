// New rows in the game's own Options menu, for settings the PS2 did not have.
//
// The screen (OFFMN.BIN) makes one object per entry of a list of row types, and
// scrolls, draws and frees whatever is there. Its picture sheets and colour table
// have room for 16 types and use 12. 12 stands for "all rows" in the code, so ours
// start at 13, and their colours and places in the sheets are swapped in while one
// is drawn. A switch is made as a second Gallery
// row and a button as a second Password row, and then given its own type.
// options_sheet.py draws the labels and pictures into the menu's sheets.
//
// See docs/analysis/functions/options-menu.md.
#pragma once

// ps2x/iop/iop_subsystem.h, which the game's side does not see otherwise
namespace ps2x::iop
{
    bool reverbOn() noexcept;
    void setReverbOn(bool on) noexcept;
}

extern bool settingsInMenu; // the F2 screen then leaves them out

namespace options_menu
{
    using ps2x::iop::reverbOn;
    using ps2x::iop::setReverbOn;
    using golfer_page::bytes;
    using golfer_page::real;
    using golfer_page::word;

    // The screen object
    constexpr uint32_t kList = 0x1C0u, kCount = 0x1C4u, kTypes = 0x1C8u, kObjects = 0x1D4u, kCursor = 0x150u;
    constexpr uint32_t kSpriteFields = 16u; // place, place in the picture, depth, colour and more
    // A row object
    constexpr uint32_t kType = 0x6Cu, kColour = 0xD0u, kDark = 0xE0u, kValue = 0xF8u, kSlideNow = 0x110u, kSlideTarget = 0x120u;
    // Constants in OFFMN.BIN: the types as the game appends them, and three bytes of colour (B, G, R) per type
    constexpr uint32_t kGalleryType = 0x5BBAE8u, kPasswordType = 0x5BBB20u, kColours = 0x5BBA10u;
    constexpr uint32_t kFirstType = 13u, kPanelType = 12u, kGalleryOption = 0x51C046u;
    // The first row's help: four texts in MENU.BIN's list for these screens. Ours go behind golfer_page.h's lines.
    constexpr uint32_t kTexts = 0x555EE0u, kFirstHelp = 0x6Bu, kHelp = golfer_page::kAbout + 24u * golfer_page::kLineSize, kHelpLine = 26u;

    struct Place { float u, v; };
    struct Row
    {
        uint8_t colour[3];            // blue, green, red; 127 is full
        Place label, picture;         // cells of 200x40 and 128x128
        const char *help[4];          // about 20 letters a line
        int (*get)() = nullptr;       // a switch; without it, a button
        void (*set)(int) = nullptr;   // or what the button does
        Place words[2] = {{-1, 0}, {-1, 0}}; // cells of 64x40, for other words than OFF and ON
        bool (*usable)() = nullptr;
        bool smallPicture = false;    // 96x96 and on the sheet of the labels: the other one is full
    };

    const Row kRows[] = {
        {{127, 70, 72}, {328, 384}, {0, 384}, {"Sharpness of the", "picture. HD needs a", "fast graphics card.", ""},
         [] { return gsHighPicture() ? 1 : 0; }, [](int v) { setGsHighPicture(v != 0); }, {{256, 0}, {256, 40}}},
        {{127, 62, 96}, {328, 416}, {128, 384}, {"Fill a 16:9 screen", "and see more of the", "course on both", "sides."},
         [] { return gsWidescreen() ? 1 : 0; }, [](int v) { setGsWidescreen(v != 0); }},
        {{127, 62, 122}, {328, 448}, {256, 384}, {"IN: display in the", "center.", "OUT: at the edges.", "Widescreen only."},
         [] { return gsWidescreen() && gsHudAtEdges() ? 1 : 0; }, [](int v) { setGsHudAtEdges(v != 0); }, {{256, 80}, {256, 120}},
         [] { return gsWidescreen(); }},
        {{108, 62, 127}, {328, 480}, {0, 0}, {"Echo on music and", "sounds, as on the", "PS2.", ""},
         [] { return reverbOn() ? 1 : 0; }, [](int v) { setReverbOn(v != 0); }},
        {{88, 62, 127}, {128, 328}, {112, 168}, {"Play the songs of", "Hot Shots Golf 3 in", "menus, replays and", "on five courses."},
         [] { return music::available() && musicChoice == 1 ? 0 : 1; }, [](int v) { musicChoice = 1 - v; }, {{256, 160}, {256, 200}},
         [] { return music::available(); }, true},
        {{68, 62, 127}, {100, 376}, {384, 384}, {"Test your controller", "and change its", "settings.", ""},
         nullptr, [](int) { showControllerScreen(); }},
    };
    constexpr uint32_t kCountOfRows = std::size(kRows);

    PS2Runtime::RecompiledFunction fillList, setState, loadGallery, setSwitch, pressSwitch, confirmButton, drawSwitch, drawButton,
        drawPanel, drawHelp, drawSprite, drawShape;
    const Row *drawing = nullptr; // the row being drawn, while it is one of ours
    bool inPanel = false;
    float late[kSpriteFields];
    uint32_t labelSprites = 0u; // the sprite list of the sheet with the labels

    const Row *rowOf(uint32_t type) { return type - kFirstType < kCountOfRows ? &kRows[type - kFirstType] : nullptr; }
    uint32_t typeOf(uint8_t *rdram, uint32_t object) { return *bytes(rdram, object + kType); }
    bool usable(const Row &row) { return !row.usable || row.usable(); }

    // Value and colours of a row object from the setting.
    void refresh(uint8_t *rdram, uint32_t object, bool jump)
    {
        const Row *row = rowOf(typeOf(rdram, object));
        if (!row)
            return;
        const uint8_t *colour = row->colour;
        for (uint32_t i = 0u; i < 3u; ++i) // the object has them as red, green, blue
        {
            real(rdram, object + kColour + 4u * i) = colour[2u - i];
            real(rdram, object + kDark + 4u * i) = static_cast<float>(colour[2u - i] / 2);
        }
        if (!row->get)
            return;
        const int value = row->get();
        word(rdram, object + kValue) = static_cast<uint32_t>(value);
        *bytes(rdram, object + 0x160u) = value != 0;
        *bytes(rdram, object + 0x161u) = value != 1;
        if (jump)
            real(rdram, object + kSlideNow) = real(rdram, object + kSlideTarget) = 64.0f * static_cast<float>(value);
    }

    // The list of types is about to be made into objects: add ours, as types the game knows.
    void onFillList(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4), back = GPR_U32(ctx, 31);
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        fillList(rdram, ctx, runtime);
        const auto append = runtime->lookupFunction(0x593790u); // vector: insert(list, end, count, value)
        for (const Row &row : kRows)
        {
            SET_GPR_U32(ctx, 4, screen + kList);
            SET_GPR_U32(ctx, 5, word(rdram, screen + kTypes) + word(rdram, screen + kCount));
            SET_GPR_U32(ctx, 6, 1u);
            SET_GPR_U32(ctx, 7, row.get ? kGalleryType : kPasswordType);
            SET_GPR_U32(ctx, 31, back);
            append(rdram, ctx, runtime);
        }
    }

    // The screen enters its first state as soon as all objects are there: make the last ones ours.
    void onSetState(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4), first = word(rdram, screen + kCount) - kCountOfRows;
        uint8_t *types = bytes(rdram, word(rdram, screen + kTypes) + first);
        for (uint32_t i = 0u; i < kCountOfRows && types[i] < kFirstType; ++i)
        {
            const uint32_t object = word(rdram, word(rdram, screen + kObjects) + 4u * (first + i));
            types[i] = *bytes(rdram, object + kType) = static_cast<uint8_t>(kFirstType + i);
            refresh(rdram, object, true);
            for (uint32_t line = 0u; line < 4u; ++line)
                std::snprintf(reinterpret_cast<char *>(bytes(rdram, kHelp + kHelpLine * (4u * i + line))), kHelpLine, "%s", kRows[i].help[line]);
        }
        setState(rdram, ctx, runtime);
    }

    // A Gallery row takes its value from the option; show ours there for the moment.
    void onLoadGallery(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t object = GPR_U32(ctx, 4);
        const Row *row = rowOf(typeOf(rdram, object));
        uint16_t &option = *reinterpret_cast<uint16_t *>(bytes(rdram, kGalleryOption));
        const uint16_t was = option;
        if (row)
            option = static_cast<uint16_t>(row->get());
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        loadGallery(rdram, ctx, runtime);
        option = was;
        refresh(rdram, object, true);
    }

    void onSetSwitch(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t object = GPR_U32(ctx, 4);
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        setSwitch(rdram, ctx, runtime);
        const Row *row = rowOf(typeOf(rdram, object));
        if (!row)
            return;
        const int musicWas = musicChoice;
        row->set(static_cast<int>(word(rdram, object + kValue)));
        saveSettings();
        // One switch can lock another.
        const uint32_t screen = word(rdram, object + 0x54u), count = word(rdram, screen + kCount);
        for (uint32_t i = 0u; i < count; ++i)
            if (const uint32_t other = word(rdram, word(rdram, screen + kObjects) + 4u * i); other != object && rowOf(typeOf(rdram, other)))
                refresh(rdram, other, true);
        if (musicChoice != musicWas)
            music::restart(rdram, ctx);
    }

    // a3 is the button: left and right change the value.
    void onPressSwitch(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const Row *row = rowOf(typeOf(rdram, GPR_U32(ctx, 4)));
        const uint32_t button = GPR_U32(ctx, 7);
        if (row && !usable(*row) && (button == 0x2000u || button == 0x8000u))
        {
            SET_GPR_U32(ctx, 2, 0u);
            ctx->pc = GPR_U32(ctx, 31);
            return;
        }
        pressSwitch(rdram, ctx, runtime);
    }

    void onConfirmButton(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const Row *row = rowOf(typeOf(rdram, GPR_U32(ctx, 4)));
        if (row)
            row->set(1);
        confirmButton(rdram, ctx, runtime);
    }

    template <PS2Runtime::RecompiledFunction &draw>
    void onDrawRow(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        drawing = rowOf(typeOf(rdram, GPR_U32(ctx, 4)));
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        draw(rdram, ctx, runtime);
        drawing = nullptr;
    }

    // The panel on the right takes everything from the type under the cursor.
    void onDrawPanel(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4);
        uint8_t &type = *bytes(rdram, word(rdram, screen + kTypes) + word(rdram, screen + kCursor));
        const Row *row = rowOf(type);
        if (!row)
            return drawPanel(rdram, ctx, runtime);
        const uint8_t was = type;
        type = static_cast<uint8_t>(kPanelType);
        std::memcpy(bytes(rdram, kColours + 3u * kPanelType), row->colour, 3u);
        drawing = row;
        inPanel = true;
        labelSprites = 0u;
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        drawPanel(rdram, ctx, runtime);
        if (row->smallPicture && labelSprites)
        {
            const uint32_t labels = labelSprites;
            float *place = &real(rdram, labels + 0xE024u), before[kSpriteFields];
            std::copy_n(place, kSpriteFields, before);
            std::copy_n(late, kSpriteFields, place);
            place[2] = 126.0f; // a little less than 128 and 96, to stay clear of the neighbour in the sheet
            place[6] = 94.5f;
            place[7] = 96.0f;
            const uint32_t back = GPR_U32(ctx, 31);
            SET_GPR_U32(ctx, 4, labels);
            drawSprite(rdram, ctx, runtime);
            SET_GPR_U32(ctx, 31, back);
            std::copy_n(before, kSpriteFields, place);
        }
        inPanel = false;
        drawing = nullptr;
        type = was;
    }

    // Our help text, as that of the first row.
    void onDrawHelp(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t screen = GPR_U32(ctx, 4);
        uint8_t &type = *bytes(rdram, word(rdram, screen + kTypes) + word(rdram, screen + kCursor));
        if (!rowOf(type))
            return drawHelp(rdram, ctx, runtime);
        const uint8_t was = type;
        uint32_t *list = &word(rdram, kTexts + 4u * kFirstHelp), texts[4];
        std::copy_n(list, 4, texts);
        for (uint32_t line = 0u; line < 4u; ++line)
            list[line] = kHelp + kHelpLine * (4u * (was - kFirstType) + line);
        type = 0u;
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        drawHelp(rdram, ctx, runtime);
        type = was;
        std::copy_n(texts, 4, list);
    }

    void onSprite(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (!drawing)
            return drawSprite(rdram, ctx, runtime);
        const uint32_t list = GPR_U32(ctx, 4);
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        // x, y, width, height on the screen; u, v, width, height in the picture
        float *place = &real(rdram, list + 0xE024u), was[8];
        std::copy_n(place, 8, was);
        const auto from = [&](Place cell) {
            place[4] = cell.u;
            place[5] = cell.v;
        };
        if (was[4] == 328.0f && was[2] == 200.0f)
        {
            from(drawing->label);
            labelSprites = list;
        }
        else if (inPanel && was[2] == 128.0f && was[3] == 128.0f && was[5] == 384.0f)
        {
            from(drawing->picture);
            if (drawing->smallPicture)
            {
                std::copy_n(place, kSpriteFields, late); // over the box, which is drawn later on the labels' sheet
                std::copy_n(was, 8, place);
                SET_GPR_U32(ctx, 2, 0u);
                ctx->pc = GPR_U32(ctx, 31);
                return;
            }
        }
        else if (!inPanel && was[5] == 272.0f && was[2] == 64.0f && drawing->words[0].u >= 0.0f)
        {
            // The window onto the strip "ON OFF" moves left by 64 as the switch goes on. Show our words the same way.
            const float on = 72.0f - was[4];
            for (int i = 0; i < 2; ++i)
            {
                const float shift = on - 64.0f * static_cast<float>(i), left = std::max(shift, 0.0f), wide = 64.0f - std::abs(shift);
                if (wide <= 0.0f)
                    continue;
                place[0] = was[0] + left;
                place[2] = place[6] = wide;
                from({drawing->words[i].u + left - shift, drawing->words[i].v});
                SET_GPR_U32(ctx, 4, list);
                drawSprite(rdram, ctx, runtime);
            }
            std::copy_n(was, 8, place);
            return;
        }
        drawSprite(rdram, ctx, runtime);
        std::copy_n(was, 8, place);
    }

    // Draws a shape from a table; the result has a buffer to free in its third word. A locked switch has no red arrows.
    void onShape(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t table = GPR_U32(ctx, 5);
        if (!drawing || usable(*drawing) || (table != 0x5BBC8Cu && table != 0x5BBC9Au))
            return drawShape(rdram, ctx, runtime);
        word(rdram, GPR_U32(ctx, 4) + 8u) = 0u;
        ctx->pc = GPR_U32(ctx, 31);
    }

    // The rows need their labels: only with the changed picture sheet among the extra files.
    void install(PS2Runtime &runtime)
    {
        const char *folder = std::getenv("HSGF_FILES");
        if (folder == nullptr || !std::filesystem::exists(std::filesystem::path(folder) / "MENU" / "M_MENU1" / "MENU11.XB"))
            return;
        settingsInMenu = true;
        const auto hook = [&](uint32_t address, PS2Runtime::RecompiledFunction &was, PS2Runtime::RecompiledFunction now) {
            was = runtime.lookupFunction(address);
            runtime.replaceFunction(address, now);
        };
        hook(0x58FE80u, fillList, onFillList);
        hook(0x58DD30u, setState, onSetState);
        hook(0x591E80u, loadGallery, onLoadGallery);
        hook(0x591CB0u, setSwitch, onSetSwitch);
        hook(0x591BA0u, pressSwitch, onPressSwitch);
        hook(0x591430u, confirmButton, onConfirmButton);
        hook(0x591A30u, drawSwitch, onDrawRow<drawSwitch>);
        hook(0x5912F0u, drawButton, onDrawRow<drawButton>);
        hook(0x58B790u, drawPanel, onDrawPanel);
        hook(0x58C640u, drawHelp, onDrawHelp);
        hook(0x2DCC30u, drawSprite, onSprite);
        hook(0x2DFCB0u, drawShape, onShape);
    }
}
