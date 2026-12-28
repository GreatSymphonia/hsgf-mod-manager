// Helpers for the vertex programs that vu_convert.py turns into C++.
#pragma once
#include "runtime/ps2_vu1.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <functional>
#include <smmintrin.h>

namespace vu
{
    using Sink = std::function<void(const uint8_t *, uint32_t)>;

    constexpr uint32_t kDataMask = 0x3FF0u;

    // The vertex processor truncates, and has no denormals: tiny inputs and
    // results are zero with their sign. The host can do the same.
    struct FloatMode
    {
        static constexpr unsigned int kMode = 0xFFC0u | 0x1F80u; // truncate, FTZ, DAZ, no exceptions
        unsigned int saved = _mm_getcsr();
        FloatMode() { _mm_setcsr(kMode); }
        ~FloatMode() { _mm_setcsr(saved); }
    };

    inline __m128i bits(__m128 v) { return _mm_castps_si128(v); }
    inline __m128 floats(__m128i v) { return _mm_castsi128_ps(v); }

    // Exponent 255 (Inf and NaN on a PC) becomes the largest number.
    inline __m128 clamp(__m128 v)
    {
        return floats(_mm_min_epu32(_mm_min_epi32(bits(v), _mm_set1_epi32(0x7F7FFFFF)),
                                    _mm_set1_epi32(static_cast<int>(0xFF7FFFFFu))));
    }
    // The same, and denormals become zero. Needed where the value is copied, not calculated with.
    inline __m128 normal(__m128 v)
    {
        const __m128i tiny = _mm_cmpeq_epi32(_mm_and_si128(bits(v), _mm_set1_epi32(0x7F800000)), _mm_setzero_si128());
        return clamp(floats(_mm_andnot_si128(_mm_and_si128(tiny, _mm_set1_epi32(0x7FFFFFFF)), bits(v))));
    }
    template <int Lane>
    inline __m128 lane(__m128 v)
    {
        return _mm_shuffle_ps(v, v, _MM_SHUFFLE(Lane, Lane, Lane, Lane));
    }
    // A product too large to represent decides the result, whatever is added to it.
    inline __m128 sum(__m128 total, __m128 product)
    {
        const __m128i size = _mm_and_si128(bits(product), _mm_set1_epi32(0x7FFFFFFF));
        return _mm_blendv_ps(total, product, floats(_mm_cmpeq_epi32(size, _mm_set1_epi32(0x7F7FFFFF))));
    }
    inline __m128 madd(__m128 acc, __m128 product) { return sum(_mm_add_ps(acc, product), product); }
    inline __m128 msub(__m128 acc, __m128 product)
    {
        return sum(_mm_sub_ps(acc, product), _mm_xor_ps(product, _mm_set1_ps(-0.0f)));
    }
    template <int Lane>
    inline float get(__m128 v)
    {
        return _mm_cvtss_f32(_mm_shuffle_ps(v, v, _MM_SHUFFLE(Lane, Lane, Lane, Lane)));
    }
    template <int Lane>
    inline uint32_t word(__m128 v)
    {
        return static_cast<uint32_t>(_mm_extract_epi32(bits(v), Lane));
    }
    inline __m128 yzx(__m128 v) { return _mm_shuffle_ps(v, v, _MM_SHUFFLE(3, 0, 2, 1)); }
    inline __m128 zxy(__m128 v) { return _mm_shuffle_ps(v, v, _MM_SHUFFLE(3, 1, 0, 2)); }
    inline __m128 rotate(__m128 v) { return _mm_shuffle_ps(v, v, _MM_SHUFFLE(0, 3, 2, 1)); }
    inline __m128 absolute(__m128 v) { return _mm_and_ps(v, floats(_mm_set1_epi32(0x7FFFFFFF))); }

