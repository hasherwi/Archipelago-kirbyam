/* Native Optional Ability Decay Mode and reusable clean ability-strip helper (#410). */
#include <stdint.h>

#include "generated_rom_symbols.h"
#include "copy_room.h"
#include "ability_decay.h"

#define AP_ABILITY_DECAY_STATE_PTR ((volatile ApAbilityDecayState *)KIRBY_TRANSPORT_ABILITY_DECAY_STATE)

_Static_assert(sizeof(ApAbilityDecayConfig) == 16u, "ApAbilityDecayConfig must be 16 bytes");
_Static_assert(sizeof(ApAbilityDecayState) == 40u, "ApAbilityDecayState must be 40 bytes");

__attribute__((used, section(".apabilitydecayconfig")))
const volatile ApAbilityDecayConfig gApAbilityDecayConfig = {
    AP_ABILITY_DECAY_MAGIC0,
    AP_ABILITY_DECAY_MAGIC1,
    AP_ABILITY_DECAY_MODE_OFF,
    0u,
    AP_ABILITY_DECAY_DEFAULT_TIMER,
    AP_ABILITY_DECAY_DEFAULT_TRANSITIONS,
    0u,
};

typedef void (*KirbyBoxFn)(void *, int32_t, int32_t, int32_t, int32_t);
typedef void (*KirbyVoidFn)(void *);
typedef void (*KirbyU8Fn)(uint8_t);
typedef void (*KirbySongFn)(uint16_t);

static AP_ABILITY_DECAY_FX uint8_t ap_hud_is_live(void) {
    uint32_t hud = *(const volatile uint32_t *)KIRBY_IWRAM_HUD_TASK;
    if (hud < 0x03000000u || hud >= 0x03007FECu || (hud & 3u) != 0u) {
        return 0u;
    }
    return (*(const volatile uint32_t *)(hud + 8u) == KIRBY_FN_HUD_TASK_MAIN_THUMB) ? 1u : 0u;
}

static AP_ABILITY_DECAY_FX uint8_t ap_gameplay_session_core_ready(
    uint32_t kirby,
    int8_t *out_hp,
    uint16_t *out_room
) {
    int8_t hp;
    uint16_t room;
    if (*(const volatile uint8_t *)KIRBY_EWRAM_CURRENT_PLAYER != 0u
            || *(const volatile uint8_t *)KIRBY_EWRAM_NUM_HUMAN_PLAYERS != 1u
            || (*(const volatile uint32_t *)KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS & 0x12u) != 0u
            || *(const volatile uint32_t *)(kirby + 0xCCu) == 0u) {
        return 0u;
    }
    hp = *(const volatile int8_t *)(kirby + 0x100u);
    room = *(const volatile uint16_t *)KIRBY_EWRAM_CURRENT_ROOM;
    if (hp <= 0 || room == 0u) {
        return 0u;
    }
    *out_hp = hp;
    *out_room = room;
    return 1u;
}

