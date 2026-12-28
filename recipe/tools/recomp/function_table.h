// One converted function and the PS2 address that enters it. A function has
// several entries, because the runtime can leave and re-enter it.
#pragma once
#include <cstdint>
#include "ps2_runtime.h"

struct FunctionEntry
{
    uint32_t address;
    PS2Runtime::RecompiledFunction function;
};
