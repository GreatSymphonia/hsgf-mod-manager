// Replacements for functions of Hot Shots Golf Fore! (SCUS-97401) in the
// PS2Recomp trial. Applied by the runtime when it loads the main executable.
#include "runtime/gs/gs_gpu_renderer.h"
#include "MoviePlayer.h"
#include "game_overrides.h"
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"
#include "ps2_syscalls.h"
#include "ps2_recompiled_functions.h"
#include "function_table.h"
#include "vu_support.h"
#include "Vu0Program.h"
#include "runtime/ee_scheduler.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <cfenv>
#include <cstdlib>
#include <cstring>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

// The runtime finds functions in one table indexed by address. It covers every
// program file, with GAME.BIN's 0x53CD80-0x6D0000 as the highest.
extern const uint32_t g_ps2RecompiledFunctionTableBase = 0x100000u;
extern const uint32_t g_ps2RecompiledFunctionTableEnd = 0x700000u;
extern const uint32_t g_ps2RecompiledFunctionTableSlotCount = 0x180000u;
PS2Runtime::RecompiledFunction g_ps2RecompiledFunctionTable[0x180000u] = {};

extern const FunctionEntry table_main[], table_game[];
extern const unsigned table_main_size, table_game_size;

#include "golfer_page.h"
#include "jak_outfit.h"
#include "widescreen.h"
#include "music.h"
#include "replay_poses.h"
#include "options_menu.h"
#include <atomic>
#include <stdexcept>
#include <condition_variable>
#include <memory>

namespace ps2_stubs
{
    void setDiscCacheRead(bool (*reader)(uint32_t, uint8_t *, size_t));
}

namespace
{
    PS2Runtime::RecompiledFunction &slotOf(uint32_t address)
    {
        const uint32_t offset = address - g_ps2RecompiledFunctionTableBase;
        if (address < g_ps2RecompiledFunctionTableBase || (offset & 3u) ||
            offset / 4u >= g_ps2RecompiledFunctionTableSlotCount)
            throw std::out_of_range("Invalid overlay address " + std::to_string(address));
        return g_ps2RecompiledFunctionTable[offset / 4u];
    }

    // Before the runtime looks for the program's entry point.
    const bool mainTableFilled = []
    {
        for (unsigned i = 0; i < table_main_size; ++i)
            slotOf(table_main[i].address) = table_main[i].function;
        return true;
    }();

    // MENU.BIN with OFFMN.BIN, GAME.BIN and MOVIE.BIN load at the same address.
    // 0x100A50 runs once a file is in memory and before its first function, so
    // swap the functions there. Its first argument points at the file's header.
    constexpr uint32_t kOverlay = 0x53CD80u;
    std::vector<PS2Runtime::RecompiledFunction> menuTable; // with our replacements
    PS2Runtime::RecompiledFunction startOverlay = nullptr;

    PS2Runtime::RecompiledFunction chooseSpectators = nullptr;
    PS2Runtime::RecompiledFunction heightMapMake = nullptr;