AP_ABILITY_DECAY_FX uint8_t ap_can_strip_kirby_ability(uint32_t kirby) {
    int8_t hp = 0;
    uint16_t room = 0u;
    uint16_t animation;
    uint32_t state;
    uint32_t collision;
    uint8_t ability;

    if (!ap_gameplay_session_core_ready(kirby, &hp, &room) || !ap_hud_is_live()) {
        return 0u;
    }
    if ((*(const volatile uint8_t *)KIRBY_IWRAM_PAUSE_FLAGS & 0x11u) != 0u) {
        return 0u;
    }
    if (*(const volatile uint16_t *)(kirby + 0x60u) != room) {
        return 0u;
    }
    animation = *(const volatile uint16_t *)(kirby + 0xD4u);
    if (animation == 39u || animation > 122u) {
        return 0u;
    }
    if ((*(const volatile uint8_t *)(kirby + 0x62u) & 0x10u) != 0u
            || *(const volatile uint32_t *)(kirby + 0x110u) != 0u
            || (*(const volatile uint32_t *)(kirby + 0x08u) & 0x03800B80u) != 0u
            || *(const volatile uint8_t *)(kirby + 0xDDu) != 0u) {
        return 0u;
    }

    ability = *(const volatile uint8_t *)(kirby + 0x103u);
    if (ap_ability_decay_is_exempt(ability, room) != 0u) {
        return 0u;
    }

    state = *(const volatile uint32_t *)(kirby + 0x78u);
    collision = *(const volatile uint32_t *)(kirby + 0x58u);
    if (ability == AP_ABILITY_ID_MINI && (collision & 0x400u) != 0u) {
        return 0u;
    }
    if (ability == AP_ABILITY_ID_UFO) {
        if (state != KIRBY_FN_KIRBY_UFO_HOVER_THUMB
                || (*(const volatile uint16_t *)(kirby + 0x118u) & 0xF3u) != 0u
                || (collision & 0x2400u) != 0u) {
            return 0u;
        }
        return 1u;
    }
    if (state == KIRBY_FN_KIRBY_GROUNDED_IDLE_THUMB
            || state == KIRBY_FN_KIRBY_GROUNDED_WALK_THUMB
            || state == KIRBY_FN_KIRBY_GROUNDED_RUN_THUMB
            || state == KIRBY_FN_KIRBY_AIRBORNE_FALL_THUMB
            || state == KIRBY_FN_KIRBY_WATER_SWIM_THUMB) {
        return 1u;
    }
    return 0u;
}

AP_ABILITY_DECAY_FX void ap_strip_kirby_ability(uint32_t kirby) {
    uint8_t old_ability = *(const volatile uint8_t *)(kirby + 0x103u);
    uint32_t collision = *(const volatile uint32_t *)(kirby + 0x58u);

    if (old_ability == AP_ABILITY_ID_MASTER) {
        *(volatile uint8_t *)KIRBY_EWRAM_MASTER_SWORD_FLAG = 0u;
    }
    *(volatile uint8_t *)(kirby + 0x103u) = 0u;
    *(volatile uint8_t *)(kirby + 0xDBu) = 0u;
    *(volatile uint32_t *)(kirby + 0x0Cu) &= ~3u;

    if (old_ability == AP_ABILITY_ID_MINI) {
        if (*(const volatile int8_t *)(kirby + 0x39u) == 3) {
            ((KirbyBoxFn)KIRBY_FN_KIRBY_SET_HURTBOX_THUMB)((void *)kirby, -7, 3, 5, 7);
        } else {
            ((KirbyBoxFn)KIRBY_FN_KIRBY_SET_HURTBOX_THUMB)((void *)kirby, -4, -2, 4, 7);
        }
        ((KirbyBoxFn)KIRBY_FN_KIRBY_SET_HITBOX_THUMB)((void *)kirby, -6, -5, 6, 7);
    }

    ((KirbyU8Fn)KIRBY_FN_HUD_LOAD_ABILITY_ICON_THUMB)(0u);
    ((KirbyU8Fn)KIRBY_FN_HUD_SHOW_ABILITY_BOX_THUMB)(2u);
    ((KirbyVoidFn)KIRBY_FN_HUD_RESET_ABILITY_TIMER_THUMB)((void *)kirby);

    ((KirbyVoidFn)KIRBY_FN_KIRBY_CLEANUP_ABILITY_OBJ_THUMB)((void *)kirby);
    ((KirbyVoidFn)KIRBY_FN_KIRBY_RELOAD_ABILITY_SPRITE_THUMB)((void *)kirby);
    ((KirbyU8Fn)KIRBY_FN_REFRESH_KIRBY_PALETTE_THUMB)(0u);

    if (old_ability == AP_ABILITY_ID_UFO) {
        if ((collision & 2u) != 0u) {
            ((KirbyVoidFn)KIRBY_FN_KIRBY_START_WATER_MOVEMENT_THUMB)((void *)kirby);
        } else if ((*(const volatile uint32_t *)(kirby + 0x08u) & 0x60u) != 0u) {
            ((KirbyVoidFn)KIRBY_FN_KIRBY_ENTER_AIRBORNE_FALL_THUMB)((void *)kirby);
        } else {
            ((KirbyVoidFn)KIRBY_FN_KIRBY_ENTER_GROUNDED_IDLE_THUMB)((void *)kirby);
        }
    }

    if ((*(const volatile uint32_t *)KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS & 0x10u) == 0u) {
        ((KirbySongFn)KIRBY_FN_M4A_SONG_NUM_START_THUMB)(0x81u);
    }
}