    inline __m128 toInt(__m128 v, float scale)
    {
        const __m128 scaled = _mm_mul_ps(v, _mm_set1_ps(scale));
        const __m128i high = bits(_mm_cmpge_ps(scaled, _mm_set1_ps(2147483648.0f)));
        return floats(_mm_xor_si128(_mm_cvttps_epi32(scaled), high));
    }
    inline __m128 toFloat(__m128 v, float scale)
    {
        return _mm_mul_ps(_mm_cvtepi32_ps(bits(v)), _mm_set1_ps(scale));
    }

    // MAC flags of an FMAC result: zero, sign and overflow for each written lane.
    // An underflow shows as zero only; no program here tests for it.
    inline uint32_t macFlags(__m128 r, uint32_t dest)
    {
        static constexpr uint8_t reversed[16] = {0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15};
        const __m128i size = _mm_and_si128(bits(r), _mm_set1_epi32(0x7FFFFFFF));
        const uint32_t zero = reversed[_mm_movemask_ps(floats(_mm_cmpeq_epi32(size, _mm_setzero_si128())))] & dest;
        const uint32_t sign = reversed[_mm_movemask_ps(r)] & dest;
        const uint32_t over = reversed[_mm_movemask_ps(floats(_mm_cmpeq_epi32(size, _mm_set1_epi32(0x7F7FFFFF))))] & dest;
        return zero | sign << 4 | over << 12;
    }

    inline uint32_t clipFlags(__m128 v, __m128 w)
    {
        const uint32_t size = word<3>(w);
        const int32_t limit = (size & 0x7F800000u) != 0u ? static_cast<int32_t>(size & 0x7FFFFFFFu) : 0x007FFFFF;
        const __m128i limits = _mm_set1_epi32(limit);
        const uint32_t over = _mm_movemask_ps(floats(_mm_cmpgt_epi32(bits(v), limits)));
        const uint32_t under = _mm_movemask_ps(floats(
            _mm_cmpgt_epi32(_mm_xor_si128(bits(v), _mm_set1_epi32(static_cast<int>(0x80000000u))), limits)));
        uint32_t flags = 0u;
        for (uint32_t i = 0u; i < 3u; ++i)
            flags |= (over >> i & 1u) << (2u * i) | (under >> i & 1u) << (2u * i + 1u);
        return flags;
    }

    // A flag register: a value written now can be read four cycles later.
    struct Delayed
    {
        uint32_t now = 0u;
        uint32_t count = 0u;
        uint32_t ready[8];
        uint32_t value[8];

        uint32_t read(uint32_t cycle)
        {
            uint32_t done = 0u;
            while (done < count && ready[done] <= cycle)
                now = value[done++];
            if (done != 0u)
            {
                count -= done;
                for (uint32_t i = 0u; i < count; ++i)
                {
                    ready[i] = ready[i + done];
                    value[i] = value[i + done];
                }
            }
            return now;
        }
        void write(uint32_t cycle, uint32_t v)
        {
            read(cycle);
            ready[count] = cycle + 4u;
            value[count++] = v;
        }
        void finish()
        {
            if (count != 0u)
                now = value[count - 1u];
            count = 0u;
        }
    };

    // XGKICK reads one quadword of its packet from data memory every second
    // cycle while the program goes on. The packet is normally left alone, so it
    // is sent from data memory at the end; a store into the part that has not
    // been read yet first saves what the kick had already read.
    struct Kick
    {
        uint8_t *data;
        const Sink &sink;
        uint32_t start = 0u;  // byte address
        uint32_t length = 0u; // bytes; 0 when idle
        uint32_t issued = 0u;
        uint32_t saved = 0u; // bytes in packet
        uint8_t packet[0x10000]; // left as it is: clearing it would cost more than most programs

        Kick(uint8_t *memory, const Sink &to) : data(memory), sink(to) {}

