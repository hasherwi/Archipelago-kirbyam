#ifndef KIRBYAM_AMNESIA_RUNTIME_LOGIC_H
#define KIRBYAM_AMNESIA_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_AMNESIA_STATE_MAGIC 0x414D4E31u /* "AMN1" */

#define AP_AMNESIA_DURATION_FRAMES 1200u /* 20 seconds at 60 FPS */
#define AP_AMNESIA_MAX_FRAMES      3600u /* 60 seconds cap when stacked */
#define AP_AMNESIA_WARN_FRAMES     300u  /* 5 seconds remaining warning */

#define AP_AMNESIA_CLEAR_NONE          0u
#define AP_AMNESIA_CLEAR_EXPIRED       1u
#define AP_AMNESIA_CLEAR_DEATH         2u
#define AP_AMNESIA_CLEAR_BOSS_EXEMPT   3u
#define AP_AMNESIA_CLEAR_SESSION_RESET 4u

#define AP_AMNESIA_MASTER_ABILITY_ID   26u
#define AP_AMNESIA_DARK_MIND_ROOM_MIN  909u
#define AP_AMNESIA_DARK_MIND_ROOM_MAX  919u

typedef struct {
    uint32_t magic;
    uint8_t active;
    uint8_t warning_stage;
    uint8_t last_blocked_ability;
    uint8_t last_clear_reason;
    uint32_t frames_remaining;
    uint32_t last_epoch;
    uint32_t trigger_count;
    uint32_t blocked_count;
    uint32_t clear_count;
    uint32_t reserved;
} ApAmnesiaState;

_Static_assert(sizeof(ApAmnesiaState) == 32u, "ApAmnesiaState must be 32 bytes");

static inline uint8_t ap_amnesia_is_boss_exempt_room(uint16_t room) {
    return (room >= AP_AMNESIA_DARK_MIND_ROOM_MIN && room <= AP_AMNESIA_DARK_MIND_ROOM_MAX) ? 1u : 0u;
}

static inline void ap_amnesia_init_state(volatile ApAmnesiaState *st, uint32_t epoch) {
    uint8_t had_magic;
    if (st == (volatile ApAmnesiaState *)0) {
        return;
    }
    had_magic = (st->magic == AP_AMNESIA_STATE_MAGIC) ? 1u : 0u;
    st->magic = AP_AMNESIA_STATE_MAGIC;
    st->active = 0u;
    st->warning_stage = 0u;
    st->last_blocked_ability = 0u;
    st->last_clear_reason = AP_AMNESIA_CLEAR_NONE;
    st->frames_remaining = 0u;
    st->last_epoch = epoch;
    if (had_magic == 0u) {
        st->trigger_count = 0u;
        st->blocked_count = 0u;
        st->clear_count = 0u;
    }
    st->reserved = 0u;
}

static inline void ap_amnesia_clear_active(volatile ApAmnesiaState *st, uint8_t reason) {
    if (st == (volatile ApAmnesiaState *)0 || st->active == 0u) {
        return;
    }
    st->active = 0u;
    st->warning_stage = 0u;
    st->frames_remaining = 0u;
    st->last_clear_reason = reason;
    st->clear_count++;
}

static inline void ap_amnesia_activate(volatile ApAmnesiaState *st, uint32_t epoch) {
    uint32_t base_frames;
    uint32_t next_frames;
    if (st == (volatile ApAmnesiaState *)0) {
        return;
    }
    if (st->magic != AP_AMNESIA_STATE_MAGIC || st->last_epoch != epoch) {
        ap_amnesia_init_state(st, epoch);
    }
    base_frames = (st->active != 0u) ? st->frames_remaining : 0u;
    next_frames = base_frames + AP_AMNESIA_DURATION_FRAMES;
    if (next_frames > AP_AMNESIA_MAX_FRAMES) {
        next_frames = AP_AMNESIA_MAX_FRAMES;
    }
    st->active = 1u;
    st->frames_remaining = next_frames;
    st->warning_stage = (next_frames <= AP_AMNESIA_WARN_FRAMES) ? 1u : 0u;
    st->last_clear_reason = AP_AMNESIA_CLEAR_NONE;
    st->trigger_count++;
}

static inline void ap_amnesia_step(
    volatile ApAmnesiaState *st,
    uint32_t epoch,
    uint16_t room,
    int8_t hp,
    uint8_t timer_tick_allowed
) {
    if (st == (volatile ApAmnesiaState *)0) {
        return;
    }
    if (st->magic != AP_AMNESIA_STATE_MAGIC) {
        ap_amnesia_init_state(st, epoch);
    }
    if (epoch == 0u || epoch != st->last_epoch) {
        ap_amnesia_clear_active(st, AP_AMNESIA_CLEAR_SESSION_RESET);
        st->last_epoch = epoch;
        return;
    }
    if (st->active == 0u) {
        return;
    }
    if (hp <= 0) {
        ap_amnesia_clear_active(st, AP_AMNESIA_CLEAR_DEATH);
        return;
    }
    if (ap_amnesia_is_boss_exempt_room(room) != 0u) {
        ap_amnesia_clear_active(st, AP_AMNESIA_CLEAR_BOSS_EXEMPT);
        return;
    }
    if (timer_tick_allowed == 0u) {
        return;
    }
    if (st->frames_remaining <= 1u) {
        ap_amnesia_clear_active(st, AP_AMNESIA_CLEAR_EXPIRED);
        return;
    }
    st->frames_remaining--;
    if (st->frames_remaining <= AP_AMNESIA_WARN_FRAMES) {
        st->warning_stage = 1u;
    }
}

static inline uint8_t ap_amnesia_should_block_ability(
    const volatile ApAmnesiaState *st,
    uint8_t is_local_p1,
    uint16_t room,
    uint8_t ability_id
) {
    if (is_local_p1 == 0u
            || st == (const volatile ApAmnesiaState *)0
            || st->magic != AP_AMNESIA_STATE_MAGIC
            || st->active == 0u
            || st->frames_remaining == 0u) {
        return 0u;
    }
    if (ability_id == 0u || ability_id > 31u) {
        return 0u;
    }
    if (ability_id == AP_AMNESIA_MASTER_ABILITY_ID && ap_amnesia_is_boss_exempt_room(room) != 0u) {
        return 0u;
    }
    return 1u;
}

static inline void ap_amnesia_record_blocked(volatile ApAmnesiaState *st, uint8_t ability_id) {
    if (st == (volatile ApAmnesiaState *)0) {
        return;
    }
    st->last_blocked_ability = ability_id;
    st->blocked_count++;
}

#endif