AP_ABILITY_DECAY_FX void ap_ability_decay_reset_state(void) {
    uint8_t mode = ap_ability_decay_config_valid(&gApAbilityDecayConfig)
        ? gApAbilityDecayConfig.mode
        : AP_ABILITY_DECAY_MODE_OFF;
    uint32_t limit = ap_ability_decay_configured_limit(&gApAbilityDecayConfig);
    ap_ability_decay_init_state(AP_ABILITY_DECAY_STATE_PTR, mode, limit, 0u, 0u);
}

AP_ABILITY_DECAY_FX void ap_ability_decay_poll(void) {
    uint32_t kirby = KIRBY_EWRAM_KIRBYS;
    volatile ApAbilityDecayState *st = AP_ABILITY_DECAY_STATE_PTR;
    uint32_t epoch = ap_copy_room_epoch();
    int8_t hp = 0;
    uint16_t current_room = 0u;
    uint16_t effective_room = 0u;
    uint8_t paused;
    uint8_t transitioning;
    uint8_t timer_tick_allowed = 0u;
    uint8_t can_strip;
    uint8_t curr_ability;

    if (!ap_ability_decay_config_valid(&gApAbilityDecayConfig)
            || gApAbilityDecayConfig.mode == AP_ABILITY_DECAY_MODE_OFF) {
        ap_ability_decay_step(&gApAbilityDecayConfig, st, epoch, 0u, 0, 0u, 0u, 0u, 0u);
        return;
    }

    if (!ap_gameplay_session_core_ready(kirby, &hp, &current_room)) {
        ap_ability_decay_step(&gApAbilityDecayConfig, st, epoch, 0u, 0, 0u, 0u, 0u, 0u);
        return;
    }

    if (!ap_hud_is_live()) {
        if (st->magic == AP_ABILITY_DECAY_STATE_MAGIC && epoch != st->last_epoch) {
            ap_ability_decay_step(&gApAbilityDecayConfig, st, epoch, 0u, 0, 0u, 0u, 0u, 0u);
        }
        return;
    }

    paused = ((*(const volatile uint8_t *)KIRBY_IWRAM_PAUSE_FLAGS & 0x11u) != 0u) ? 1u : 0u;
    effective_room = (*(const volatile uint16_t *)(kirby + 0x60u) == current_room)
        ? current_room
        : st->last_room;
    if (effective_room == 0u) {
        effective_room = current_room;
    }

    curr_ability = *(const volatile uint8_t *)(kirby + 0x103u);
    transitioning = *(const volatile uint8_t *)(kirby + 0xDDu);
    if (paused == 0u
            && transitioning == 0u
            && *(const volatile uint16_t *)(kirby + 0x60u) == current_room
            && (*(const volatile uint8_t *)(kirby + 0x62u) & 0x10u) == 0u
            && *(const volatile uint32_t *)(kirby + 0x110u) == 0u
            && (*(const volatile uint32_t *)(kirby + 0x08u) & 0x03800B80u) == 0u) {
        uint16_t animation = *(const volatile uint16_t *)(kirby + 0xD4u);
        if (animation != 39u && animation <= 122u) {
            timer_tick_allowed = 1u;
        }
    }

    can_strip = ap_can_strip_kirby_ability(kirby);
    if (ap_ability_decay_step(
            &gApAbilityDecayConfig,
            st,
            epoch,
            effective_room,
            hp,
            curr_ability,
            transitioning,
            timer_tick_allowed,
            can_strip
        ) != 0u) {
        ap_strip_kirby_ability(kirby);
    }
}
