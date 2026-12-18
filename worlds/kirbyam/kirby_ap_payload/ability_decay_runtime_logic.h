#ifndef KIRBYAM_ABILITY_DECAY_RUNTIME_LOGIC_H
#define KIRBYAM_ABILITY_DECAY_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_ABILITY_DECAY_MAGIC0 0x44415041u  /* "APAD" */
#define AP_ABILITY_DECAY_MAGIC1 0x00003130u  /* "01\0\0" */
#define AP_ABILITY_DECAY_STATE_MAGIC 0x31444141u  /* "AAD1" */

#define AP_ABILITY_DECAY_MODE_OFF 0u
#define AP_ABILITY_DECAY_MODE_TIMER 1u
#define AP_ABILITY_DECAY_MODE_TRANSITIONS 2u

#define AP_ABILITY_DECAY_FPS 60u
#define AP_ABILITY_DECAY_MIN_TIMER 10u
#define AP_ABILITY_DECAY_MAX_TIMER 300u
#define AP_ABILITY_DECAY_DEFAULT_TIMER 60u
#define AP_ABILITY_DECAY_MIN_TRANSITIONS 1u
#define AP_ABILITY_DECAY_MAX_TRANSITIONS 20u
#define AP_ABILITY_DECAY_DEFAULT_TRANSITIONS 5u

#define AP_ABILITY_ID_SLEEP 11u
#define AP_ABILITY_ID_UFO 14u
#define AP_ABILITY_ID_MINI 23u
#define AP_ABILITY_ID_MASTER 26u

typedef struct {
    uint32_t magic0;
    uint32_t magic1;
    uint8_t mode;
    uint8_t reserved;
    uint16_t timer_seconds;
    uint16_t transition_limit;
    uint16_t pad;
} ApAbilityDecayConfig;

typedef struct {
    uint32_t magic;
    uint8_t mode;
    uint8_t tracked_ability;
    uint8_t warning_stage;
    uint8_t pending_strip;
    uint32_t remaining_value;
    uint32_t configured_limit;
    uint32_t decay_event_counter;
    uint32_t last_decayed_ability;
    uint32_t last_decay_reason;
    uint16_t last_room;
    uint16_t reserved;
    uint32_t last_epoch;
    uint32_t reserved2;
} ApAbilityDecayState;

static inline uint8_t ap_ability_decay_config_valid(const volatile ApAbilityDecayConfig *cfg) {
    if (cfg == (const volatile ApAbilityDecayConfig *)0) {
        return 0u;
    }
    if (cfg->magic0 != AP_ABILITY_DECAY_MAGIC0 || cfg->magic1 != AP_ABILITY_DECAY_MAGIC1) {
        return 0u;
    }
    if (cfg->mode == AP_ABILITY_DECAY_MODE_OFF) {
        return 1u;
    }
    if (cfg->mode == AP_ABILITY_DECAY_MODE_TIMER) {
        return (cfg->timer_seconds >= AP_ABILITY_DECAY_MIN_TIMER
                && cfg->timer_seconds <= AP_ABILITY_DECAY_MAX_TIMER) ? 1u : 0u;
    }
    if (cfg->mode == AP_ABILITY_DECAY_MODE_TRANSITIONS) {
        return (cfg->transition_limit >= AP_ABILITY_DECAY_MIN_TRANSITIONS
                && cfg->transition_limit <= AP_ABILITY_DECAY_MAX_TRANSITIONS) ? 1u : 0u;
    }
    return 0u;
}

static inline uint32_t ap_ability_decay_configured_limit(const volatile ApAbilityDecayConfig *cfg) {
    if (!ap_ability_decay_config_valid(cfg)) {
        return 0u;
    }
    if (cfg->mode == AP_ABILITY_DECAY_MODE_TIMER) {
        return (uint32_t)cfg->timer_seconds * AP_ABILITY_DECAY_FPS;
    }
    if (cfg->mode == AP_ABILITY_DECAY_MODE_TRANSITIONS) {
        return (uint32_t)cfg->transition_limit;
    }
    return 0u;
}

static inline uint8_t ap_ability_decay_is_exempt(uint8_t ability, uint16_t room) {
    if (ability == 0u || ability == AP_ABILITY_ID_SLEEP) {
        return 1u;
    }
    if (ability == AP_ABILITY_ID_MASTER && room >= 909u && room <= 919u) {
        return 1u;
    }
    return 0u;
}

