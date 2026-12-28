// Jak's second outfit, from his Jak II game.
//
// The final disc has one outfit for Jak (golfer 23). The alpha of May 2004 has a
// second one, whose files tools/recomp/jak2_outfit.py turns into replacements for
// a HSGF_FILES folder. Three things are missing in the game itself:
//   - an entry in the disc file table for MENU/M_CHAR/COL4/MC23.XB, the Character
//     Select model, which the final disc does not have
//   - permission to pick the outfit: Character Select offers golfers 22 and 23
//     only their first
//   - a check when a remembered pick is loaded, in case the files are gone
// The outfit is number 4, the first of the "second outfit" half, as on the alpha.
#pragma once

namespace jak_outfit
{
    constexpr uint32_t kJak = 23u, kOutfit = 4u;
    constexpr const char *kModel = "MENU\\M_CHAR\\COL4\\MC23.XB";
    // An entry like those of the game's file table and its name, in free memory below
    // the program, after the texts of golfer_page.h.
    constexpr uint32_t kEntry = 0xFF900u, kName = kEntry + 32u;
    bool present = false; // the model is in the folder

    PS2Runtime::RecompiledFunction findFile, loadPicks, modelName;
    PS2Runtime::RecompiledFunction format;
    bool hudExtras = false;

    // GAME formats the portrait path at two call sites. The player offset
    // is in s3. Keep the original formatter for every other call.
    void onFormat(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t back = GPR_U32(ctx, 31);
        if (hudExtras && (back == 0x660850u || back == 0x660874u))
        {
            const uint32_t g = GPR_U32(ctx, 6);
            const uint32_t c = golfer_page::word(rdram, 0x51BCF0u + GPR_U32(ctx, 19));
            const bool third = g >= 12 && g <= 23 && golfer_page::golfers[g - 12].active;
            if ((!third && golfer_page::costumes && (g == 22 || g == 23) && c == 1) ||
                (third && golfer_page::guards && g == 23 && (c == 1 || c == 2)))
            {
                const int n = std::snprintf(reinterpret_cast<char *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu)),
                                            32, "data\\inpane\\pc\\%02uc%u.tm2", g, c);
                SET_GPR_U32(ctx, 2, n);
                ctx->pc = back;
                return;
            }
        }
        format(rdram, ctx, runtime);
    }

    void onModelName(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t g = GPR_U32(ctx, 5), c = GPR_U32(ctx, 6);
        const bool guard = g == 23 && golfer_page::golfers[11].active && golfer_page::guards && (c == 1 || c == 2);
        const bool extra = (g == 22 || g == 23) && !golfer_page::golfers[g - 12].active && golfer_page::costumes && c == 1;
        if (!guard && !extra)
            return modelName(rdram, ctx, runtime);
        // Match SYSTEM's two format strings, keeping the exact colour.
        std::snprintf(reinterpret_cast<char *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu)), 40,
                      "./data/pc/pc%02u/%02up/pc%02u_t%02u_c%02u.mdl", g, c + 1, g, g == 23 ? 3u : 11u, c);
        SET_GPR_U32(ctx, 2, 0u);
        ctx->pc = GPR_U32(ctx, 31);
    }

    void addFile(uint8_t *rdram, const uint32_t (&place)[3])
    {
        const uint32_t entry[8] = {kName, 0u, place[0], 0u, place[1], 0u, place[2], 0u};
        std::memcpy(rdram + kEntry, entry, sizeof(entry));
        std::strcpy(reinterpret_cast<char *>(rdram + kName), (std::string("\\") + kModel + ";1").c_str());
        present = true;
    }

    // Both hooks do their work before the original function: a long one can stop
    // part way to let another thread run, and what follows the call is then too early.

    // find_file(index, name): the table entry, or 0
    void onFindFile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const char *name = reinterpret_cast<const char *>(rdram + (GPR_U32(ctx, 5) & 0x1FFFFFFu));
        if (!present || std::strcmp(name, reinterpret_cast<const char *>(rdram + kName)) != 0)
            return findFile(rdram, ctx, runtime);
        SET_GPR_U32(ctx, 2, kEntry);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // Character Select has just listed what can be picked, and now takes over the
    // picks it remembers: five words per player, the first two golfer and outfit.
    void onLoadPicks(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint8_t *outfits = rdram + ((GPR_U32(ctx, 4) + 0x184u + 8u * kJak) & 0x1FFFFFFu);
        if (present)
            outfits[kOutfit] = 1u;
        if (golfer_page::costumes)
        {
            outfits[1] = 1u;
            (outfits - 8)[1] = 1u;
            rdram[0x32B041] = 2;
            rdram[0x32B081] = 5;
        }
        for (const uint32_t picks : {0x51BB50u, 0x51BBB0u}) // one player, several
            for (uint32_t player = 0u; player < 4u; ++player)
            {
                uint32_t *pick = reinterpret_cast<uint32_t *>(rdram + picks + 0x10u + 0x14u * player);
                if ((pick[0] == kJak || pick[0] == 22u) && (pick[1] >= 8u || (outfits - (pick[0] == 22u ? 8 : 0))[pick[1]] == 0u))
                    pick[1] = 0u;
            }
        loadPicks(rdram, ctx, runtime);
    }

    void install(PS2Runtime &runtime)
    {
        const auto hook = [&](uint32_t address, PS2Runtime::RecompiledFunction &was, PS2Runtime::RecompiledFunction now) {
            was = runtime.lookupFunction(address);
            runtime.replaceFunction(address, now);
        };
        hook(0x122888u, format, onFormat);
        hook(0x2E0860u, modelName, onModelName);
        hook(0x233FE0u, findFile, onFindFile);
        hook(0x5784C0u, loadPicks, onLoadPicks);
    }
}
