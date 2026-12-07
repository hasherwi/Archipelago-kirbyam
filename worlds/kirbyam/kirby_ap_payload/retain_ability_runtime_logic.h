#ifndef KIRBY_AP_RETAIN_ABILITY_RUNTIME_LOGIC_H
#define KIRBY_AP_RETAIN_ABILITY_RUNTIME_LOGIC_H

#include <stdint.h>

/*
 * Per-seed Retain Ability on Hit configuration word at 0x09006FFC
 * (ROM file offset 0x1006FFC). Only exact AP_RETAIN_ABILITY_CONFIG_ON
 * enables retention; stock/unwritten/corrupt words stay vanilla off.
 */
#define AP_RETAIN_ABILITY_CONFIG_OFF 0x52414800u
#define AP_RETAIN_ABILITY_CONFIG_ON  0x52414801u

#define AP_RETAIN_ABILITY_NORMAL 0u
#define AP_RETAIN_ABILITY_SLEEP  11u
#define AP_RETAIN_ABILITY_UFO    14u
#define AP_RETAIN_UFO_MAX_NATIVE_ANIM 0x37u

static inline uint8_t ap_retain_ability_is_enabled(uint32_t config) {
    return config == AP_RETAIN_ABILITY_CONFIG_ON ? 1u : 0u;
}

static inline uint8_t ap_retain_ability_is_human(uint8_t kirby_index, uint8_t num_human_players) {
    return (kirby_index < num_human_players) ? 1u : 0u;
}

/*
 * Return the effective ability ID tested by the 7 native damage-drop guards
 * (`if (kirby->ability != KIRBY_ABILITY_NORMAL)`). Returning 0 skips the
 * native star spawn, HUD clear, ability reset, and star-release SFX.
 *
 * Sleep is never retained because native hurt recovery calls
 * Macro_0803FF64_6 -> sub_080641FC, which would restart a fresh Sleep cycle
 * on every hit (and Sleep never spawns an ability star in vanilla).
 */
static inline uint8_t ap_retain_ability_effective_drop_ability(
    uint32_t config,
    uint8_t kirby_index,
    uint8_t num_human_players,
    uint8_t ability
) {
    if (!ap_retain_ability_is_enabled(config)) {
        return ability;
    }
    if (!ap_retain_ability_is_human(kirby_index, num_human_players)) {
        return ability;
    }
    if (ability == AP_RETAIN_ABILITY_NORMAL || ability == AP_RETAIN_ABILITY_SLEEP) {
        return ability;
    }
    return AP_RETAIN_ABILITY_NORMAL;
}

/*
 * UFO must never enter normal swimming (KirbyStartWaterMovement) or the
 * elemental recovery-hop cancel state (sub_0804CE74), both of which assume
 * Normal Kirby and would leave UFO in normal movement/ladder/flight states.
 */
static inline uint8_t ap_retain_ability_redirect_ufo_state(
    uint32_t config,
    uint8_t kirby_index,
    uint8_t num_human_players,
    uint8_t ability
) {
    return (ap_retain_ability_is_enabled(config)
            && ap_retain_ability_is_human(kirby_index, num_human_players)
            && ability == AP_RETAIN_ABILITY_UFO)
        ? 1u : 0u;
}

/*
 * When UFO resumes hover (sub_0806A798) after elemental/splat/tumble hurt
 * animations (animationIndex > 0x37), earlier sub_0803E558 calls skipped
 * UFO's full 16-color palette load because animationIndex was > 0x37.
 * Resetting animationIndex to 0 and re-calling sub_0803E558 restores it.
 */
static inline uint8_t ap_retain_ability_needs_ufo_palette_restore(
    uint32_t config,
    uint8_t kirby_index,
    uint8_t num_human_players,
    uint8_t ability,
    uint16_t animation_index
) {
    return (ap_retain_ability_is_enabled(config)
            && ap_retain_ability_is_human(kirby_index, num_human_players)
            && ability == AP_RETAIN_ABILITY_UFO
            && animation_index > AP_RETAIN_UFO_MAX_NATIVE_ANIM)
        ? 1u : 0u;
}

#endif