        const uint8_t *at(uint32_t offset) const
        {
            return offset < saved ? packet + offset : data + ((start + offset) & 0x3FFFu);
        }
        void measure()
        {
            uint32_t end = 0u;
            for (;;)
            {
                uint64_t tag;
                std::memcpy(&tag, at(end), 8u);
                const uint32_t loops = tag & 0x7FFFu;
                const uint32_t format = tag >> 58 & 3u;
                const uint32_t registers = (tag >> 60) != 0u ? static_cast<uint32_t>(tag >> 60) : 16u;
                end += 16u + (format == 0u   ? loops * registers * 16u
                              : format == 1u ? ((loops * registers + 1u) & ~1u) * 8u
                                             : loops * 16u);
                if (end > sizeof packet) // no real packet is this long
                {
                    length = 0u;
                    return;
                }
                if ((tag >> 15 & 1u) != 0u)
                    break;
            }
            length = end;
        }
        uint32_t readyCycle() const { return issued + length / 8u - 1u; }

        __attribute__((noinline)) void send()
        {
            const unsigned int mode = _mm_getcsr();
            _mm_setcsr((mode & ~0x8040u) | 0x1F80u); // the drawing code expects denormals
            const uint32_t size = length;
            length = 0u;
            if (saved == 0u && start + size <= 0x4000u)
                sink(data + start, size);
            else
            {
                save(size, size);
                sink(packet, size);
            }
            _mm_setcsr(mode);
        }
        void save(uint32_t end, uint32_t size)
        {
            for (end = std::min(end, size); saved < end; saved += 16u)
                std::memcpy(packet + saved, data + ((start + saved) & 0x3FFFu), 16u);
        }
        // Returns the cycle at which the new kick starts.
        uint32_t begin(uint32_t cycle, uint32_t address)
        {
            if (length != 0u)
            {
                cycle = std::max(cycle, readyCycle());
                send();
            }
            start = address & kDataMask;
            issued = cycle;
            saved = 0u;
            measure();
            return cycle;
        }
        __attribute__((noinline)) void overlap(uint32_t cycle)
        {
            if (cycle > issued)
                save(((cycle - issued - 1u) / 2u + 1u) * 16u, length);
        }
    };

    inline __m128 load(const uint8_t *data, uint32_t address)
    {
        return _mm_load_ps(reinterpret_cast<const float *>(data + (address & kDataMask)));
    }
    template <int Mask>
    inline void store(Kick &kick, uint32_t cycle, uint32_t address, __m128 v)
    {
        address &= kDataMask;
        float *to = reinterpret_cast<float *>(kick.data + address);
        const bool hit = ((address - kick.start) & 0x3FFFu) < kick.length;
        if (__builtin_expect(hit, 0))
            kick.overlap(cycle);
        _mm_store_ps(to, Mask == 15 ? v : _mm_blend_ps(_mm_load_ps(to), v, Mask));
        if (__builtin_expect(hit, 0))
            kick.measure();
    }

    // Q and its pending division.
    struct Quotient
    {
        float now;
        float next = 0.0f;
        uint32_t ready = 0u;
        bool pending = false;
        uint32_t fault = 0u, sticky = 0u; // status flags I and D, of the last division and of all of them
        uint32_t nextFault = 0u;
        bool divided = false;

        void commit()
        {
            now = next;
            pending = false;
            fault = nextFault;
            sticky |= fault << 6;
            divided = true;
        }
        __m128 read(uint32_t cycle)
        {
            if (pending && ready <= cycle)
            {
                commit();
            }
            return _mm_set1_ps(now);
        }
        uint32_t wait(uint32_t cycle)
        {
            if (pending)
            {
                cycle = std::max(cycle, ready);
                commit();
            }
            return cycle;
        }
        void start(uint32_t cycle, uint32_t latency, float v, uint32_t withFault)
        {
            nextFault = withFault;
            next = _mm_cvtss_f32(normal(_mm_set_ss(v)));
            ready = cycle + latency;
            pending = true;
        }
    };
    inline float limitWithSign(bool negative) { return negative ? -3.40282346638528859812e+38f : 3.40282346638528859812e+38f; }
    inline bool negative(float v)
    {
        uint32_t b;
        std::memcpy(&b, &v, 4u);
        return b >> 31;
    }
    inline float divide(float a, float b) { return b == 0.0f ? limitWithSign(negative(a) != negative(b)) : a / b; }
    inline float root(float v) { return _mm_cvtss_f32(_mm_sqrt_ss(_mm_and_ps(_mm_set_ss(v), floats(_mm_set1_epi32(0x7FFFFFFF))))); }
    inline float divideRoot(float a, float b)
    {
        const float r = root(b);
        return r != 0.0f ? a / r : limitWithSign(negative(a));
    }

