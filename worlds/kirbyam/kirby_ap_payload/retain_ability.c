/* Native damage-hook support for the Retain Ability on Hit seed option. */
#include <stdint.h>

#include "generated_rom_symbols.h"
#include "retain_ability_runtime_logic.h"

#define AP_RETAIN_CODE __attribute__((noinline, long_call, section(".aphub")))

#define KIRBY_NUM_HUMAN_PLAYERS (*(const volatile uint8_t *)KIRBY_EWRAM_NUM_HUMAN_PLAYERS)
#define KIRBY_FLAGS_OFFSET      0x08u
#define KIRBY_FLAGS2_OFFSET     0x0Cu
#define KIRBY_PLAYER_OFFSET     0x56u
#define KIRBY_DEFENSE_OFFSET    0x5Cu
#define KIRBY_ANIM_OFFSET       0xD4u
#define KIRBY_ABILITY_OFFSET    0x103u

#define KIRBY_RESTORE_PALETTE_FN ((void (*)(uint8_t))KIRBY_FN_REFRESH_KIRBY_PALETTE_THUMB)
#define KIRBY_UFO_HOVER_FN       ((void (*)(void *))KIRBY_FN_KIRBY_UFO_HOVER_START_THUMB)

/* Fixed per-seed config word outside the base payload window (0x09006FFC). */
__attribute__((used, section(".apretainabilityconfig")))
const volatile uint32_t gApRetainAbilityConfig = AP_RETAIN_ABILITY_CONFIG_OFF;

AP_RETAIN_CODE __attribute__((used))
uint32_t ap_retain_ability_on_damage(const uint8_t *kirby) {
    return ap_retain_ability_effective_drop_ability(
        gApRetainAbilityConfig,
        kirby[KIRBY_PLAYER_OFFSET],
        KIRBY_NUM_HUMAN_PLAYERS,
        kirby[KIRBY_ABILITY_OFFSET]
    );
}

AP_RETAIN_CODE __attribute__((used))
uint32_t ap_retain_ability_redirect_ufo(uint8_t *kirby) {
    if (!ap_retain_ability_redirect_ufo_state(
            gApRetainAbilityConfig,
            kirby[KIRBY_PLAYER_OFFSET],
            KIRBY_NUM_HUMAN_PLAYERS,
            kirby[KIRBY_ABILITY_OFFSET])) {
        return 0u;
    }
    *(volatile uint32_t *)(kirby + KIRBY_FLAGS_OFFSET) &= ~0x40000u;
    *(volatile uint32_t *)(kirby + KIRBY_DEFENSE_OFFSET) &= ~0x20000u;
    KIRBY_UFO_HOVER_FN(kirby);
    return 1u;
}

AP_RETAIN_CODE __attribute__((used))
void ap_retain_ability_prepare_ufo_hover(uint8_t *kirby) {
    uint16_t anim = *(const volatile uint16_t *)(kirby + KIRBY_ANIM_OFFSET);
    if (!ap_retain_ability_needs_ufo_palette_restore(
            gApRetainAbilityConfig,
            kirby[KIRBY_PLAYER_OFFSET],
            KIRBY_NUM_HUMAN_PLAYERS,
            kirby[KIRBY_ABILITY_OFFSET],
            anim)) {
        return;
    }
    *(volatile uint16_t *)(kirby + KIRBY_ANIM_OFFSET) = 0u;
    *(volatile uint32_t *)(kirby + KIRBY_FLAGS2_OFFSET) &= ~0x200u;
    KIRBY_RESTORE_PALETTE_FN(kirby[KIRBY_PLAYER_OFFSET]);
}
