#ifndef KIRBYAM_HUB_SAVE_LOGIC_H
#define KIRBYAM_HUB_SAVE_LOGIC_H
#include <stdint.h>

#ifndef AP_PHYSICAL_SAVE_CODE
#define AP_PHYSICAL_SAVE_CODE inline
#endif
#ifndef AP_AREA_BOSS_SAVE_CODE
#define AP_AREA_BOSS_SAVE_CODE inline
#endif

/* USA world-state words 27..31 are inside the native checksummed, duplicated
 * save section, but have no native consumers. Words 27..30 bind physical checks
 * to the full ROM auth token. Keep legacy hub-only and V2 switch/lever records
 * readable. Eight cosmetic boss item-display bits never stand for checks or
 * ownership. They ride existing native saves; they never request a write. */
#define AP_HUB_SAVE_TAG 0x48530000u
#define AP_HUB_SAVE_MASK 0x00007FFFu
#define AP_PHYSICAL_SAVE_TAG 0x48400000u
#define AP_PHYSICAL_SAVE_MASK 0x0007FFFFu
#define AP_LEVER_SAVE_SHIFT 15u
#define AP_BOSS_ART_SAVE_SHIFT 19u
#define AP_PHYSICAL_SAVE_V3_TAG 0x50000000u
#define AP_PHYSICAL_SAVE_V3_MASK 0x07FFFFFFu
/* V4 uses one new tag value for durable area-boss defeats in bits 19..26
 * when Area Boss + Require Dark Mind mode is active. Preserve every
 * existing low bit with the same full seed binding. */
#define AP_PHYSICAL_SAVE_AREA_BOSS_TAG 0x58000000u

static AP_AREA_BOSS_SAVE_CODE uint8_t ap_area_boss_tag_saved(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    if ((saved[4] & ~AP_PHYSICAL_SAVE_V3_MASK) != AP_PHYSICAL_SAVE_AREA_BOSS_TAG) return 0u;
    for (unsigned i = 0u; i < 4u; ++i) if (saved[i] != auth[i]) return 0u;
    return 1u;
}
static AP_AREA_BOSS_SAVE_CODE uint8_t ap_area_boss_saved_defeats(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    if (!ap_area_boss_tag_saved(saved, auth)) return 0u;
    return (uint8_t)((saved[4] >> AP_BOSS_ART_SAVE_SHIFT) & 0xFFu);
}
static AP_PHYSICAL_SAVE_CODE uint32_t ap_physical_saved_bits(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    uint32_t i, mask;
    uint32_t tag = saved[4] & ~AP_PHYSICAL_SAVE_V3_MASK;
    if (tag == AP_PHYSICAL_SAVE_V3_TAG || tag == AP_PHYSICAL_SAVE_AREA_BOSS_TAG)
        mask = AP_PHYSICAL_SAVE_V3_MASK;
    else if ((saved[4] & ~AP_PHYSICAL_SAVE_MASK) == AP_PHYSICAL_SAVE_TAG)
        mask = AP_PHYSICAL_SAVE_MASK;
    else if ((saved[4] & ~AP_HUB_SAVE_MASK) == AP_HUB_SAVE_TAG)
        mask = AP_HUB_SAVE_MASK;
    else return 0u;
    for (i = 0u; i < 4u; i++) if (saved[i] != auth[i]) return 0u;
    return saved[4] & mask;
}
static inline uint32_t ap_physical_saved_checks(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    return ap_physical_saved_bits(saved, auth) & AP_PHYSICAL_SAVE_MASK;
}
static AP_AREA_BOSS_SAVE_CODE uint8_t ap_record_area_boss_defeat(
    volatile uint32_t saved[5], const volatile uint32_t auth[4], uint32_t boss_index
) {
    if (boss_index >= 8u) return 0u;
    uint8_t defeated = ap_area_boss_saved_defeats(saved, auth);
    uint8_t boss_bit = (uint8_t)(1u << boss_index);
    if (defeated & boss_bit) return 0u;
    uint32_t physical = ap_physical_saved_checks(saved, auth);
    uint32_t new_defeated = (uint32_t)(defeated | boss_bit) << AP_BOSS_ART_SAVE_SHIFT;
    for (unsigned i = 0u; i < 4u; ++i) saved[i] = auth[i];
    saved[4] = AP_PHYSICAL_SAVE_AREA_BOSS_TAG | physical | new_defeated;
    return 1u;
}
static inline uint32_t ap_hub_saved_checks(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    return ap_physical_saved_checks(saved, auth) & AP_HUB_SAVE_MASK;
}
static inline uint32_t ap_lever_saved_checks(
    const volatile uint32_t saved[5], const volatile uint32_t auth[4]
) {
    return ap_physical_saved_checks(saved, auth) >> AP_LEVER_SAVE_SHIFT;
}
static inline uint8_t ap_record_physical_check(
    volatile uint32_t saved[5], const volatile uint32_t auth[4], uint32_t bit
) {
    uint32_t i, mask;
    if (bit >= 19u) return 0u;
    mask = ap_physical_saved_bits(saved, auth);
    if (mask & (1u << bit)) return 0u;
    uint8_t area_boss_mode = ap_area_boss_tag_saved(saved, auth);
    for (i = 0u; i < 4u; i++) saved[i] = auth[i];
    mask |= 1u << bit;
    uint32_t tag = area_boss_mode ? AP_PHYSICAL_SAVE_AREA_BOSS_TAG
        : (mask & ~AP_PHYSICAL_SAVE_MASK ? AP_PHYSICAL_SAVE_V3_TAG : AP_PHYSICAL_SAVE_TAG);
    saved[4] = tag | mask;
    return 1u;
}
static inline uint8_t ap_hub_record_check(
    volatile uint32_t saved[5], const volatile uint32_t auth[4], uint32_t bit
) {
    return bit < 15u ? ap_record_physical_check(saved, auth, bit) : 0u;
}
static inline uint8_t ap_lever_record_check(
    volatile uint32_t saved[5], const volatile uint32_t auth[4], uint32_t bit
) {
    return bit < 4u ? ap_record_physical_check(saved, auth, bit + AP_LEVER_SAVE_SHIFT) : 0u;
}
static inline uint8_t ap_boss_item_record_display(
    volatile uint32_t saved[5], const volatile uint32_t auth[4], uint32_t boss
) {
    if (boss >= 8u) return 0u;
    uint32_t flag = 1u << (AP_BOSS_ART_SAVE_SHIFT + boss);
    uint32_t bits = ap_physical_saved_bits(saved, auth);
    if (bits & flag) return 0u;
    uint32_t tag = ap_area_boss_tag_saved(saved, auth) ? AP_PHYSICAL_SAVE_AREA_BOSS_TAG : AP_PHYSICAL_SAVE_V3_TAG;
    for (uint32_t i = 0u; i < 4u; ++i) saved[i] = auth[i];
    saved[4] = tag | bits | flag;
    return 1u;
}
/* Match WorldMapUnlockSave's native save-disable, link-owner and slot policy. */
static inline uint32_t ap_hub_save_action(uint32_t flags, uint8_t local, uint8_t owner) {
    if (flags & 0x10u) return 0u;
    return ((flags & 2u) && local != owner) ? 2u : 1u;
}
static inline uint16_t ap_hub_save_slot(uint16_t slot) { return slot <= 2u ? slot : 0u; }
#endif
