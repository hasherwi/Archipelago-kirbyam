/* Pure host-testable runtime helpers for optional mini-boss defeat checks (#1149). */
#ifndef KIRBYAM_MINIBOSS_RUNTIME_LOGIC_H
#define KIRBYAM_MINIBOSS_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_MINIBOSS_CONFIG_MAGIC_MASK 0xFFFFFF00u
#define AP_MINIBOSS_CONFIG_OFF 0x4D423100u
#define AP_MINIBOSS_CONFIG_ON 0x4D423101u

#define AP_MINIBOSS_COUNT 34u
#define AP_MINIBOSS_SPECIES_MIN 0x38u
#define AP_MINIBOSS_SPECIES_MAX 0x3Fu

#define AP_MINIBOSS_FLAGS_HI_TAG 0x4D420000u
#define AP_MINIBOSS_FLAGS_HI_SLOT_SHIFT 8u
#define AP_MINIBOSS_FLAGS_HI_BITS 0x00000003u

typedef struct ApMinibossEntry {
    uint16_t native_room;
    uint8_t state_bit;
    uint8_t check_bit;
} ApMinibossEntry;

/* Must stay in exact bit_index 0..33 parity with data/miniboss_manifest.json. */
static const ApMinibossEntry AP_MINIBOSS_ENTRIES[AP_MINIBOSS_COUNT] = {
    {557u, 6u, 0u},
    {176u, 6u, 1u},
    {177u, 3u, 2u},
    {740u, 0u, 3u},
    {712u, 9u, 4u},
    {741u, 13u, 5u},
    {745u, 1u, 6u},
    {148u, 3u, 7u},
    {530u, 1u, 8u},
    {514u, 3u, 9u},
    {508u, 9u, 10u},
    {515u, 10u, 11u},
    {539u, 2u, 12u},
    {323u, 3u, 13u},
    {317u, 6u, 14u},
    {547u, 1u, 15u},
    {326u, 11u, 16u},
    {318u, 3u, 17u},
    {736u, 22u, 18u},
    {827u, 8u, 19u},
    {816u, 4u, 20u},
    {825u, 7u, 21u},
    {210u, 10u, 22u},
    {210u, 13u, 23u},
    {232u, 8u, 24u},
    {224u, 5u, 25u},
    {230u, 2u, 26u},
    {623u, 1u, 27u},
    {609u, 11u, 28u},
    {526u, 7u, 29u},
    {415u, 15u, 30u},
    {403u, 5u, 31u},
    {413u, 1u, 32u},
    {420u, 4u, 33u},
};

static inline uint8_t ap_miniboss_checks_is_enabled(uint32_t config) {
    return (config == AP_MINIBOSS_CONFIG_ON) ? 1u : 0u;
}

static inline uint8_t ap_miniboss_match_encounter(
    uint16_t obj_room,
    uint16_t p1_room,
    uint8_t species_id,
    uint8_t state_bank,
    uint8_t state_bit,
    uint8_t *out_check_bit
) {
    if (out_check_bit == 0 || obj_room != p1_room) {
        return 0u;
    }
    if (species_id < AP_MINIBOSS_SPECIES_MIN || species_id > AP_MINIBOSS_SPECIES_MAX) {
        return 0u;
    }
    if (state_bank != 0u || state_bit == 31u) {
        return 0u;
    }
    for (uint32_t i = 0u; i < AP_MINIBOSS_COUNT; ++i) {
        if (AP_MINIBOSS_ENTRIES[i].native_room == obj_room
                && AP_MINIBOSS_ENTRIES[i].state_bit == state_bit) {
            *out_check_bit = AP_MINIBOSS_ENTRIES[i].check_bit;
            return 1u;
        }
    }
    return 0u;
}

static inline uint32_t ap_miniboss_flags_hi_tag(uint16_t slot) {
    return AP_MINIBOSS_FLAGS_HI_TAG | ((uint32_t)slot << AP_MINIBOSS_FLAGS_HI_SLOT_SHIFT);
}

static inline uint8_t ap_miniboss_record_bit(
    uint32_t *lo,
    uint32_t *hi,
    uint16_t slot,
    uint32_t bit
) {
    if (lo == 0 || hi == 0 || slot > 2u || bit >= AP_MINIBOSS_COUNT) {
        return 0u;
    }
    uint32_t expected_tag = ap_miniboss_flags_hi_tag(slot);
    uint32_t cur_lo = *lo;
    uint32_t cur_hi = *hi;
    if ((cur_hi & ~AP_MINIBOSS_FLAGS_HI_BITS) != expected_tag) {
        cur_lo = 0u;
        cur_hi = expected_tag;
    }
    if (bit < 32u) {
        uint32_t mask = 1u << bit;
        if ((cur_lo & mask) != 0u) {
            return 0u;
        }
        cur_lo |= mask;
    } else {
        uint32_t mask = 1u << (bit - 32u);
        if ((cur_hi & mask) != 0u) {
            return 0u;
        }
        cur_hi |= mask;
    }
    *lo = cur_lo;
    *hi = cur_hi;
    return 1u;
}

#endif
