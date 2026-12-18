/* Native Amnesia Trap handler, timer, and copy-ability block (#1209). */
#include <stdint.h>

#include "generated_rom_symbols.h"
#include "copy_room.h"
#include "ability_decay.h"
#include "amnesia.h"

#define AP_AMNESIA_STATE_PTR ((volatile ApAmnesiaState *)KIRBY_TRANSPORT_AMNESIA_STATE)

__attribute__((used, section(".apamnesiainfo")))
const uint8_t gApAmnesiaInfo[4] = {'A', 'P', 'A', '1'};

typedef void (*AmnesiaHudU8Fn)(uint8_t);
typedef void (*AmnesiaSongFn)(uint16_t);

static AP_AMNESIA_FX uint8_t ap_amnesia_hud_is_live(void) {
    uint32_t hud = *(const volatile uint32_t *)KIRBY_IWRAM_HUD_TASK;
    if (hud < 0x03000000u || hud >= 0x03007FECu || (hud & 3u) != 0u) {
        return 0u;
    }
    return (*(const volatile uint32_t *)(hud + 8u) == KIRBY_FN_HUD_TASK_MAIN_THUMB) ? 1u : 0u;
}

static AP_AMNESIA_FX uint8_t ap_amnesia_session_task_ready(uint32_t kirby) {
    if (*(const volatile uint8_t *)KIRBY_EWRAM_CURRENT_PLAYER != 0u
            || *(const volatile uint8_t *)KIRBY_EWRAM_NUM_HUMAN_PLAYERS != 1u
            || (*(const volatile uint32_t *)KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS & 0x12u) != 0u
            || *(const volatile uint32_t *)(kirby + 0xCCu) == 0u) {
        return 0u;
    }
    return 1u;
}

static AP_AMNESIA_FX uint8_t ap_amnesia_is_neutral_state(uint32_t kirby, uint16_t room) {
    uint16_t animation;
    uint32_t state;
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
    state = *(const volatile uint32_t *)(kirby + 0x78u);
    if (state == KIRBY_FN_KIRBY_GROUNDED_IDLE_THUMB
            || state == KIRBY_FN_KIRBY_GROUNDED_WALK_THUMB
            || state == KIRBY_FN_KIRBY_GROUNDED_RUN_THUMB
            || state == KIRBY_FN_KIRBY_AIRBORNE_FALL_THUMB
            || state == KIRBY_FN_KIRBY_WATER_SWIM_THUMB) {
        return 1u;
    }
    return 0u;
}

static AP_AMNESIA_FX void ap_amnesia_play_cue(void) {
    if (ap_amnesia_hud_is_live() != 0u) {
        ((AmnesiaHudU8Fn)KIRBY_FN_HUD_LOAD_ABILITY_ICON_THUMB)(0u);
        ((AmnesiaHudU8Fn)KIRBY_FN_HUD_SHOW_ABILITY_BOX_THUMB)(2u);
    }
    if ((*(const volatile uint32_t *)KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS & 0x10u) == 0u) {
        ((AmnesiaSongFn)KIRBY_FN_M4A_SONG_NUM_START_THUMB)(0x81u);
    }
}

AP_AMNESIA_FX void ap_amnesia_reset_state(void) {
    ap_amnesia_init_state(AP_AMNESIA_STATE_PTR, 0u);
}

AP_AMNESIA_FX void ap_amnesia_poll(void) {
    uint32_t kirby = KIRBY_EWRAM_KIRBYS;
    volatile ApAmnesiaState *st = AP_AMNESIA_STATE_PTR;
    uint32_t epoch = ap_copy_room_epoch();
    int8_t hp;
    uint16_t room;
    uint8_t timer_tick_allowed = 0u;

    if (epoch == 0u || ap_amnesia_session_task_ready(kirby) == 0u) {
        ap_amnesia_step(st, 0u, 0u, 0, 0u);
        return;
    }

    hp = *(const volatile int8_t *)(kirby + 0x100u);
    room = *(const volatile uint16_t *)KIRBY_EWRAM_CURRENT_ROOM;
    if (hp <= 0) {
        ap_amnesia_step(st, epoch, room, hp, 0u);
        return;
    }
    if (room == 0u) {
        ap_amnesia_step(st, 0u, 0u, hp, 0u);
        return;
    }
    if (ap_amnesia_hud_is_live() == 0u) {
        ap_amnesia_step(st, epoch, room, hp, 0u);
        return;
    }

    if ((*(const volatile uint8_t *)KIRBY_IWRAM_PAUSE_FLAGS & 0x11u) == 0u
            && *(const volatile uint8_t *)(kirby + 0xDDu) == 0u
            && *(const volatile uint16_t *)(kirby + 0x60u) == room
            && (*(const volatile uint8_t *)(kirby + 0x62u) & 0x10u) == 0u
            && *(const volatile uint32_t *)(kirby + 0x110u) == 0u
            && (*(const volatile uint32_t *)(kirby + 0x08u) & 0x03800B80u) == 0u) {
        uint16_t animation = *(const volatile uint16_t *)(kirby + 0xD4u);
        if (animation != 39u && animation <= 122u) {
            timer_tick_allowed = 1u;
        }
    }

    ap_amnesia_step(st, epoch, room, hp, timer_tick_allowed);
}

AP_AMNESIA_FX uint8_t ap_trap_amnesia(void) {
    uint32_t kirby = KIRBY_EWRAM_KIRBYS;
    uint32_t epoch = ap_copy_room_epoch();
    int8_t hp;
    uint16_t room;
    uint8_t ability;

    if (epoch == 0u || ap_amnesia_session_task_ready(kirby) == 0u || ap_amnesia_hud_is_live() == 0u) {
        return 0u;
    }
    if ((*(const volatile uint8_t *)KIRBY_IWRAM_PAUSE_FLAGS & 0x11u) != 0u) {
        return 0u;
    }
    hp = *(const volatile int8_t *)(kirby + 0x100u);
    room = *(const volatile uint16_t *)KIRBY_EWRAM_CURRENT_ROOM;
    if (hp <= 0 || room == 0u || ap_amnesia_is_boss_exempt_room(room) != 0u) {
        return 0u;
    }
    if (*(const volatile uint16_t *)(kirby + 0x60u) != room) {
        return 0u;
    }

    ability = *(const volatile uint8_t *)(kirby + 0x103u);
    if (ability != 0u) {
        if (ap_can_strip_kirby_ability(kirby) == 0u) {
            return 0u;
        }
        ap_strip_kirby_ability(kirby);
    } else {
        if (ap_amnesia_is_neutral_state(kirby, room) == 0u) {
            return 0u;
        }
        ap_amnesia_play_cue();
    }

    ap_amnesia_activate(AP_AMNESIA_STATE_PTR, epoch);
    return 1u;
}

AP_AMNESIA_FX uint8_t ap_amnesia_filter_ability(const void *kirby, uint8_t ability_id) {
    uint8_t is_local_p1 = ((uintptr_t)kirby == (uintptr_t)KIRBY_EWRAM_KIRBYS) ? 1u : 0u;
    uint16_t room = *(const volatile uint16_t *)KIRBY_EWRAM_CURRENT_ROOM;
    volatile ApAmnesiaState *st = AP_AMNESIA_STATE_PTR;

    if (ap_amnesia_should_block_ability(st, is_local_p1, room, ability_id) == 0u) {
        return ability_id;
    }
    ap_amnesia_record_blocked(st, ability_id);
    ap_amnesia_play_cue();
    return 0u;
}
