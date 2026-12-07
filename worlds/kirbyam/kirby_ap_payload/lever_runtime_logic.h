#ifndef KIRBYAM_LEVER_RUNTIME_LOGIC_H
#define KIRBYAM_LEVER_RUNTIME_LOGIC_H

#include <stdint.h>
#include "generated_rom_symbols.h"

/* Verified physical Chest ObjectTemplate pointers for the four lever switches.
 * Regional bus addresses are supplied by generated_rom_symbols.h; see
 * dev-docs/lever-runtime-regressions.md for provenance and lifecycle. */
static inline uint32_t ap_lever_bit_for_chest(
    uint32_t source_ptr, uint16_t reward, uint8_t chest_id
) {
    if (reward != 0x63u) {
        return 0u;
    }
    switch (source_ptr) {
        case KIRBY_LEVER_MOONLIGHT_PTR:
            return chest_id == KIRBY_LEVER_MOONLIGHT_CHEST_ID ? KIRBY_LEVER_MOONLIGHT_BIT_MASK : 0u;
        case KIRBY_LEVER_OLIVE_PTR:
            return chest_id == KIRBY_LEVER_OLIVE_CHEST_ID ? KIRBY_LEVER_OLIVE_BIT_MASK : 0u;
        case KIRBY_LEVER_RADISH_PTR:
            return chest_id == KIRBY_LEVER_RADISH_CHEST_ID ? KIRBY_LEVER_RADISH_BIT_MASK : 0u;
        case KIRBY_LEVER_CARROT_PTR:
            return chest_id == KIRBY_LEVER_CARROT_CHEST_ID ? KIRBY_LEVER_CARROT_BIT_MASK : 0u;
        default: return 0u;
    }
}

/* Each live lever object contributes at most once to its room's wall counter.
 * Physical activation and AP wall ownership are deliberately independent. */
static inline uint8_t ap_lever_should_open_wall(uint8_t owned, uint32_t applied) {
    return (owned != 0u && applied == 0u) ? 1u : 0u;
}

#endif
