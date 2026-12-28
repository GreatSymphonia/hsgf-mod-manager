// Copy another golfer's victory pose in a replay, as in the Japanese game.
//
// Press Square after holing out for a replay, then hold a stick all the way as the ball
// drops. Each stick has twelve golfers, like a clock face. The golfer playing must have
// a loyalty of 5 or more, the other golfer must be owned, and the two have to match: the
// USA version still has the field for the borrowed golfer, but lost the code that fills it.
// Without a stick, a replay started with Square picks a golfer at random.
//
// See docs/analysis/functions/replay-poses.md.
#pragma once

namespace replay_poses
{
    using golfer_page::bytes;
    using golfer_page::word;

    constexpr uint32_t kChoosePose = 0x57D890u, kStopVoice = 0x57AA20u; // GAME.BIN; the first calls the second once pose and variant are known
    // A player
    constexpr uint32_t kComputer = 0x110Cu, kGolfer = 0x1110u, kOutfit = 0x1114u, kLastShown = 0x1144u, kBorrowed = 0x1148u, kTimesShown = 0x114Cu;
    constexpr uint32_t kReplayRuns = 0x6CD960u, kReplayByItself = 0x6CD978u;
    constexpr uint32_t kLoyalty = 0x51C050u, kLoyaltyStep = 0x2E41D0u, kSave = 0x51BED0u, kOwned = 0x2E57A0u;
    constexpr uint32_t kReadStick = 0x29E3E0u, kRandom = 0x121BC0u;
    constexpr uint32_t kFirstPose = 20u, kPoses = 6u, kGolfers = 24u, kSizes = 2u, kVariants = 3u;