static inline uint8_t ap_ability_decay_warning_stage(
    uint8_t mode,
    uint32_t remaining,
    uint32_t configured_limit
) {
    if (remaining == 0u) {
        return 0u;
    }
    if (mode == AP_ABILITY_DECAY_MODE_TIMER) {
        if (remaining <= 5u * AP_ABILITY_DECAY_FPS) {
            uint32_t sec = 1u;
            while (sec < 5u && remaining > sec * AP_ABILITY_DECAY_FPS) {
                sec++;
            }
            if (sec * AP_ABILITY_DECAY_FPS < configured_limit) {
                return (uint8_t)sec;
            }
        }
        if (configured_limit >= 15u * AP_ABILITY_DECAY_FPS
                && remaining > 9u * AP_ABILITY_DECAY_FPS
                && remaining <= 10u * AP_ABILITY_DECAY_FPS) {
            return 10u;
        }
        return 0u;
    }
    if (mode == AP_ABILITY_DECAY_MODE_TRANSITIONS) {
        if (remaining <= 3u && (remaining < configured_limit || configured_limit == 1u)) {
            return (uint8_t)remaining;
        }
    }
    return 0u;
}

static inline void ap_ability_decay_clear_tracking(volatile ApAbilityDecayState *st, uint16_t room) {
    st->tracked_ability = 0u;
    st->warning_stage = 0u;
    st->pending_strip = 0u;
    st->remaining_value = 0u;
    st->last_room = room;
}

static inline void ap_ability_decay_init_state(
    volatile ApAbilityDecayState *st,
    uint8_t mode,
    uint32_t limit,
    uint16_t room,
    uint32_t epoch
) {
    st->magic = AP_ABILITY_DECAY_STATE_MAGIC;
    st->mode = mode;
    st->tracked_ability = 0u;
    st->warning_stage = 0u;
    st->pending_strip = 0u;
    st->remaining_value = 0u;
    st->configured_limit = limit;
    st->decay_event_counter = 0u;
    st->last_decayed_ability = 0u;
    st->last_decay_reason = 0u;
    st->last_room = room;
    st->reserved = 0u;
    st->last_epoch = epoch;
    st->reserved2 = 0u;
}

static inline uint8_t ap_ability_decay_step(
    const volatile ApAbilityDecayConfig *cfg,
    volatile ApAbilityDecayState *st,
    uint32_t epoch,
    uint16_t room,
    int8_t hp,
    uint8_t curr_ability,
    uint8_t transitioning_ability,
    uint8_t timer_tick_allowed,
    uint8_t can_strip
) {
    uint8_t mode;
    uint32_t limit;

    if (st == (volatile ApAbilityDecayState *)0) {
        return 0u;
    }
    if (!ap_ability_decay_config_valid(cfg) || cfg->mode == AP_ABILITY_DECAY_MODE_OFF) {
        if (st->magic != AP_ABILITY_DECAY_STATE_MAGIC || st->mode != AP_ABILITY_DECAY_MODE_OFF) {
            ap_ability_decay_init_state(st, AP_ABILITY_DECAY_MODE_OFF, 0u, 0u, epoch);
        } else {
            ap_ability_decay_clear_tracking(st, 0u);
            st->configured_limit = 0u;
        }
        return 0u;
    }

    mode = cfg->mode;
    limit = ap_ability_decay_configured_limit(cfg);
    if (st->magic != AP_ABILITY_DECAY_STATE_MAGIC
            || st->mode != mode
            || st->configured_limit != limit) {
        ap_ability_decay_init_state(st, mode, limit, room, epoch);
    }

    if (epoch != st->last_epoch) {
        ap_ability_decay_clear_tracking(st, room);
        st->last_epoch = epoch;
    }

    if (room == 0u || hp <= 0) {
        ap_ability_decay_clear_tracking(st, 0u);
        return 0u;
    }

    if (transitioning_ability != 0u || ap_ability_decay_is_exempt(curr_ability, room) != 0u) {
        ap_ability_decay_clear_tracking(st, room);
        return 0u;
    }

    if (st->tracked_ability != curr_ability) {
        st->tracked_ability = curr_ability;
        st->remaining_value = limit;
        st->pending_strip = 0u;
        st->last_room = room;
        st->warning_stage = ap_ability_decay_warning_stage(mode, limit, limit);
        return 0u;
    }

    if (mode == AP_ABILITY_DECAY_MODE_TIMER) {
        if (timer_tick_allowed != 0u && st->remaining_value > 0u) {
            st->remaining_value--;
        }
        if (st->remaining_value == 0u) {
            st->pending_strip = 1u;
        }
        st->last_room = room;
    } else if (mode == AP_ABILITY_DECAY_MODE_TRANSITIONS) {
        if (st->last_room != 0u && room != st->last_room) {
            st->last_room = room;
            if (st->remaining_value > 0u) {
                st->remaining_value--;
            }
            if (st->remaining_value == 0u) {
                st->pending_strip = 1u;
            }
        } else if (st->last_room == 0u) {
            st->last_room = room;
        }
    }

    st->warning_stage = ap_ability_decay_warning_stage(mode, st->remaining_value, limit);

    if (st->pending_strip != 0u && can_strip != 0u) {
        st->last_decayed_ability = (uint32_t)curr_ability;
        st->last_decay_reason = (uint32_t)mode;
        st->decay_event_counter++;
        ap_ability_decay_clear_tracking(st, room);
        return 1u;
    }

    return 0u;
}

#endif
