#ifndef KIRBYAM_ENEMY_RUNTIME_LOGIC_H
#define KIRBYAM_ENEMY_RUNTIME_LOGIC_H

#include <stdint.h>
#include "generated_rom_symbols.h"

/* Regional ordinary object swallow BL (0x0809C6AA on USA).
 * r5 is Object2*, type at +0x82; Minny is OBJ_MINNY (0x27).
 * The separate ability-star (KIRBY_PC_MINI_STAR_CALLSITE), special-object,
 * and effect-object callers do not qualify for this exception.
 */
#define AP_ENEMY_SWALLOW_CALLSITE KIRBY_PC_ENEMY_SWALLOW_CALLSITE
#define AP_ENEMY_MINNY_TYPE 0x27u

/* TaskCreate may fall back from EWRAM to IWRAM for an enemy allocation.
 * Share this check to fit the fixed payload window.
 */
static __attribute__((noinline)) uint8_t ap_enemy_source_pointer_is_readable(uint32_t source_ptr) {
    return ((source_ptr & 3u) == 0u
        && ((source_ptr - 0x02000000u < 0x40000u - 0x82u)
            || (source_ptr - 0x03000000u < 0x8000u - 0x82u))) ? 1u : 0u;
}

static inline uint8_t ap_enemy_has_verified_source(uint32_t caller_pc, uint32_t source_ptr) {
    return (caller_pc == AP_ENEMY_SWALLOW_CALLSITE
        && ap_enemy_source_pointer_is_readable(source_ptr) != 0u) ? 1u : 0u;
}

static inline uint8_t ap_enemy_should_reroll(
    uint32_t mode, uint32_t randomize_minny, uint8_t verified_source_type
) {
    if (mode != 2u) return 0u;
    /* Unknown callers/pointers retain the existing reroll behavior.
     * Pass 0xFF for unverified sources. Never infer Minny from an ability ID:
     * enemies and stars can also grant Mini.
     */
    return (randomize_minny == 0u
        && verified_source_type == AP_ENEMY_MINNY_TYPE) ? 0u : 1u;
}

/* Native star swallow loads Object2::kirbyAbility from r5+0x84 and ORs
 * 0x80 at KIRBY_PC_MINI_STAR_CALLSITE. Preserve only raw Mini from verified
 * A3/A4 stars. Do not infer recovery from Mini on an ordinary randomized enemy.
 * The caller still applies the request gate and authoritative commit gate.
 */
static inline uint8_t ap_is_mini_star_recovery(
    uint32_t caller_pc, uint32_t source_ptr, uint32_t ability_flags
) {
    uint8_t type;
    if (caller_pc != KIRBY_PC_MINI_STAR_CALLSITE || (ability_flags & 0x9Fu) != 0x97u
        || ap_enemy_source_pointer_is_readable(source_ptr) == 0u) return 0u;
    type = *(volatile uint8_t *)(uintptr_t)(source_ptr + 0x82u);
    return (type == 0xA3u || type == 0xA4u) ? 1u : 0u;
}

#define AP_ENEMY_SOURCE_CONFIG_MAGIC 0x41534501u
#define AP_ENEMY_SOURCE_CONFIG_LEGACY 0x41534500u

/* Only verified ordinary-swallow Object2 sources consult the per-seed bitmap.
 * Stars and unrelated callers retain their established reroll behavior. */
static inline uint8_t ap_enemy_source_policy_allows(
    const volatile uint32_t *config, uint32_t caller_pc, uint32_t source_ptr,
    uint32_t source_type
) {
    if (ap_enemy_has_verified_source(caller_pc, source_ptr) == 0u) return 1u;
    if (config[0] != AP_ENEMY_SOURCE_CONFIG_MAGIC) return 1u;
    if (source_type >= 256u) return 0u;
    return (uint8_t)((config[1u + (source_type >> 5)] >> (source_type & 31u)) & 1u);
}

/* Shuffled tables are only an initializer: native enemy state changes (for
 * example Waddle Doo walking/parasol states) can overwrite kirbyAbility.
 * Resolve the seed assignment again at the verified ordinary swallow boundary.
 * A legacy seed has no eligibility bitmap, so leave its behavior unchanged
 * rather than guessing which native sources its options excluded.
 * table points at the first ability byte, with the native 24-byte stride.
 */
static inline uint32_t ap_enemy_shuffled_ability_flags(
    const volatile uint32_t *config, uint32_t mode, uint32_t caller_pc,
    uint32_t source_ptr, uint32_t source_type, uint32_t ability_flags,
    const volatile uint8_t *table
) {
    uint32_t ability;
    if (mode != 1u || config[0] != AP_ENEMY_SOURCE_CONFIG_MAGIC
        || ap_enemy_has_verified_source(caller_pc, source_ptr) == 0u
        || ap_enemy_source_policy_allows(config, caller_pc, source_ptr, source_type) == 0u)
        return ability_flags;
    ability = table[source_type * 24u];
    if (ability > 31u) return ability_flags;
    return (ability_flags & ~31u) | ability;
}

#ifndef AP_MASTER_ABILITY_ID
#define AP_MASTER_ABILITY_ID 26u
#endif
#ifndef AP_DARK_MIND_ROOM_MIN
#define AP_DARK_MIND_ROOM_MIN 909u
#endif
#ifndef AP_DARK_MIND_ROOM_MAX
#define AP_DARK_MIND_ROOM_MAX 919u
#endif
#ifndef AP_KIRBY_STRUCT_ROOM_OFFSET
#define AP_KIRBY_STRUCT_ROOM_OFFSET 0x60u
#endif

static inline uint8_t ap_is_dark_mind_master_exempt(const void *kirby, uint8_t ability_id) {
    uint16_t room;
    if (ability_id != AP_MASTER_ABILITY_ID || kirby == (const void *)0) {
        return 0u;
    }
    room = *(const volatile uint16_t *)((uintptr_t)kirby + AP_KIRBY_STRUCT_ROOM_OFFSET);
    return (room >= AP_DARK_MIND_ROOM_MIN && room <= AP_DARK_MIND_ROOM_MAX) ? 1u : 0u;
}

#endif
