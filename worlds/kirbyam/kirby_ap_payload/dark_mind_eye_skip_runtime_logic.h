/*
 * Pure runtime helpers for the optional Skip to Dark Mind Eye Phase (#585) mode.
 *
 * When enabled via the immutable ROM configuration word at 0x0901F530, boarding
 * Central Circle's Dimension Mirror Warp Star (native room 801 -> room 909)
 * redirects directly to the Dark Mind Eye Phase arena (native room 918) at its
 * verified multi-region default spawn coordinates (4, 4). Entering the Shooter
 * Finale (room 919) on an active Adventure save backfills the vanilla room-visit
 * bits for the eight bypassed Dimension Mirror gauntlet rooms (909..916) so
 * native/AP 100% completion stays attainable without premature completion signals.
 */
#ifndef KIRBY_DARK_MIND_EYE_SKIP_RUNTIME_LOGIC_H
#define KIRBY_DARK_MIND_EYE_SKIP_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_DARK_MIND_EYE_SKIP_OFF 0x444D4500u
#define AP_DARK_MIND_EYE_SKIP_ON 0x444D4501u

#define AP_DARK_MIND_CENTRAL_CIRCLE_ROOM 801u
#define AP_DARK_MIND_DMK_ROOM 909u
#define AP_DARK_MIND_EYE_ROOM 918u
#define AP_DARK_MIND_EYE_SPAWN_X 4u
#define AP_DARK_MIND_EYE_SPAWN_Y 4u
#define AP_DARK_MIND_SHOOTER_ROOM 919u
#define AP_DARK_MIND_SKIPPED_ROOM_FIRST 909u
#define AP_DARK_MIND_SKIPPED_ROOM_COUNT 8u

static inline uint8_t ap_dark_mind_eye_skip_is_enabled(uint32_t config_word) {
    return config_word == AP_DARK_MIND_EYE_SKIP_ON ? 1u : 0u;
}

static inline uint8_t ap_dark_mind_eye_skip_should_redirect(
    uint32_t config_word,
    uint16_t source_room,
    uint16_t destination_room
) {
    return (ap_dark_mind_eye_skip_is_enabled(config_word) != 0u
            && source_room == AP_DARK_MIND_CENTRAL_CIRCLE_ROOM
            && destination_room == AP_DARK_MIND_DMK_ROOM)
        ? 1u
        : 0u;
}

static inline uint8_t ap_dark_mind_eye_skip_should_backfill_visits(
    uint32_t config_word,
    uint16_t entered_room,
    uint32_t copy_room_epoch
) {
    return (ap_dark_mind_eye_skip_is_enabled(config_word) != 0u
            && entered_room == AP_DARK_MIND_SHOOTER_ROOM
            && copy_room_epoch != 0u)
        ? 1u
        : 0u;
}

static inline uint16_t ap_dark_mind_eye_skip_skipped_room_at(uint32_t index) {
    return index < AP_DARK_MIND_SKIPPED_ROOM_COUNT
        ? (uint16_t)(AP_DARK_MIND_SKIPPED_ROOM_FIRST + index)
        : 0u;
}

#endif /* KIRBY_DARK_MIND_EYE_SKIP_RUNTIME_LOGIC_H */
