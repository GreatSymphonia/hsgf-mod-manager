// Widescreen: a wider view of the course, not a stretched one.
//
// Every 3D view is built by view_build (0x23DED0) from a camera object. view_frustum_build (0x23EBF0) works out
// how far the view reaches at the near plane: near * tan(angle) to the sides, and 0.75 times that up and down.
// The projection, the clip matrix and the planes that leave out what is off the screen all follow from it, so
// reaching 4/3 further to the sides there is enough. The picture keeps its 640 columns and is shown at 16:9.
// The score, the shot bar and the other flat graphics have a camera too, and keep their shape in the same way.
//
// Only the course (GAME.BIN) is wide. The menus are pictures painted for 4:3, so they are shown in that shape.
#pragma once

namespace widescreen
{
    constexpr float kWider = (16.0f / 9.0f) / (4.0f / 3.0f);
    constexpr float kOut = 80.0f * kWider; // the new strip at each side, in columns of the 4:3 picture

    inline PS2Runtime::RecompiledFunction originalFrustum = nullptr;
    inline PS2Runtime::RecompiledFunction originalBuild = nullptr;

    // Cameras as view_build left them. Many are built once and used for the whole hole, so they have to be built
    // again when the shape changes. One that no longer looks the same has been changed or given back: skip it.
    constexpr uint32_t kCameraSize = 0x600u;
    constexpr uint32_t kStack = 0x1F00000u;
    inline std::map<uint32_t, std::array<uint8_t, kCameraSize>> built;

    inline void buildView(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t camera = GPR_U32(ctx, 4) & 0x1FFFFFFu;
        // The leaderboard stands exactly at the far limit of its camera, 1000 units away. With the wider numbers
        // it is rounded to just beyond and was not drawn: move the limit out by a hair.
        float &farLimit = *reinterpret_cast<float *>(rdram + camera + 0x48u);
        const float was = farLimit;
        if (gsWidePicture())
            farLimit = was * 1.00001f;
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        originalBuild(rdram, ctx, runtime);
        farLimit = was;
        if (camera < kStack)
            std::memcpy(built[camera].data(), rdram + camera, kCameraSize);
    }

    // Once per step, before it: change the shape when the setting or the loaded program asks for it.
    inline void beforeStep(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const bool wide = gsWidescreen() && *reinterpret_cast<uint32_t *>(rdram + 0x53CD84u) == 4u; // GAME.BIN
        static bool edges = gsHudAtEdges();
        if (wide == gsWidePicture() && edges == gsHudAtEdges())
            return;
        edges = gsHudAtEdges();
        setGsWidePicture(wide);
        const R5900Context saved = *ctx;
        const auto cameras = built;
        for (const auto &[camera, was] : cameras)
        {
            if (std::memcmp(rdram + camera, was.data(), kCameraSize) != 0)
            {
                built.erase(camera);
                continue;
            }
            SET_GPR_U32(ctx, 4, camera);
            buildView(rdram, ctx, runtime);
            *ctx = saved;
        }
    }