    // Which golfers' poses fit, from the Japanese game: one bit per golfer to copy, three bytes for each
    // [outfit 4 and up][pose][variant][golfer playing].
    constexpr char kFits[] =
        "0100001164f584100953f7d71360f51364f55bf7d78410095bf7d75bf7d70000005b71d71374f500200001e4a40164245bf7d65bf7d70000041364f55bf7c70000201364b501e424"
        "0100001164f584100953f7d71360f51364f55bf7d70410095bf7d75bf5d70160a45b71d71364f501c4a401a4a40164a45bf7d65bf7d500a4001364f55bf7d701e0241364f5000000"
        "01e4a41364f58410095bf7d70360f51364f55bf7d70410095bf6d75bf7d70000005b79d71364f501e4a401e4a40164245bf7d65bf7d70180a41364fd5bf7c701a0a41364f501e424"
        "00e0a41360f50410005bf7d70364f51364f55bf5d70410095bf7d75bf5d701e0a41b71d71364f500c42401a0a40164a45bf7d75bf5d501e4a01364fd5bf7c700002013643501e424"
        "00e0a41160f500100053f7d70364f51364f55bf5d70410095bf6d75bf7d701e4a41b71d71364f500a48401a0a40164a45bf7d75bf5d701a4a41364f55bf7d701e48413647501e4a4"
        "00e0a41360f50010005bf7d70364f53364f55bf5d70410095bf6d75bf5d701e4a41b79d71364f501e40401a0a40164a45bf7d65bf5d501a4a01364f55bf7d701e4a4136435000000"
        "01e4a41164f584000813f7d70364f51364f55bf5d78410091bf7d71bf7d700e0a41b71d71364b501e4a401a4a40164a41bf7d61bf5d501e4a01364f51bf7c701e4841364b501e4a4"
        "01e4a41364f584000813f7d70364f51364f51bf5d70410091bf7d71bf5d700e0a41b71d71364b501c4a401e4a401e4a41bf7d61bf5d501e4a01364fd1bf7c70000001364f501e424"
        "0100001164f58000081bf7d70364f51364f55bf5d70410091bf7d71bf5d700e0a41b79d71364b500000001a4a401e4a41bf7d71bf5d501e4a41364f51bf7d70000001364b501e424"
        "00e4a41164f580100913f7d70364f53364f55af7d70410091bf6d71bf5d701e4a41a73971364f501c4a401e4a401e4a41bf7d61bf7d501e4a41364f51bf7c701e4841364b401e424"
        "00e4a41364f58010091bf7d70364f51364f55af7d78410091bf7d71bf7d70004001a73971364f50000000040000080001bf7d61bf7d70000001364f51bf7d701e4841364f5000000"
        "00e4a41364f58010091bf7d71364f53364f55af7d70410091bf7d71bf7d701e4a41a7b971364f501c4a401e4a401e4a41bf7d71bf7d501e4a41364f51bf7c70000001364b401e4a4"
        "01e4a41164f504100153f7d70364f51364f51bf6d70410095bf7d75bf7d701e4a41b78d71364f501a42001a4a40164a45bf7d75bf6d501e4a41364f55bf7c70184a413643501e424"
        "00e4a41364f500100153f7d71364f53364f51bf6d70410095bf7d75bf7d701e0a41b78d71364f501a08400000001e4a45bf7d75bf6d501e4a01364f55bf7c701a48413643501e4a4"
        "0100001164f504100153f7d71364f51364f55bf6d78410095bf7d75bf7d70000001b70d71374f501e00001a4a40080005bf7d65bf6d701e4a41364fd5bf7d701c0a413647501e4a4"
        "00e4a41164f580100953f7d70364f51364f51bf7d70410095bf6d75bf7d701e0a45b77d71364f500200001a4a40000005bf7d75bf7d50000041364f55bf7c701e4841364b5000080"
        "00e4a41364f580100953f7d70364f53364f51bf7d70410095bf7d75bf7d701e0a45b77d71374f501c4a401e4a40164a45bf7d65bf7d501e4a01364fd5bf7c701e4a41364b5000080"
        "01e4a41164f58410095bf7d70364f53364f55bf7d70410095bf6d75bf7d701e0a45b7fd71364f501e4a401e4a40080005bf7d65bf7d501e4a41364fd5bf7c70000201364f501e424"
        "0100001164f58410095bf7d70364f51364f51bf7d70410095bf7d75bf7d70004005b71d71364f500200001e4a401e4245bf7d55bf7d70000001364fd5bf7c70000201364b501e4a4"
        "0100001164f580100953f7d70364f53364f51bf7d70410095bf7d75bf5d70160a45b79d71364f501e4a401a4a401e4a45bf7d45bf7d500e4a01364f55bf7d700a4a41364b5000000"
        "01e4a41364f584100953f7d70364f53364f51bf7d70410095bf7d75bf7d70004005b79d71364f501c4a401a4a401e4245bf7d45bf7d501e0a01364f55bf7d701e4841364f501e424"
        "01e0a41360f584100053f7d71360f53364f55bf5d70410095bf7d75bf5d701e0a41b71d71364f500200001a0a40164a45bf7d65bf5d501e4a01364fd5bf7c700002013643501e424"
        "00e0a41360f580100053f7d70360f53364f55bf5d78410095bf7d75bf7d701e4a41b79d71364f50184a401a0a401e4a45bf7d65bf5d501e4a01364fd5bf7d700c0a013647501e4a4"
        "00e0a41160f584100053f7d70360f51364f51bf5d70410095bf6d75bf5d701e4a41b79d71364f500c48401a0a401e4a45bf7d65bf5d501e4a01364f55bf7c701a484136475000000"
        "01e4a41164f58000081bf7d70364f51364f51bf5d70410091bf6d71bf7d700e4a41b79d71364b501e4a401e4a401e4a41bf7d71bf5d501e4a01364f51bf7d701e4a41364b501e424"
        "01e4a41164f58400081bf7d71364f51364f51bf5d70410091bf6d71bf5d700e4a41b79d71364b501c4a401e4a40164a41bf7d61bf5d501e4a01364fd1bf7c70000201364b501e424"
        "0000001364f58000081bf7d70364f51364f51bf5d78410091bf6d71bf7d700e4a41b79d71374b500000001a4a401e4a41bf7d61bf5d501e4a01364fd1bf7d70000201364b501e4a4"
        "01e4a41364f58410091bf7d71364f51364f51af7d70410091bf7d71bf7d701e0a41a73971364f501c4a401a4a40164a41bf7d61bf7d501e4a01364fd1bf7d701e4a41364b401e4a4"
        "00e4a41364f584100913f7d70364f51364f55af7d78410091bf7d71bf5d70000001a7b971364f50000000000000080001bf7d61bf7d70000001364f51bf7d701e4841364f5000000"
        "01e4a41364f580100913f7d71364f51364f51af7d70410091bf7d71bf5d701e0a41a7b971364f501e4a401a4a401e4a41bf7d61bf7d501e4a41364fd1bf7c70000001364f401e424"
        "00e4a41164f50010015bf7d70364f51364f55bf6d70410095bf7d75bf7d701e4a41b70d71374f500000001e4a401e4a45bf7d65bf6d501e4a01364fd5bf7d700000013647501e424"
        "00e4a41164f500100153f7d70364f51364f51bf6d70410095bf6d75bf7d701e4a41b70d71364f50184840040000164a45bf7d65bf6d501e4a01364f55bf7d701e4a413643501e424"
        "0000001364f50010015bf7d70364f53364f51bf6d78410095bf7d75bf7d70004001b70d71374f501a08401a4a40000005bf7d65bf6d501e4a01364f55bf7c701a48413643501e4a4"
        "01e4a41164f58010095bf7d71364f51364f55bf7d70410095bf6d75bf5d701e4a45b77d71364f500200001a4a40080005bf7d75bf7d50000001364fd5bf7d701e4841364f5000000"
        "00e4a41164f58010095bf7d70364f53364f55bf7d78410095bf7d75bf7d701e0a45b77d71364f501e4a401a4a401e4a45bf7d65bf7d701e4a01364fd5bf7c701e4a41364b5000000"
        "00e4a41164f580100953f7d71364f53364f55bf7d70410095bf6d75bf5d701e4a45b7fd71364f501e4a401e4a40000005bf7d75bf7d501e4a41364fd5bf7c70000201364b501e424";
    static_assert(sizeof(kFits) == 1u + 2u * 3u * kSizes * kPoses * kVariants * kGolfers);