    void makeHeightMapInMemory(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        // GAME.BIN tests the low byte of a3 at 0x53F0C4 after generating a
        // missing map. The disc cannot accept writes. Use the original
        // in-memory path to keep the map and avoid the create failure loop
        // at 0x53F118. Leave the normal read and generation flags alone.
        if (ctx->pc == 0x53ED40u)
            SET_GPR_U32(ctx, 7, 0u);
        heightMapMake(rdram, ctx, runtime);
    }
    void chooseSpectatorsInFile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime);

    void useReplacementFiles(uint8_t *rdram);

    void swapAndStartOverlay(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t header = GPR_U32(ctx, 4);
        const uint32_t file = *reinterpret_cast<uint32_t *>(rdram + (header & 0x1FFFFFCu) + 4u);
        std::cerr << "\n[hsgf] loaded file " << file << " at 0x" << std::hex << header << std::dec << std::endl;
        if (file == 1u)
            useReplacementFiles(rdram);
        if (header == kOverlay)
        {
            PS2Runtime::RecompiledFunction *first = &slotOf(kOverlay);
            if (file == 4u)
            {
                std::fill_n(first, menuTable.size(), nullptr);
                for (unsigned i = 0; i < table_game_size; ++i)
                    slotOf(table_game[i].address) = table_game[i].function;
                // Every wrapper retains and later invokes the original. Reject
                // an incomplete overlay here rather than calling a null target.
                const auto required = [](uint32_t address) -> PS2Runtime::RecompiledFunction & {
                    auto &target = slotOf(address);
                    if (!target)
                        throw std::runtime_error("Missing GAME.BIN function at " + std::to_string(address));
                    return target;
                };
                chooseSpectators = required(0x543630u);
                slotOf(0x543630u) = chooseSpectatorsInFile;
                heightMapMake = required(0x53ED40u);
                slotOf(0x53ED40u) = makeHeightMapInMemory;
                widescreen::installInGame(required);
                music::installInGame(required);
                replay_poses::installInGame(required);
            }
            else
            {
                std::copy(menuTable.begin(), menuTable.end(), first);
                music::cdPlayer = false;
                music::use(rdram, -1);
            }
        }
        startOverlay(rdram, ctx, runtime);
    }

    void returnZero(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        SET_GPR_S32(ctx, 2, 0);
        ctx->pc = GPR_U32(ctx, 31);
    }

    void returnOne(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        SET_GPR_S32(ctx, 2, 1);
        ctx->pc = GPR_U32(ctx, 31);
    }

    void returnMinusOne(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        SET_GPR_S32(ctx, 2, -1);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // sceSifLoadStartModule(path, argSize, args, result): the runtime's
    // sceSifLoadModule also starts the module, so only the result is missing.
    // USBD.IRX never finds its hardware and keeps retrying: 99.6% of all emulated
    // second-processor work. It only serves the USB keyboard, which we leave out.
    void loadStartModule(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t result = GPR_U32(ctx, 7);
        const uint32_t back = GPR_U32(ctx, 31);
        std::string path;
        for (uint32_t at = GPR_U32(ctx, 4); path.size() < 128 && READ8(at) != 0; ++at)
            path += static_cast<char>(std::toupper(READ8(at)));
        if (path.find("USBD.IRX") != std::string::npos || path.find("USBKB.IRX") != std::string::npos)
            SET_GPR_S32(ctx, 2, 100); // any module number
        else
            ps2_syscalls::sceSifLoadModule(rdram, ctx, runtime);
        // DEV9.IRX is the network adapter's driver. It reports 1 when there is none,
        // and the game then leaves the network modules out.
        if (result != 0u)
            WRITE32(result, path.find("DEV9.IRX") != std::string::npos ? 1u : 0u);
        ctx->pc = back;
    }

    // Find a file in the disc image's ISO 9660 directory. HSGF_ISO names the
    // image, which is only ever opened for reading.
    bool findOnDisc(std::string path, uint32_t &sector, uint32_t &size)
    {
        const char *image = std::getenv("HSGF_ISO");
        std::ifstream iso(image ? image : "", std::ios::binary);
        if (!iso)
            return false;
        if (const size_t colon = path.find(':'); colon != std::string::npos)
            path.erase(0, colon + 1);
        path = path.substr(0, path.find(';'));
        for (char &c : path)
            c = c == '/' ? '\\' : static_cast<char>(std::toupper(static_cast<unsigned char>(c)));

        std::vector<uint8_t> block(2048);
        iso.seekg(16 * 2048);
        iso.read(reinterpret_cast<char *>(block.data()), 2048);
        std::memcpy(&sector, &block[156 + 2], 4);
        std::memcpy(&size, &block[156 + 10], 4);
        size_t at = 0;
        while (iso && at < path.size())
        {
            const size_t next = std::min(path.find('\\', at), path.size());
            const std::string part = path.substr(at, next - at);
            at = next + 1;
            if (part.empty())
                continue;
            block.resize(size);
            iso.seekg(static_cast<std::streamoff>(sector) * 2048);
            iso.read(reinterpret_cast<char *>(block.data()), size);
            bool found = false;
            for (size_t entry = 0; iso && !found && entry + 33 < block.size();)
            {
                const size_t length = block[entry];
                if (length == 0) // entries do not cross sectors
                {
                    entry = (entry / 2048 + 1) * 2048;
                    continue;
                }
                std::string name(reinterpret_cast<char *>(&block[entry + 33]), block[entry + 32]);
                if (name.substr(0, name.find(';')) == part)
                {
                    std::memcpy(&sector, &block[entry + 2], 4);
                    std::memcpy(&size, &block[entry + 10], 4);
                    found = true;
                }
                entry += length;
            }
            if (!found)
                return false;
        }
        return static_cast<bool>(iso);
    }

    // sceCdSearchFile(file, path). The runtime makes up sector numbers, but the
    // game compares them with its own table and then reads by sector.
    void searchFile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        uint32_t *file = reinterpret_cast<uint32_t *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu));
        const char *path = reinterpret_cast<const char *>(rdram + (GPR_U32(ctx, 5) & 0x1FFFFFFu));
        uint32_t sector = 0u, size = 0u;
        const bool found = findOnDisc(path, sector, size);
        if (found)
        {
            file[0] = sector;
            file[1] = size;
        }
        SET_GPR_S32(ctx, 2, found ? 1 : 0);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // Replacement files. HSGF_FILES names a folder laid out like the disc, such
    // as PC/PC21/PC2100.XB; a file in it is used instead of the one on the disc
    // and may have another size. The game finds its files through a table in
    // SYSTEM.BIN, so each replacement gets sector numbers past the end of any
    // disc there, and reads of those sectors come from the folder.
    constexpr uint32_t kFileTable = 0x2F9900u, kFileCount = 6174u;
    constexpr uint32_t kFirstFreeSector = 0x1000000u;
    struct Replacement
    {
        uint32_t sectors;
        std::filesystem::path path;
        std::vector<char> cached;
    };
    std::map<uint32_t, Replacement> replacements; // by first sector
    PS2Runtime::RecompiledFunction readDisc = nullptr;

    // The disc file table is available before the first menu. Read common
    // files then, and queue the rest of a course when its first file is used.
    // Only the worker touches the image. A miss never waits for its I/O.
    class DiscAhead
    {
        struct Entry
        {
            uint32_t count;
            std::string group;
            bool header = false;
            bool common() const { return group.empty() || header; }
        };
        using Data = std::vector<uint8_t>;
        std::map<uint32_t, Entry> index;
        std::vector<uint32_t> backgrounds;
        std::map<uint32_t, std::shared_ptr<const Data>> ready;
        std::mutex mutex;
        std::condition_variable changed;
        std::string requested;
        bool stopping = false;
        std::thread worker;

        void run(const std::string &path)
        {
            std::ifstream file(path, std::ios::binary);
            if (!file)
                return;
            // The first menu requests a random background immediately.
            // Keep each pass in disc order to avoid extra seeks.
            std::sort(backgrounds.begin(), backgrounds.end());
            std::vector<uint32_t> order = backgrounds;
            for (const auto &[first, entry] : index)
                if (!std::binary_search(backgrounds.begin(), backgrounds.end(), first))
                    order.push_back(first);
            std::string group;
            for (;;)
            {
                // Common files include menu previews, caddies, equipment,
                // spectators and course headers. Only one course stays hot.
                size_t budget = (group.empty() ? 104u : 48u) << 20;
                for (const uint32_t first : order)
                {
                    const auto &entry = index.at(first);
                    if (entry.common() ? !group.empty() : entry.group != group)
                        continue;
                    {
                        std::lock_guard lock(mutex);
                        if (stopping)
                            return;
                        if (!group.empty() && group != requested)
                            break;
                    }
                    const size_t bytes = size_t(entry.count) * 2048u;
                    if (bytes > budget)
                        continue;
                    auto data = std::make_shared<Data>(bytes);
                    file.clear();
                    file.seekg(std::streamoff(first) * 2048);
                    if (!file.read(reinterpret_cast<char *>(data->data()), bytes))
                        continue;
                    budget -= bytes;
                    std::lock_guard lock(mutex);
                    ready[first] = std::move(data);
                }
                std::unique_lock lock(mutex);
                changed.wait(lock, [&] { return stopping || group != requested; });
                if (stopping)
                    return;
                group = requested;
                std::erase_if(ready, [&](const auto &item) { return !index.at(item.first).common(); });
            }
        }
    public:
        ~DiscAhead()
        {
            if (worker.joinable())
            {
                { std::lock_guard lock(mutex); stopping = true; }
                changed.notify_one();
                worker.join();
            }
        }
        void add(const std::string &name, uint32_t first, uint32_t count)
        {
            if (!first || !count || first >= kFirstFreeSector || count > kFirstFreeSector - first)
                return;
            if (name.starts_with("MENU\\M_WALL\\"))
                backgrounds.push_back(first);
            if (name.starts_with("CY\\") || name.starts_with("GE\\") || name.starts_with("GLY\\") ||
                name.starts_with("MENU\\M_CHAR\\COL0\\") || name.starts_with("MENU\\M_WALL\\"))
                index.emplace(first, Entry{count, {}});
            else if (name.starts_with("CRS\\SSN") && name.size() >= 14 && name[8] == '\\')
            {
                const auto kind = name.substr(9, 3);
                const bool background = kind.starts_with("BG");
                if (background || kind == "HOL" || kind == "GRD" || kind == "CMN")
                    index.emplace(first, Entry{count, name.substr(7, 1) + name.substr(background ? 11 : 12, 2),
                                               kind == "CMN"});
            }
        }
        bool start()
        {
            const char *path = std::getenv("HSGF_ISO");
            if (!path || index.empty() || std::getenv("HSGF_NO_READ_AHEAD"))
                return false;
            try
            {
                worker = std::thread([this, image = std::string(path)] {
                    try { run(image); }
                    catch (const std::exception &) { /* A cache miss uses the normal disc reader. */ }
                });
                return true;
            }
            catch (const std::exception &) { return false; }
        }
        bool read(uint32_t sector, uint8_t *dst, size_t bytes)
        {
            auto it = index.upper_bound(sector);
            if (it == index.begin())
                return false;
            const auto &[first, entry] = *--it;
            const size_t offset = size_t(sector - first) * 2048u;
            const size_t size = size_t(entry.count) * 2048u;
            if (offset >= size || bytes > size - offset)
                return false;
            std::shared_ptr<const Data> data;
            {
                std::lock_guard lock(mutex);
                if (!entry.group.empty() && requested != entry.group)
                {
                    requested = entry.group;
                    changed.notify_one();
                }
                const auto hit = ready.find(first);
                if (hit == ready.end())
                    return false;
                data = hit->second;
            }
            std::memcpy(dst, data->data() + offset, bytes);
            if (std::getenv("PS2X_FRAME_LOG"))
                std::fprintf(stderr, "[ahead] sector=%u bytes=%zu\n", sector, bytes);
            return true;
        }
    };
    std::unique_ptr<DiscAhead> discAhead;

    std::string discName(std::string path)
    {
        for (char &c : path)
            c = c == '/' ? '\\' : static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
        path = path.substr(0, path.find(';'));
        return path.substr(std::min(path.find_first_not_of('\\'), path.size()));
    }

    void useReplacementFiles(uint8_t *rdram)
    {
        const char *folder = std::getenv("HSGF_FILES");
        if (folder == nullptr || !replacements.empty())
            return;
        std::map<std::string, std::filesystem::path> files;
        std::error_code error;
        for (std::filesystem::recursive_directory_iterator at(folder, error), end; !error && at != end; at.increment(error))
            if (at->is_regular_file())
                files[discName(at->path().lexically_relative(folder).generic_string())] = at->path();
        golfer_page::costumes = files.contains(jak_outfit::kModel) &&
            files.contains("MENU\\M_CHAR\\COL0\\MC22.XB") && files.contains("MENU\\M_CHAR\\COL0\\MC23.XB")
            && files.contains("MENU\\M_MENU1\\MENU06.XB");
        for (const std::string g : {"22", "23"})
        {
            golfer_page::costumes &= files.contains("PC\\PC" + g + "\\PC" + g + "01.XB")
                && files.contains("RESULT\\PC" + g + "\\COL01.XB")
                && files.contains("OUTFIT\\" + g + "-1.PNG");
        }
        golfer_page::guards = files.contains("PAGE3\\23\\MENU\\M_CHAR\\COL0\\MC23.XB")
            && files.contains("PAGE3\\23\\PC\\PC23\\PC2301.XB") && files.contains("PAGE3\\23\\PC\\PC23\\PC2302.XB")
            && files.contains("OUTFIT\\GUARD-1.PNG") && files.contains("OUTFIT\\GUARD-2.PNG");
        jak_outfit::hudExtras = files.contains("INP\\SMPLY22.XB") && files.contains("INP\\SMPLY23.XB")
            && files.contains("PAGE3\\23\\INP\\SMPLY23.XB");
        // Golfers on the third Character Select page keep theirs for later.
        std::map<std::string, std::vector<std::pair<uint32_t, std::filesystem::path>>> later; // cell, file
        std::map<std::string, std::vector<std::pair<int, std::filesystem::path>>> songs;      // season, file
        for (auto file = files.begin(); file != files.end();)
        {
            char name[256];
            uint32_t golfer = 0u;
            if (file->first.starts_with("OUTFIT\\")) // pictures for third_page.py
            {
                file = files.erase(file);
                continue;
            }
            int season = 0;
            if (std::string onDisc; music::parseName(file->first, season, onDisc))
            {
                songs[onDisc].emplace_back(season, file->second);
                file = files.erase(file);
                continue;
            }
            if (!file->first.starts_with("PAGE3\\"))
            {
                ++file;
                continue;
            }
            if (std::sscanf(file->first.c_str(), "PAGE3\\%u\\%255s", &golfer, name) == 2 && golfer - 12u < 12u &&
                std::strchr(name, '\\') != nullptr)
                later[name].emplace_back(golfer - 12u, file->second);
            file = files.erase(file);
        }
        if (error)
            std::cerr << "[HSGF] cannot read the replacement folder " << folder << ": " << error.message() << std::endl;

        uint32_t sector = kFirstFreeSector;
        auto ahead = std::make_unique<DiscAhead>();
        // Give a file sectors of its own. Fills in its first and last sector and count.
        size_t cacheBudget = 24u << 20;
        const auto place = [&](const std::string &name, const std::filesystem::path &path, uint32_t (&out)[3], bool song = false) {
            const uint64_t size = std::filesystem::file_size(path, error);
            const uint32_t sectors = static_cast<uint32_t>((size + 2047u) / 2048u);
            if (name.starts_with("ZZBIN\\"))
                std::cerr << "[HSGF] not replaced, program code is built in: " << name << std::endl;
            else if (error || sectors == 0u)
                std::cerr << "[HSGF] not replaced, empty or unreadable: " << path.string() << std::endl;
            else
            {
                out[0] = sector;
                out[1] = sector + sectors - 1u;
                out[2] = sectors;
                auto &file = replacements[sector];
                file = {sectors, path, {}};
                // Read small replacement songs once during registration.
                // A short read leaves the ordinary sector reader in charge.
                if (song && size <= cacheBudget)
                {
                    std::vector<char> data(static_cast<size_t>(size));
                    std::ifstream in(path, std::ios::binary);
                    if (in.read(data.data(), static_cast<std::streamsize>(size)))
                    {
                        cacheBudget -= data.size();
                        file.cached.swap(data);
                    }
                }
                sector += sectors;
                return true;
            }
            return false;
        };
        for (uint32_t i = 0u; i < kFileCount; ++i)
        {
            // name, unused, first sector, 0, last sector, 0, sector count, 0
            uint32_t *entry = reinterpret_cast<uint32_t *>(rdram + kFileTable + 32u * i);
            const uint32_t off = entry[0] & 0x1FFFFFFu;
            const char *raw = reinterpret_cast<const char *>(rdram + off);
            const auto *end = static_cast<const char *>(std::memchr(raw, 0, std::min(256u, 0x2000000u - off)));
            if (!end)
                continue;
            const std::string name = discName(std::string(raw, end));
            ahead->add(name, entry[2], entry[6]);
            uint32_t mine[3];
            if (const auto file = files.find(name); file != files.end())
            {
                if (place(name, file->second, mine))
                {
                    std::cerr << "[HSGF] replaced " << name << ", " << entry[6] << " sectors on the disc, " << mine[2] << " now" << std::endl;
                    entry[2] = mine[0];
                    entry[4] = mine[1];
                    entry[6] = mine[2];
                }
                files.erase(file);
            }
            if (const auto kept = songs.find(name); kept != songs.end())
            {
                const uint32_t at = kFileTable + 32u * i;
                for (const auto &[season, path] : kept->second)
                    if (place(name, path, mine, true))
                    {
                        music::songs[at].disc = {{entry[2], entry[4], entry[6]}};
                        music::songs[at].other[season] = {{mine[0], mine[1], mine[2]}};
                    }
                songs.erase(kept);
            }
            if (const auto kept = later.find(name); kept != later.end())
            {
                for (const auto &[cell, path] : kept->second)
                    if (place(name, path, mine))
                        golfer_page::golfers[cell].files.push_back({kFileTable + 32u * i, {mine[0], mine[1], mine[2]}, {entry[2], entry[4], entry[6]}});
                later.erase(kept);
            }
        }
        music::use(rdram, -1);
        if (const auto file = files.find(jak_outfit::kModel); file != files.end())
        {
            if (uint32_t mine[3]; place(file->first, file->second, mine))
            {
                jak_outfit::addFile(rdram, mine);
                std::cerr << "[HSGF] added " << file->first << ", " << mine[2] << " sectors: Jak has a second outfit" << std::endl;
            }
            files.erase(file);
        }
        if (!discAhead)
            discAhead = std::move(ahead);
        for (const auto &[name, kept] : songs)
            std::cerr << "[HSGF] not a file of this game: MUSIC " << name << std::endl;
        for (const auto &[name, kept] : later)
            std::cerr << "[HSGF] not a file of this game: PAGE3 " << name << std::endl;
        for (const auto &[name, path] : files)
            std::cerr << "[HSGF] not a file of this game: " << name << std::endl;
    }

    // sceCdRead(sector, count, buffer, mode)
    void readDiscOrFolder(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t sector = GPR_U32(ctx, 4);
        struct ReadTiming
        {
            uint32_t sector, sectors;
            const char *source;
            std::chrono::steady_clock::time_point start;
            ~ReadTiming()
            {
                if (!source)
                    return;
                const double ms = std::chrono::duration<double, std::milli>(
                    std::chrono::steady_clock::now() - start).count();
                if (ms >= 10.0)
                    std::fprintf(stderr, "[stall] %s %.1f ms sector=%u count=%u\n", source, ms, sector, sectors);
            }
        };
        static const bool traceReads = std::getenv("PS2X_FRAME_LOG") != nullptr;
        ReadTiming timing{sector, GPR_U32(ctx, 5), traceReads ? "disc" : nullptr, std::chrono::steady_clock::now()};
        if (sector < kFirstFreeSector || replacements.empty())
            return readDisc(rdram, ctx, runtime);
        const auto end = replacements.upper_bound(sector);
        if (end == replacements.begin())
            return readDisc(rdram, ctx, runtime);
        const auto &[first, file] = *std::prev(end);
        if (traceReads)
            timing.source = file.cached.empty() ? "replacement" : "cached";
        const uint32_t to = GPR_U32(ctx, 6) & 0x1FFFFFFu;
        const size_t bytes = std::min<size_t>(static_cast<size_t>(GPR_U32(ctx, 5)) * 2048u, 0x2000000u - to);
        std::memset(rdram + to, 0, bytes);
        const size_t offset = static_cast<size_t>(sector - first) * 2048u;
        size_t copied = 0;
        if (!file.cached.empty())
        {
            if (offset < file.cached.size())
            {
                copied = std::min(bytes, file.cached.size() - offset);
                std::memcpy(rdram + to, file.cached.data() + offset, copied);
            }
        }
        else if (sector - first < file.sectors)
        {
            std::ifstream in(file.path, std::ios::binary);
            in.seekg(static_cast<std::streamoff>(offset));
            in.read(reinterpret_cast<char *>(rdram + to), static_cast<std::streamsize>(bytes));
            copied = static_cast<size_t>(in.gcount());
        }
        static std::set<uint32_t> reported;
        if (reported.insert(first).second)
            std::cerr << "[HSGF] " << (!copied ? "could not read " : file.cached.empty() ? "read " : "cached read ") << file.path.string() << std::endl;
        SET_GPR_S32(ctx, 2, copied ? 1 : 0);
        ctx->pc = GPR_U32(ctx, 31);
    }

    // MOVIE.BIN and MENU.BIN load at the same address. The word after the MWo3
    // magic says which file is there; 5 is MOVIE.BIN. MoviePlayer.h plays in place of its
    // player, which needs the PS2's video chip. HSGF_MOVIES=0 skips the movies.
    PS2Runtime::RecompiledFunction menuCodeAtMoviePlayer = nullptr;

    void playMovie(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (*reinterpret_cast<uint32_t *>(rdram + 0x53CD84u) != 5u)
            return menuCodeAtMoviePlayer(rdram, ctx, runtime);

        // One picture of the game at a time: this hands over to a function of the game that returns here, first the one
        // that reads the controllers, then the one that waits for the next picture. Then it looks at the buttons.
        constexpr uint32_t kHere = 0x54D110u, kPads = 0x50E950u;
        static uint32_t back = 0u; // where the player returns to; 0 when none is playing
        static bool wait = false;
        const auto call = [&](uint32_t function, uint32_t argument) {
            SET_GPR_U32(ctx, 4, argument);
            SET_GPR_U32(ctx, 31, kHere);
            ctx->pc = function;
        };
        if (back == 0u)
        {
            std::string path = reinterpret_cast<const char *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu));
            if (const char *other = std::getenv("HSGF_MOVIE")) // for tests: this one instead, such as ED01.PSS
                path = std::string("cdrom0:\\A\\") + other + ";1";
            std::cerr << "\n[hsgf] movie " << path << std::endl;
            const char *setting = std::getenv("HSGF_MOVIES"), *image = std::getenv("HSGF_ISO");
            uint32_t sector = 0u, size = 0u;
            if ((setting && std::string(setting) == "0") || !gsGpuRendererOnly() || !findOnDisc(path, sector, size) ||
                !MoviePlayer::Start(image, static_cast<uint64_t>(sector) * 2048u, size))
                return returnZero(rdram, ctx, runtime);
            back = GPR_U32(ctx, 31);
            wait = false;
            return call(0x29C190u, kPads); // forgets what was held before
        }
        if (wait)
        {
            wait = false;
            return call(0x129468u, 0u);
        }
        // X, Circle or Start on any of eight controllers skips the rest, but not in the first 11 pictures, as on the PS2.
        uint32_t pressed = 0u;
        for (uint32_t pad = 0u; pad < 8u; ++pad)
            pressed |= *reinterpret_cast<uint16_t *>(rdram + kPads + 0x80u + 0x84u * pad);
        if (!MoviePlayer::Playing() || ((pressed & 0x860u) != 0u && MoviePlayer::Seen() >= 11u))
        {
            std::cerr << "[hsgf] movie over after " << MoviePlayer::Seen() << " pictures" << std::endl;
            MoviePlayer::Stop();
            SET_GPR_U32(ctx, 31, back);
            back = 0u;
            return returnZero(rdram, ctx, runtime);
        }
        wait = true;
        call(0x29D890u, kPads);
    }

    // Scripted controller for unattended tests. HSGF_PAD is a list of
    // "frame:buttons" pairs, for example "300:0040,360:4000"; each press lasts
    // four frames. Buttons are the PS2 bits: 0008 start, 0010 up, 0020 right,
    // 0040 down, 0080 left, 1000 triangle, 2000 circle, 4000 cross, 8000 square.
    // HSGF_PADFILE names a file to press buttons while the game runs: write the
    // bits into it ("4000"), and the game empties it when it takes the press.
    // "fast" stops running vertex programs, so 3D models vanish but menus go
    // by quickly; "draw" brings them back. "interpret" runs them with the
    // interpreter and "convert" as C++ again, to compare the two. "high" and
    // "normal" set the picture size. "auto" hands every golfer to the
    // game's own computer player, to play whole holes unattended; give it before a turn starts. "hand" stops that.
    bool skipModels = false;
    bool interpretModels = false;
    bool computerPlays = false;
    bool hardPress = false; // the present press has full pressure
    uint32_t hardUntil = 0u;
    uint32_t frames = 0u;
    PS2Runtime::RecompiledFunction padRead = nullptr;

    uint16_t scriptedButtons()
    {
        static const std::vector<std::pair<uint32_t, uint16_t>> presses = []
        {
            std::vector<std::pair<uint32_t, uint16_t>> list;
            const char *at = std::getenv("HSGF_PAD");
            while (at && *at)
            {
                char *end = nullptr;
                const uint32_t frame = std::strtoul(at, &end, 10);
                if (*end != ':')
                    break;
                list.emplace_back(frame, static_cast<uint16_t>(std::strtoul(end + 1, &end, 16)));
                at = *end == ',' ? end + 1 : nullptr;
            }
            return list;
        }();
        uint16_t buttons = 0u;
        for (const auto &[frame, bits] : presses)
            if (frames >= frame && frames < frame + 4u)
                buttons |= bits;
        return buttons;
    }

    uint16_t fileButtons()
    {
        static const char *path = std::getenv("HSGF_PADFILE");
        static uint32_t until = 0u;
        static uint16_t bits = 0u;
        static std::mutex lock;
        static std::string waiting; // read from the file, not yet used by the game
        static const bool started = []
        {
            // On a thread of its own: opening a file now and then takes 0.1 s or more on Windows,
            // and the game (and with it the sound) would stand still for that long.
            if (path)
                std::thread([]
                {
                    for (;; std::this_thread::sleep_for(std::chrono::milliseconds(30)))
                    {
                        {
                            std::lock_guard<std::mutex> hold(lock);
                            if (!waiting.empty())
                                continue;
                        }
                        std::string text;
                        std::ifstream(path) >> text;
                        if (text.empty())
                            continue;
                        std::ofstream(path, std::ios::trunc);
                        std::lock_guard<std::mutex> hold(lock);
                        waiting = text;
                    }
                }).detach();
            return true;
        }();
        if (path && started && frames >= until + 2u) // released for two frames between presses
        {
            std::string text;
            {
                std::lock_guard<std::mutex> hold(lock);
                text.swap(waiting);
            }
            if (text == "auto" || text == "hand")
            {
                computerPlays = text == "auto";
                std::cerr << "\n[hsgf] frame " << frames << " " << text << std::endl;
            }
            else if (text == "high" || text == "normal")
                setGsHighPicture(text == "high");
            else if (text == "wide" || text == "narrow")
                setGsWidescreen(text == "wide");
            else if (text == "fast" || text == "draw" || text == "interpret" || text == "convert")
            {
                (text == "fast" || text == "draw" ? skipModels : interpretModels) = text == "fast" || text == "interpret";
                std::cerr << "\n[hsgf] frame " << frames << " " << text << std::endl;
            }
            else if (!text.empty())
            {
                const unsigned long value = std::strtoul(text.c_str(), nullptr, 16);
                bits = static_cast<uint16_t>(value);
                hardPress = value > 0xFFFFu;
                hardUntil = until = frames + 4u;
            }
        }
        return frames < until ? bits : 0u;
    }

    // scePadRead(port, slot, data): the button bits are 0 when pressed.
    void readPad(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t port = GPR_U32(ctx, 4);
        uint8_t *data = rdram + (GPR_U32(ctx, 6) & 0x1FFFFFFu);
        padRead(rdram, ctx, runtime);
        const uint16_t buttons = port == 0u ? scriptedButtons() | fileButtons() : 0u;
        data[2] &= static_cast<uint8_t>(~buttons);
        data[3] &= static_cast<uint8_t>(~(buttons >> 8));
        // "14000" presses with full pressure. The shot code ignores a press without any,
        // so "4000" passes screens at the tee without starting a swing. Reply bytes 8 to 19:
        // right, left, up, down, triangle, circle, cross, square, L1, R1, L2, R2.
        constexpr uint16_t order[12] = {0x20, 0x80, 0x10, 0x40, 0x1000, 0x2000, 0x4000, 0x8000, 0x400, 0x800, 0x100, 0x200};
        for (int i = 0; port == 0u && hardPress && frames < hardUntil && data[1] == 0x79u && i < 12; ++i)
            if (buttons & order[i])
                data[8 + i] = 0xFFu;
    }

    // HSGF_VUDUMP names a folder: every vertex program image goes there as
    // <hash>.bin, and calls.bin collects sample calls (registers and data) to
    // test the converted programs with. counts.txt says how often each ran.
    struct VuCall
    {
        uint64_t hash;
        uint32_t start, top, itop, resumed;
        VU1State state;
    };

    void recordVuCall(PS2Runtime &runtime, uint32_t start, uint32_t top, uint32_t itop, bool resumed)
    {
        static const char *folder = std::getenv("HSGF_VUDUMP");
        if (!folder)
            return;
        static uint64_t generation = ~0ull, hash = 0u;
        static std::map<std::pair<uint64_t, uint32_t>, uint32_t> counts;
        static uint32_t total = 0u;
        PS2Memory &memory = runtime.memory();
        const std::string base = std::string(folder) + "/";
        if (generation != memory.getVU1CodeGeneration())
        {
            generation = memory.getVU1CodeGeneration();
            hash = 0xCBF29CE484222325ull;
            for (uint32_t at = 0u; at < PS2_VU1_CODE_SIZE; at += 8u)
            {
                uint64_t word;
                std::memcpy(&word, memory.getVU1Code() + at, 8u);
                hash = (hash ^ word) * 0x100000001B3ull;
            }
            char name[24];
            std::snprintf(name, sizeof name, "%016llx.bin", static_cast<unsigned long long>(hash));
            std::ofstream(base + name, std::ios::binary)
                .write(reinterpret_cast<const char *>(memory.getVU1Code()), PS2_VU1_CODE_SIZE);
        }
        const uint32_t count = ++counts[{hash, resumed ? start | 0x80000000u : start}];
        if (count <= 20u || (count < 20000u && count % 97u == 0u))
        {
            const VuCall call{hash, start, top, itop, resumed, runtime.vu1().state()};
            std::ofstream file(base + "calls.bin", std::ios::binary | std::ios::app);
            file.write(reinterpret_cast<const char *>(&call), sizeof call);
            file.write(reinterpret_cast<const char *>(memory.getVU1Data()), PS2_VU1_DATA_SIZE);
        }
        if (++total % 5000u == 0u)
        {
            std::ofstream file(base + "counts.txt");
            for (const auto &[key, n] : counts)
                file << std::hex << key.first << ' ' << key.second << std::dec << ' ' << n << '\n';
        }
    }

    // Runs the vertex program at state().pc as C++ when there is a converted
    // version (tools/recomp/vu_convert.py), else hands over to the interpreter.
    void runVertexProgram(PS2Runtime &runtime, uint32_t start, uint32_t top, uint32_t itop)
    {
        constexpr uint32_t kMaxCycles = 65536u;
        PS2Memory &memory = runtime.memory();
        VU1State &state = runtime.vu1().state();
        if (!interpretModels && runConvertedVu != nullptr)
        {
            static const vu::Sink sink = [&memory](const uint8_t *packet, uint32_t size)
            { memory.submitGifPacket(GifPathId::Path1, packet, size); };
            state.pc = start;
            state.top = top;
            state.itop = itop;
            if (runConvertedVu(memory.getVU1Code(), memory.getVU1CodeGeneration(), state, memory.getVU1Data(), sink,
                               kMaxCycles))
                return;
            static std::set<uint32_t> reported;
            if (reported.insert(state.pc).second)
                std::cerr << "[HSGF] vertex program at 0x" << std::hex << start << " left to the interpreter at 0x"
                          << state.pc << std::dec << std::endl;
            start = state.pc;
        }
        runtime.vu1().execute(memory.getVU1Code(), PS2_VU1_CODE_SIZE, memory.getVU1Data(), PS2_VU1_DATA_SIZE,
                              runtime.gs(), &memory, start, top, itop, kMaxCycles);
    }

    // The game also starts small programs on VU0, thousands of times a frame.
    // HSGF_VUCHECK=1 runs both versions of each, reports differences, and goes
    // on with the interpreter's result.
    bool runMathProgram(PS2Runtime &runtime, VU1State &state)
    {
        constexpr uint32_t kMaxCycles = 4096u;
        static const bool check = std::getenv("HSGF_VUCHECK") != nullptr;
        PS2Memory &memory = runtime.memory();
        const VU1State before = state;
        const bool ran = runConvertedVu0 != nullptr &&
                         runConvertedVu0(memory.getVU0Code(), memory.getVU0CodeGeneration(), state, kMaxCycles);
        if (ran && !check)
            return true;
        const VU1State converted = state;
        state = before;
        if (!check)
            return false;

        static std::map<uint32_t, std::array<uint64_t, 3>> counts; // calls, handled, different
        static uint64_t total = 0u;
        auto &count = counts[before.pc];
        ++count[0];
        if (ran)
        {
            VU1Interpreter &vu0 = runtime.vu0();
            vu0.reset();
            vu0.state() = before;
            vu0.execute(memory.getVU0Code(), PS2_VU0_CODE_SIZE, memory.getVU0Data(), PS2_VU0_DATA_SIZE, runtime.gs(),
                        &memory, before.pc, 0u, before.itop, kMaxCycles);
            state = vu0.state();
            ++count[1];
            std::string where;
            for (uint32_t r = 0u; r < 33u; ++r)
            {
                const float *a = r < 32u ? state.vf[r] : state.acc, *b = r < 32u ? converted.vf[r] : converted.acc;
                if (std::memcmp(a, b, 16u) != 0)
                    where += (r < 32u ? " vf" + std::to_string(r) : std::string(" acc"));
            }
            for (uint32_t r = 1u; r < 16u; ++r)
                if (static_cast<int16_t>(state.vi[r]) != static_cast<int16_t>(converted.vi[r]))
                    where += " vi" + std::to_string(r);
            if (std::memcmp(&state.q, &converted.q, 4u) != 0)
                where += " q";
            if (state.r != converted.r)
                where += " r";
            if (!where.empty() && ++count[2] <= 5u)
                std::cerr << "[HSGF] VU0 program 0x" << std::hex << before.pc << std::dec << " differs:" << where << std::endl;
        }
        if (++total % 200000u == 0u)
            for (const auto &[pc, n] : counts)
                std::cerr << "[HSGF] VU0 program 0x" << std::hex << pc << std::dec << ": " << n[0] << " calls, " << n[1]
                          << " converted, " << n[2] << " different" << std::endl;
        return ran;
    }

    // The runtime's own vertex program callbacks, but running the converted
    // programs, with the "fast" switch added.
    void addVertexPrograms(PS2Runtime &runtime)
    {
        PS2Memory &memory = runtime.memory();
        g_vu0Program = [&runtime](VU1State &state) { return runMathProgram(runtime, state); };
        memory.setVu1MscalCallback([&runtime, &memory](uint32_t start, uint32_t top, uint32_t itop) {
            if (skipModels)
                return;
            recordVuCall(runtime, start, top, itop, false);
            runVertexProgram(runtime, start, top, itop);
        });
        memory.setVu1MscntCallback([&runtime, &memory](uint32_t top, uint32_t itop) {
            if (skipModels)
                return;
            recordVuCall(runtime, runtime.vu1().state().pc, top, itop, true);
            runVertexProgram(runtime, runtime.vu1().state().pc, top, itop); // a finished program goes on after its end
        });
    }

    // Works even when the game is stuck: create "<HSGF_PADFILE>.dump" to list
    // the game's threads in the log and write its memory to "<HSGF_PADFILE>.ram".
    void watchForDump(PS2Runtime &runtime)
    {
        const std::string name = std::getenv("HSGF_PADFILE");
        std::thread([&runtime, name] {
            for (;; std::this_thread::sleep_for(std::chrono::milliseconds(300)))
            {
                if (std::remove((name + ".dump").c_str()) != 0)
                    continue;
                for (const EeThreadSnapshot &t : runtime.eeScheduler().snapshot().threads)
                    std::cerr << "\n[hsgf] thread " << t.id << std::hex << " entry " << t.entry << " pc " << t.pc << " ra "
                              << t.ra << " sp " << t.sp << std::dec << " priority " << t.currentPriority << " status "
                              << static_cast<int>(t.status) << " wait " << static_cast<int>(t.waitReason) << " on "
                              << t.waitId << std::endl;
                std::ofstream(name + ".ram", std::ios::binary)
                    .write(reinterpret_cast<const char *>(runtime.memory().getRDRAM()), 32 << 20);
            }
        }).detach();
    }

    PS2Runtime::RecompiledFunction gameFrame = nullptr;

    // The caller compares the seven bytes before the marker and edits the
    // costume digit following it. Never cross the name or guest RAM boundary.
    char *galleryMarker(uint8_t *ram, uint32_t address, size_t limit)
    {
        constexpr size_t ramSize = 0x2000000u;
        const size_t offset = address & (ramSize - 1u);
        char *start = reinterpret_cast<char *>(ram + offset);
        const size_t available = std::min(limit, ramSize - offset);
        const char *end = static_cast<const char *>(std::memchr(start, 0, available));
        if (!end)
            return nullptr;
        const std::string_view name(start, end - start);
        const size_t pos = name.find("-f0-");
        if (pos == std::string_view::npos || pos < 7u || name.size() - pos < 5u)
            return nullptr;
        return start + pos;
    }

    // Each gallery file lists about 45 spectators but holds the pictures of ten.
    // The game finds the ten again from a random seed that depends on how the
    // PS2 rounds a division, and a wrong pick makes it run out of memory and
    // quit (docs/analysis/pcsx2-round-start-crash.md). Its loop skips type 4,
    // so mark every spectator the open file does not hold as type 4.
    void chooseSpectatorsInFile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        constexpr uint32_t kArchive = 0x4FB7F0u; // entry count at +4, names at +0x20
        const auto word = [&](uint32_t a) { return *reinterpret_cast<uint32_t *>(rdram + (a & 0x1FFFFFCu)); };
        const auto text = [&](uint32_t a) { return reinterpret_cast<char *>(rdram + (a & 0x1FFFFFFu)); };
        const uint32_t object = GPR_U32(ctx, 4), kind = GPR_U32(ctx, 5) & 0xFFu, count = GPR_U32(ctx, 6);
        if (kind == 0x15u)
        {
            std::vector<std::string> inFile; // "gall006" out of "...gall006-f0-2.bmp"
            const uint32_t entries = std::min(word(kArchive + 4u), 1000u);
            uint32_t name = kArchive + 0x20u; // length, hash, text, zero
            for (uint32_t i = 0u; i < entries; ++i, name += static_cast<uint8_t>(*text(name)) + 3u)
                if (const char *at = galleryMarker(rdram, name + 2u, rdram[name] + 1u))
                    inFile.emplace_back(at - 7, 7u);
            std::vector<char *> missing;
            uint32_t present = 0u;
            const uint32_t list = word(object + 0x5Cu + kind * 16u);
            for (uint32_t i = 0u; i < std::min(count, 1000u); ++i)
            {
                char *type = galleryMarker(rdram, word(list + i * 4u), 256u);
                if (type && std::find(inFile.begin(), inFile.end(), std::string(type - 7, 7u)) == inFile.end())
                    missing.push_back(type + 4);
                else if (type && type[4] != '4')
                    ++present;
            }
            std::cerr << "\n[hsgf] gallery: " << count << " listed, " << present << " in the file" << std::endl;
            if (present >= std::min(count, word(0x687198u))) // or the loop would never end
                for (char *type : missing)
                    *type = '4';
        }
        chooseSpectators(rdram, ctx, runtime);
    }

    // Progress log: the per-frame function, the loaded file and the menu screen.
    // What the AI line of the game's developer menu does (0x5881D0), before every shot: the game clears
    // the mark after each one (0x588250). The shot search follows by itself when the next shot is set up.
    void letComputerPlay(uint8_t *rdram)
    {
        const auto word = [&](uint32_t a) -> uint32_t & { return *reinterpret_cast<uint32_t *>(rdram + (a & 0x1FFFFFCu)); };
        const auto pointer = [](uint32_t p) { return p >= 0x100000u && p < 0x2000000u; };
        if (word(0x53CD84u) != 4u || !pointer(word(0x6CDCD0u)))
            return;
        // All golfers at once: marked only when a turn has begun, a golfer hits before a shot was worked out for them,
        // with whatever is in memory as the power, and the flight never ends.
        const uint32_t list = word(word(0x6CDCD0u) + 0x40u);
        bool marked = false;
        for (uint32_t i = 0; pointer(list) && pointer(word(list + 8u)) && i < std::min(word(list + 4u), 4u); ++i)
        {
            const uint32_t player = word(word(list + 8u) + 4u * i);
            if (!pointer(player) || (word(player + 0x110Cu) & 1u))
                continue;
            rdram[player + 0x1080u] = 0u;
            word(player + 0x110Cu) |= 3u;
            word(player + 0x1084u + 4u * std::min(word(0x6CD7B4u), 17u)) = 3u; // the score to aim for
            marked = true;
        }
        if (!marked)
            return;
        std::cerr << "\n[hsgf] frame " << frames << " computer plays hole " << word(0x6CD7B4u) << std::endl;
    }

    void logFrame(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t last[4] = {~0u, ~0u, ~0u, ~0u};
        const auto word = [&](uint32_t a) { return *reinterpret_cast<uint32_t *>(rdram + (a & 0x1FFFFFCu)); };
        const uint32_t menu = word(0x51BAACu);
        // loaded file, screen to start on, movies queued, menu screen
        const uint32_t now[4] = {word(0x53CD84u), word(0x51BC78u), word(0x2F9790u), menu ? word(menu + 0x74u) : ~0u};
        // Let the boot sequence finish its small synchronous reads first.
        static bool attempted = false;
        if (!attempted && discAhead && (now[3] == 1u || now[3] == 2u || now[0] == 4u))
        {
            attempted = true;
            if (discAhead->start())
                ps2_stubs::setDiscCacheRead([](uint32_t sector, uint8_t *dst, size_t bytes) {
                    return discAhead->read(sector, dst, bytes);
                });
        }
        if (std::memcmp(now, last, sizeof(now)) != 0 || frames % 600u == 0u)
        {
            std::memcpy(last, now, sizeof(now));
            std::cerr << "\n[hsgf] " << std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count() << " frame " << frames << " file " << now[0] << " start " << now[1] << " movie "
                      << static_cast<int>(now[2]) << " menu screen " << static_cast<int>(now[3]);
            if (now[0] == 4u) // GAME.BIN: the wind force of each hole, from the first
                std::cerr << " hole " << word(0x6CD7B4u) << " wind " << static_cast<int>(static_cast<int8_t>(rdram[0x6CDD60u + (word(0x6CD7B4u) & 31u)])) << " " << static_cast<int>(static_cast<int8_t>(rdram[0x6CDD61u + (word(0x6CD7B4u) & 31u)]));
            std::cerr << std::endl;
        }
        ++frames;
        if (computerPlays)
            letComputerPlay(rdram);
        widescreen::beforeStep(rdram, ctx, runtime);
        gameFrame(rdram, ctx, runtime);
    }

    // The processor's cycle counter, as real time. The computer golfer keeps trying shots until 0.9 seconds have
    // passed on it (0x5882E0); the emulated counter follows the work done instead, and the search took minutes.
    void readClock(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        using Cycles = std::chrono::duration<uint64_t, std::ratio<1, 294912000>>;
        static const auto start = std::chrono::steady_clock::now();
        const auto now = std::chrono::steady_clock::now() - start;
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(static_cast<uint32_t>(std::chrono::duration_cast<Cycles>(now).count())));
        ctx->pc = GPR_U32(ctx, 31);
    }

    // The PS2 tells a program its own path in argv[0]. overlay_load (0x1002a0)
    // reads the disc only when that path starts with "cdrom0:\\".
    void bootWithPath(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        constexpr uint32_t kArgv = 0x000FF000u; // below the program, unused
        constexpr uint32_t kPath = kArgv + 16u;
        const uint32_t argv[2] = {kPath, 0u};
        std::memcpy(rdram + kArgv, argv, sizeof(argv));
        std::strcpy(reinterpret_cast<char *>(rdram + kPath), "cdrom0:\\SCUS_974.01;1");
        SET_GPR_U32(ctx, 4, 1u);
        SET_GPR_U32(ctx, 5, kArgv);
        // The PS2's main processor rounds toward zero; PCs round to nearest.
        // Every PS2 thread runs on this one, so setting it here is enough.
        std::fesetround(FE_TOWARDZERO);
        hsgf_boot_main_0x100230(rdram, ctx, runtime);
    }

    void apply(PS2Runtime &runtime)
    {
        // Network RPC start-up: waits for a raw SIF command answer the runtime
        // never sends. Only online play uses it.
        runtime.replaceFunction(0x172258u, returnZero);
        runtime.replaceFunction(0x100230u, bootWithPath);
        if (const char *image = std::getenv("HSGF_ISO"))
        {
            PS2Runtime::IoPaths paths = PS2Runtime::getIoPaths();
            paths.cdImage = image;
            PS2Runtime::setIoPaths(paths);
        }
        if (const char *saves = std::getenv("HSGF_SAVES")) // memory card folder instead of mc0
        {
            PS2Runtime::IoPaths paths = PS2Runtime::getIoPaths();
            paths.mcRoot = saves;
            PS2Runtime::setIoPaths(paths);
        }
        runtime.replaceFunction(0x119E68u, searchFile);
        readDisc = runtime.lookupFunction(0x11AAE0u);
        runtime.replaceFunction(0x11AAE0u, readDiscOrFolder);
        // The game's sound runs 60 times a second from this interrupt handler.
        // HSGF_SOUND_CLOCK=game ties it to the game's own speed again.
        if (const char *clock = std::getenv("HSGF_SOUND_CLOCK"); !clock || std::string(clock) != "game")
            runtime.eeScheduler().setHostSoundClock(0x240090u);
        menuCodeAtMoviePlayer = runtime.lookupFunction(0x54D110u);
        runtime.replaceFunction(0x54D110u, playMovie);
        padRead = runtime.lookupFunction(0x230938u);
        runtime.replaceFunction(0x230938u, readPad);
        runtime.replaceFunction(0x100810u, readClock);
        gameFrame = runtime.lookupFunction(0x22DC60u);
        runtime.replaceFunction(0x22DC60u, logFrame);
        // Module functions the runtime lacks. Without them the original code
        // waits forever for the loader service.
        runtime.replaceFunction(0x10D040u, loadStartModule);
        runtime.replaceFunction(0x10CC88u, returnMinusOne); // search: not loaded
        runtime.replaceFunction(0x10C9F0u, returnZero);     // stop
        runtime.replaceFunction(0x10CBF8u, returnZero);     // unload
        // Multitap and USB keyboard: nothing connected.
        for (uint32_t address : {0x233730u})
            runtime.replaceFunction(address, returnOne); // init
        for (uint32_t address : {0x233850u, 0x2338c0u, 0x233a10u, 0x233a80u, 0x233af0u,
                                 0x1cdd18u, 0x1cdf10u, 0x1cdfd8u, 0x1ce080u, 0x1ce160u, 0x1ce240u, 0x1ce318u})
            runtime.replaceFunction(address, returnZero);
        // Sony's debug console (sceDeci2*): not there on a retail PS2, and the
        // runtime stops the game when it is called.
        for (uint32_t address : {0x105100u, 0x105148u, 0x105170u, 0x105220u, 0x105258u})
            runtime.replaceFunction(address, returnMinusOne);

        addVertexPrograms(runtime);
        if (std::getenv("HSGF_PADFILE"))
            watchForDump(runtime);

        golfer_page::install(runtime);
        jak_outfit::install(runtime);
        widescreen::install(runtime);
        music::install(runtime);
        options_menu::install(runtime);
        startOverlay = runtime.lookupFunction(0x100A50u);
        runtime.replaceFunction(0x100A50u, swapAndStartOverlay);
        menuTable.assign(&slotOf(kOverlay), g_ps2RecompiledFunctionTable + g_ps2RecompiledFunctionTableSlotCount);
    }
}

PS2_REGISTER_GAME_OVERRIDE("Hot Shots Golf Fore! (USA)", "SCUS_974.01", 0x100008u, 0u, apply)