    // view_frustum_build(camera, corners, near, far), with the sides moved out. The 16 corners are of the view
    // and of the larger one that fits the drawing area, at the near and at the far plane.
    inline void buildFrustum(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t camera = GPR_U32(ctx, 4) & 0x1FFFFFFu;
        const auto at = [&](uint32_t offset) -> float & { return *reinterpret_cast<float *>(rdram + camera + offset); };
        const float width = at(0xFCu), height = at(0x100u);

        static const bool log = std::getenv("HSGF_CAMLOG") != nullptr;
        if (log)
        {
            static std::set<std::array<uint32_t, 7>> seen;
            const std::array<uint32_t, 7> key{camera, uint32_t(width), uint32_t(height), uint32_t(at(0x104u)), uint32_t(at(0x108u)), uint32_t(int(at(0xF4u))), GPR_U32(ctx, 31)};
            if (seen.insert(key).second)
                std::fprintf(stderr, "[CAM] %06x size %gx%g centre %g,%g offset %g,%g\n", camera, width, height, at(0x104u), at(0x108u), at(0xF4u), at(0xF8u));
        }
        // Shadows and other pictures that become textures have another size.
        if (!gsWidePicture() || width != 640.0f || height != 224.0f)
        {
            originalFrustum(rdram, ctx, runtime);
            return;
        }

        const float nearPlane = ctx->f[12], farPlane = ctx->f[13];
        const float across = nearPlane * at(0x54u) * kWider, up = 0.75f * (nearPlane * at(0x54u));
        const auto reach = [&](float half, float size, float centre, float offset, float middle, uint32_t view, uint32_t clip)
        {
            const float shift = 2.0f * half * (centre - size / 2.0f) / size;
            const float low = -half - shift, high = half - shift;
            const float start = middle + offset + size / 2.0f;
            at(view) = low;
            at(view + 4u) = high;
            at(clip) = (low + high) / 2.0f + (100.0f - start) / (size / 2.0f) * (high - low) / 2.0f;
            at(clip + 4u) = (low + high) / 2.0f + (3996.0f - start) / (size / 2.0f) * (high - low) / 2.0f;
        };
        // A view with its own middle (the flag, the wind arrow, the ball on its tee) moves in with the flat graphics.
        // With the display at the edges they move out again.
        float middle = at(0x104u);
        if (gsHudAtEdges() && (GPR_U32(ctx, 4) & 0x1FFFFFFu) >= 0x100000u && std::abs(middle - width / 2.0f) > 120.0f)
            middle += std::copysign(kOut, middle - width / 2.0f);
        const float centre = width / 2.0f + (middle - width / 2.0f) / kWider;
        reach(across, width, centre, at(0xF4u), 1728.0f, 0x540u, 0x550u);
        reach(up, height, at(0x108u), at(0xF8u), 1936.0f, 0x548u, 0x558u);

        float *corner = reinterpret_cast<float *>(rdram + (GPR_U32(ctx, 5) & 0x1FFFFFFu));
        for (uint32_t i = 0u; i < 16u; ++i, corner += 4)
        {
            const uint32_t clip = (i & 4u) ? 0x10u : 0u;
            const float z = i < 8u ? nearPlane : farPlane;
            const float x = at(0x540u + clip + (i & 1u) * 4u) / nearPlane * z, y = at(0x548u + clip + (i >> 1u & 1u) * 4u) / nearPlane * z;
            for (uint32_t j = 0u; j < 3u; ++j)
                corner[j] = at(0x220u + j * 4u) * x + at(0x230u + j * 4u) * y + at(0x240u + j * 4u) * z + at(0x250u + j * 4u);
            corner[3] = 0.0f;
        }
        ctx->pc = GPR_U32(ctx, 31);
    }

    inline PS2Runtime::RecompiledFunction originalProfile = nullptr;