    PS2Runtime::RecompiledFunction choosePose, stopVoice;
    uint32_t player = 0u, borrowed = 0u; // of the choice under way: the player, and where the caller wants the golfer

    bool fits(uint32_t own, uint32_t outfit, uint32_t pose, uint32_t variant, uint32_t other)
    {
        if (pose - kFirstPose >= kPoses || own >= kGolfers || outfit >= 4u * kSizes || variant >= kVariants)
            return false;
        if (own == other)
            return true;
        const uint32_t at = 3u * ((((outfit / 4u) * kPoses + pose - kFirstPose) * kVariants + variant) * kGolfers + own) + other / 8u;
        const auto digit = [](char c) { return static_cast<uint32_t>(c <= '9' ? c - '0' : c - 'a' + 10); };
        return ((digit(kFits[2u * at]) << 4 | digit(kFits[2u * at + 1u])) >> (other % 8u)) & 1u;
    }

    // The golfer on the clock face a stick points at, or -1. x: right, y: down.
    int golferAt(float x, float y, bool rightStick)
    {
        if (x * x + y * y < 0.9f)
            return -1;
        const int degrees = static_cast<int>(std::atan2(x, y) * 57.29578f + 195.0f) % 360;
        return degrees / 30 + (rightStick ? 12 : 0);
    }