    // I (0/0, or the root of a negative number) and D (x/0) as status flags.
    inline uint32_t divideFault(float a, float b) { return b != 0.0f ? 0u : a == 0.0f ? 0x10u : 0x20u; }
    inline uint32_t rootFault(float v) { return v < 0.0f ? 0x10u : 0u; }
    inline uint32_t divideRootFault(float a, float b) { return b == 0.0f ? divideFault(a, b) : rootFault(b); }

    // The status register: Z, S, U and O of the last FMAC, I and D of the last
    // division, and the sticky copy of all six. Follows FMACs by four cycles.
    struct Status
    {
        uint32_t now;
        uint32_t count = 0u;
        struct { uint32_t ready, flags, sticky; bool sets; } waiting[16];

        void write(uint32_t cycle, uint32_t mac, bool sticky)
        {
            const uint32_t flags = ((mac & 0xFu) != 0u ? 1u : 0u) | ((mac & 0xF0u) != 0u ? 2u : 0u) |
                                   ((mac & 0xF000u) != 0u ? 8u : 0u);
            advance(cycle, nullptr);
            waiting[count++] = {cycle + 4u, flags, sticky ? flags << 6 : 0u, false};
        }
        void set(uint32_t cycle, uint32_t sticky)
        {
            advance(cycle, nullptr);
            waiting[count++] = {cycle + 4u, 0u, sticky, true};
        }
        void advance(uint32_t cycle, Quotient *q)
        {
            uint32_t done = 0u;
            for (; done < count && waiting[done].ready <= cycle; ++done)
            {
                const auto &w = waiting[done];
                if (w.sets)
                    now = (now & 0x3Fu) | w.sticky | 0x1000u; // 0x1000: drop the sticky I and D of older divisions
                else
                    now = (now & ~0xFu) | w.flags | w.sticky;
            }
            count -= done;
            for (uint32_t i = 0u; done != 0u && i < count; ++i)
                waiting[i] = waiting[i + done];
            if (q == nullptr)
                return;
            if ((now & 0x1000u) != 0u)
                q->sticky = 0u;
            now &= 0xFFFu;
        }
        uint32_t read(uint32_t cycle, Quotient &q)
        {
            advance(cycle, &q);
            q.read(cycle);
            if (q.divided)
                now = (now & ~0x30u) | q.fault;
            return now | q.sticky;
        }
        uint32_t finish(Quotient &q) { return read(~0u, q); }
    };

    inline int32_t loadWord(const uint8_t *data, uint32_t address, uint32_t component)
    {
        int16_t v;
        std::memcpy(&v, data + (address & kDataMask) + component * 4u, 2u);
        return v;
    }
    inline float number(uint32_t v) { return _mm_cvtss_f32(normal(floats(_mm_cvtsi32_si128(static_cast<int>(v))))); }
    inline __m128 words(uint32_t v) { return floats(_mm_set1_epi32(static_cast<int>(v))); }
}

// Runs the converted program that matches the code, from state.pc. Returns
// false when there is none; state.pc is then where the interpreter must go on.
// Absent from builds without converted programs.
#ifndef _WIN32 // Windows programs have no optional functions: there it must be linked in
__attribute__((weak))
#endif
bool runConvertedVu(const uint8_t *code, uint64_t generation, VU1State &state, uint8_t *data, const vu::Sink &sink,
                    uint32_t maxCycles);

// The same for the small programs of VU0, which only use registers.
#ifndef _WIN32
__attribute__((weak))
#endif
bool runConvertedVu0(const uint8_t *code, uint64_t generation, VU1State &state, uint32_t maxCycles);