    // The line above the shot bar that shows how the ground rises and falls (0x56F0A0, called through 0x56FD80). It has no camera: the object
    // holds 30 points on the screen, in sixteenths of a pixel around 2048.
    inline void drawProfile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (!gsWidePicture())
        {
            originalProfile(rdram, ctx, runtime);
            return;
        }
        const uint32_t object = (GPR_U32(ctx, 4) - 0x40u) & 0x1FFFFFFu; // handed over as a part of the whole
        const auto x = [&](uint32_t i) -> int32_t & { return *reinterpret_cast<int32_t *>(rdram + object + 0x70u + i * 16u); };
        std::array<int32_t, 30> was;
        for (uint32_t i = 0u; i < was.size(); ++i)
        {
            was[i] = x(i);
            x(i) = 2048 * 16 + (was[i] - 2048 * 16) * 3 / 4;
        }
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        originalProfile(rdram, ctx, runtime);
        for (uint32_t i = 0u; i < was.size(); ++i)
            x(i) = was[i];
    }

    inline PS2Runtime::RecompiledFunction originalMessages = nullptr;

    // The message font has no camera either. Its texts wait in a list until 0x271490 draws them and empties it:
    // x, y, depth, width and height of a letter against its normal size, the text.
    inline void drawMessages(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t font = GPR_U32(ctx, 4) & 0x1FFFFFFu;
        const uint32_t end = *reinterpret_cast<uint32_t *>(rdram + font + 0xA910u) & 0x1FFFFFFu;
        if (gsWidePicture())
            for (uint32_t text = font + 0x910u; text + 0x28u <= end; text += 0x28u)
            {
                float *place = reinterpret_cast<float *>(rdram + text);
                place[0] = 2048.0f + (place[0] - 2048.0f) / kWider;
                place[3] /= kWider;
            }
        originalMessages(rdram, ctx, runtime);
    }

    inline PS2Runtime::RecompiledFunction originalSprite = nullptr;

    // Adds one flat picture to a list (0x2DCC30): x, y, width and height at list + 0xE024, for a screen of 640 by 448. One
    // that covers the whole width darkens or colours the screen behind a panel, so it has to reach the new edges.
    inline void addSprite(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        float *place = reinterpret_cast<float *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu) + 0xE024u);
        const float x = place[0], width = place[2];
        const bool whole = gsWidePicture() && x <= 0.5f && x + width >= 639.5f;
        if (whole)
        {
            place[0] = 320.0f + (x - 320.0f) * kWider;
            place[2] = width * kWider;
        }
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        originalSprite(rdram, ctx, runtime);
        if (whole)
        {
            place[0] = x;
            place[2] = width;
        }
    }

    // Some functions ask how many columns of the picture an object covers: size * camera[0x2E0] / distance. The ball
    // is drawn larger when that is too few, a golfer close by turns see-through, small things far away are left out.
    // A column is wider now, so the same object covers 3/4 of the columns. Without the functions below the ball far
    // away was a third too large.

    // These compare the columns with a limit in memory: lower it while they run.
    template <uint32_t Limit>
    struct LowerLimit
    {
        static inline PS2Runtime::RecompiledFunction original = nullptr;
        static void run(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
        {
            float &limit = *reinterpret_cast<float *>(rdram + Limit);
            const float was = limit;
            if (gsWidePicture())
                limit = was / kWider;
            const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
            original(rdram, ctx, runtime);
            limit = was;
        }
    };

    // The ball (0x553350) needs 3 - (angle - 40) / 60 columns, with an angle of at least 40 degrees, a number in
    // memory: raise that until the answer is 3/4 of what it was.
    struct Ball
    {
        static inline PS2Runtime::RecompiledFunction original = nullptr;
        static void run(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
        {
            float &least = *reinterpret_cast<float *>(rdram + 0x687C10u);
            const float was = least;
            if (gsWidePicture())
            {
                const uint32_t ball = GPR_U32(ctx, 4) & 0x1FFFFFFu;
                const uint32_t camera = *reinterpret_cast<uint32_t *>(rdram + ball + 0x2E4u) & 0x1FFFFFFu;
                const float columns = 3.0f - (std::max(*reinterpret_cast<float *>(rdram + camera + 0x40u), was) - 40.0f) / 60.0f;
                least = 40.0f + 60.0f * (3.0f - columns / kWider);
            }
            const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
            original(rdram, ctx, runtime);
            least = was;
        }
    };

    // These compare with a fixed number, and only put things on the list to be drawn: hand them the columns of a
    // 4:3 picture while they run. 0x59AD30 also copies the camera, so its copy is put right afterwards.
    template <uint32_t Function>
    struct CountAsBefore
    {
        static inline PS2Runtime::RecompiledFunction original = nullptr;
        static void run(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
        {
            float &columns = *reinterpret_cast<float *>(rdram + 0x5000E0u + 0x2E0u); // the main camera
            float &copy = *reinterpret_cast<float *>(rdram + 0x6CEC40u + 0x2E0u);
            const float was = columns, wider = was * kWider;
            const bool wide = gsWidePicture();
            if (wide)
                columns = wider;
            const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
            original(rdram, ctx, runtime);
            if (wide && columns == wider)
                columns = was;
            if (wide && Function == 0x59AD30u && copy == wider)
                copy = was;
        }
    };

    // The display moves out to the new edges in whole elements. Each is an object (made by 0x604910) with its type at
    // 0x40 that draws with pens; at the end of its drawing a pen hands over its letters and pictures together with a
    // camera (0x29F390). Elements at a side get a copy of that camera whose centre is further out.
    inline int side = 0; // of the element being drawn: -1 left, 1 right, 0 stays
    inline bool both = false; // it is on the left, but what it puts right of the middle belongs to the right
    inline int sideOf(uint32_t type)
    {
        switch (type)
        {
        case 16u: // hole, par and length
        case 17u: // golfer, score and stroke
        case 18u: // distance left and club
        case 31u: // the box with the longest putt or the chance of a score
        case 33u: // buttons: Skip, Replay, Next
            return -1;
        case 8u: // longest drive and nearest pin, written below the wind
        case 19u: // wind
        case 20u: // lie and spin around the ball
            return 1;
        default: // the shot bar, messages, and marks on the course
            return 0;
        }
    }

    // Memory below the program that the game leaves alone, see golfer_page.h
    constexpr uint32_t kCopies = 0xF0000u, kMostCopies = 8u;
    struct Copy { uint32_t camera = 0u; int side = 0; std::array<uint8_t, kCameraSize> from; };
    inline std::array<Copy, kMostCopies> copies;

    inline uint32_t movedCamera(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t camera)
    {
        uint32_t i = 0u;
        while (i < kMostCopies && copies[i].camera != 0u && (copies[i].camera != camera || copies[i].side != side))
            ++i;
        if (i == kMostCopies)
        {
            copies = {}; // cameras of earlier holes
            i = 0u;
        }
        Copy &copy = copies[i];
        const uint32_t place = kCopies + i * kCameraSize;
        if (copy.camera == 0u || std::memcmp(copy.from.data(), rdram + camera, kCameraSize) != 0)
        {
            copy.camera = camera;
            copy.side = side;
            std::memcpy(copy.from.data(), rdram + camera, kCameraSize);
            std::memcpy(rdram + place, rdram + camera, kCameraSize);
            *reinterpret_cast<float *>(rdram + place + 0x104u) += kOut * static_cast<float>(side);
            const R5900Context saved = *ctx;
            SET_GPR_U32(ctx, 4, place);
            buildView(rdram, ctx, runtime);
            built.erase(place);
            *ctx = saved;
        }
        return place;
    }

    inline PS2Runtime::RecompiledFunction originalPen = nullptr;
    inline void finishPen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        uint32_t &camera = *reinterpret_cast<uint32_t *>(rdram + (GPR_U32(ctx, 4) & 0x1FFFFFFu) + 0x18u);
        // 0 and 0x5000E0 are the camera of the course: marks that belong to a place there
        if (side == 0 || camera == 0u || (camera & 0x1FFFFFFu) == 0x5000E0u)
        {
            originalPen(rdram, ctx, runtime);
            return;
        }
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        const uint32_t was = camera;
        camera = movedCamera(rdram, ctx, runtime, was & 0x1FFFFFFu);
        originalPen(rdram, ctx, runtime);
        camera = was;
    }

    // Puts the pen at a place, in columns and lines from the middle (0x29F6F0). The golfer's element also writes the
    // rank, below the wind, with the pen it uses for the score.
    inline PS2Runtime::RecompiledFunction originalPlace = nullptr;
    inline void placePen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (both && ctx->f[12] > 0.0f)
            ctx->f[12] += 2.0f * kOut;
        originalPlace(rdram, ctx, runtime);
    }

    inline std::map<uint32_t, PS2Runtime::RecompiledFunction> hudDraws;
    inline void drawElement(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const auto draw = hudDraws.at(ctx->pc);
        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        const uint32_t type = rdram[(GPR_U32(ctx, 4) & 0x1FFFFFFu) + 0x40u];
        side = gsWidePicture() && gsHudAtEdges() ? sideOf(type) : 0;
        both = side != 0 && type == 17u;
        draw(rdram, ctx, runtime);
        side = 0;
        both = false;
    }

    inline void install(PS2Runtime &runtime)
    {
        originalFrustum = runtime.lookupFunction(0x23EBF0u);
        runtime.replaceFunction(0x23EBF0u, buildFrustum);
        originalBuild = runtime.lookupFunction(0x23DED0u);
        runtime.replaceFunction(0x23DED0u, buildView);
        originalMessages = runtime.lookupFunction(0x271490u);
        runtime.replaceFunction(0x271490u, drawMessages);
        originalSprite = runtime.lookupFunction(0x2DCC30u);
        runtime.replaceFunction(0x2DCC30u, addSprite);
        originalPlace = runtime.lookupFunction(0x29F6F0u);
        runtime.replaceFunction(0x29F6F0u, placePen);
        originalPen = runtime.lookupFunction(0x29F390u);
        runtime.replaceFunction(0x29F390u, finishPen);
        CountAsBefore<0x269C90u>::original = runtime.lookupFunction(0x269C90u);
        runtime.replaceFunction(0x269C90u, CountAsBefore<0x269C90u>::run); // whether a figure is close by
    }

    // GAME.BIN is in memory: its functions can be replaced now. slotOf gives the place of a function in the table.
    template <typename Slots>
    void installInGame(Slots slotOf)
    {
        const auto hook = [&](uint32_t address, PS2Runtime::RecompiledFunction &was, PS2Runtime::RecompiledFunction now) {
            was = slotOf(address);
            slotOf(address) = now;
        };
        hook(0x56FD80u, originalProfile, drawProfile);
        for (uint32_t address : {0x625560u, 0x624b40u, 0x624580u, 0x624310u, 0x622d70u, 0x6223b0u, 0x621710u, 0x620fe0u, 0x6203b0u, 0x620240u, 0x61fe20u, 0x61ecf0u, 0x61e280u, 0x61d880u, 0x61cf00u, 0x61bdd0u, 0x61af00u, 0x619430u, 0x618c40u, 0x617ea0u, 0x613c80u, 0x613230u, 0x612ad0u, 0x612940u, 0x6118a0u, 0x610760u, 0x60ebf0u, 0x60d260u, 0x60c530u, 0x60b3b0u, 0x60aa60u, 0x608fd0u, 0x607d00u, 0x607360u, 0x606ca0u, 0x6067c0u, 0x626940u}) // the elements
        {
            hudDraws[address] = slotOf(address);
            slotOf(address) = drawElement;
        }
        hook(0x553350u, Ball::original, Ball::run);
        hook(0x5DB8C0u, LowerLimit<0x6CF320u>::original, LowerLimit<0x6CF320u>::run);
        hook(0x65CDF0u, LowerLimit<0x6BB034u>::original, LowerLimit<0x6BB034u>::run);
        hook(0x581500u, CountAsBefore<0x581500u>::original, CountAsBefore<0x581500u>::run); // golfer
        hook(0x59AD30u, CountAsBefore<0x59AD30u>::original, CountAsBefore<0x59AD30u>::run); // scenery
        hook(0x575660u, CountAsBefore<0x575660u>::original, CountAsBefore<0x575660u>::run);
    }
}