    void onChoosePose(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        player = GPR_U32(ctx, 4);
        borrowed = GPR_U32(ctx, 7);
        choosePose(rdram, ctx, runtime);
    }

    // Still inside choosePose: s0 is the golfer whose pose is shown, s1 points to the variant, s2 to the pose, s4 is
    // the number of variants.
    void onStopVoice(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t who = std::exchange(player, 0u);
        if (who == 0u || GPR_U32(ctx, 4) != who || rdram[0x51BC92u] == 3u) // a saved replay has its own
            return stopVoice(rdram, ctx, runtime);

        const EeScheduler::Uninterrupted untilEnd(runtime->eeScheduler());
        const auto call = [&](uint32_t function, uint32_t a0 = 0u, uint32_t a1 = 0u) {
            R5900Context copy = *ctx, *const at = &copy;
            SET_GPR_U32(at, 4, a0);
            SET_GPR_U32(at, 5, a1);
            runtime->lookupFunction(function)(rdram, at, runtime);
            return std::pair<uint32_t, float>(GPR_U32(at, 2), copy.f[0]);
        };
        uint8_t &variant = *bytes(rdram, GPR_U32(ctx, 17));
        const uint32_t pose = *bytes(rdram, GPR_U32(ctx, 18)), variants = GPR_U32(ctx, 20);
        const uint32_t own = *bytes(rdram, who + kGolfer), outfit = word(rdram, who + kOutfit);
        const auto fitting = [&](uint32_t other) {
            std::vector<uint8_t> found;
            for (uint32_t v = 0u; v < variants; ++v)
                if (fits(own, outfit, pose, v, other))
                    found.push_back(static_cast<uint8_t>(v));
            return found;
        };
        const auto possible = [&](uint32_t other) { return call(kOwned, kSave, other).first != 0u && !fitting(other).empty(); };

        int pick = -1;
        const bool plays = (word(rdram, who + kComputer) & 1u) == 0u || rdram[kReplayRuns] != 0u;
        if (plays && call(kLoyaltyStep, kLoyalty, own).first != 0u)
        {
            for (bool right : {false, true})
            {
                const float x = call(kReadStick, 0u, right ? 0u : 2u).second;
                const float y = call(kReadStick, 0u, right ? 1u : 3u).second;
                if (const int at = golferAt(x, y, right); pick < 0 && at >= 0 && possible(static_cast<uint32_t>(at)))
                    pick = at;
            }
            if (pick < 0 && word(rdram, kReplayByItself) == 0u && *bytes(rdram, who + kTimesShown) != 0u)
            {
                const int last = static_cast<int>(word(rdram, who + kLastShown));
                std::vector<int> others;
                for (int other = 0; other < static_cast<int>(kGolfers); ++other)
                    if (other != last && possible(static_cast<uint32_t>(other)))
                        others.push_back(other);
                pick = others.empty() ? last : others[call(kRandom).first % others.size()];
            }
            if (pick >= 0)
                if (const auto choices = fitting(static_cast<uint32_t>(pick)); !choices.empty())
                    variant = choices[call(kRandom).first % choices.size()];
        }
        word(rdram, who + kBorrowed) = static_cast<uint32_t>(pick);
        *bytes(rdram, borrowed) = static_cast<uint8_t>(pick);
        SET_GPR_U32(ctx, 16, pick >= 0 ? static_cast<uint32_t>(pick) : own);
        std::cerr << "\n[HSGF] golfer " << own << ", pose " << pose << "." << static_cast<int>(variant) << " of golfer " << (pick >= 0 ? pick : static_cast<int>(own)) << std::endl;
        stopVoice(rdram, ctx, runtime);
    }

    template <typename Slots>
    void installInGame(Slots slotOf)
    {
        choosePose = slotOf(kChoosePose);
        slotOf(kChoosePose) = onChoosePose;
        stopVoice = slotOf(kStopVoice);
        slotOf(kStopVoice) = onStopVoice;
    }
}
