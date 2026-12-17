/* Goal Game room entry/start/completion hooks and authenticated reward recording. */
#include "copy_room.h"
#include "goal_game_runtime_logic.h"
#include "battery.h"
#include "reward_art.h"
#define RUN ((volatile struct ApGoalRun *)AP_GOAL_RUN_ADDRESS)
_Static_assert(KIRBY_TRANSPORT_BATTERY_CONTEXT + sizeof(struct ApBatteryContext) <= AP_GOAL_RUN_ADDRESS, "Goal state overlaps Phone battery state");
_Static_assert(AP_GOAL_RUN_ADDRESS + sizeof(struct ApGoalRun) <= 0x02040000u, "Goal state exceeds EWRAM");
_Static_assert((AP_GOAL_FLAGS & AP_ACCESS_MASK) == 0u, "Goal flags overlap access permissions");
_Static_assert((AP_COPY_TAG & (AP_GOAL_FLAGS | AP_ACCESS_MASK)) == 0u, "Record tag overlaps flags");
#define KIRBY KIRBY_EWRAM_KIRBYS
#define U8(p) (*(volatile uint8_t *)(p))
#define U16(p) (*(volatile uint16_t *)(p))
#define U32(p) (*(volatile uint32_t *)(p))
__attribute__((used, section(".apgoalinfo")))
const uint8_t gApGoalInfo[8] = {'A','P','G','O','A','L','3',0};

AP_COPY_EXT void ap_goal_poll_epoch(uint32_t epoch) {
    ap_goal_validate(RUN, epoch, U16(KIRBY + 0x60u), U8(KIRBY + 0x100u) != 0u);
}

AP_COPY_EXT void ap_goal_poll(void) {
    ap_goal_poll_epoch(ap_copy_room_epoch());
}

/* Preserve the exact consumed door pointer before native transition clears it.
 * Only the single local human can establish an origin; AI follows are ignored. */
AP_COPY_EXT void ap_goal_transition(void *kirby) {
    uint32_t k = (uint32_t)kirby;
    uint16_t source = U16(k + 0x60u);
    uint32_t door = U32(k + 0x10Cu);
    uint8_t physical = (U16(k + 0x58u) & 0x4000u) && (U8(k + 0x62u) & 0x10u);
    uint32_t epoch = ap_copy_room_epoch();
    ((void (*)(void *))KIRBY_FN_GOAL_DOORWAY_TRANSITION_THUMB)(kirby);
    if (k != KIRBY) return;
    ap_goal_enter(RUN, epoch == ap_copy_room_epoch() ? epoch : 0u,
                  physical ? door : 0u, source, U16(k + 0x60u));
}

AP_COPY_EXT void ap_goal_start_callback(void *star) {
    uint32_t s = (uint32_t)star;
    ap_goal_poll();
    ap_goal_start(RUN, ap_copy_room_epoch(), U16(KIRBY + 0x60u), s,
                  (U8(s + 0xB5u) & 1u) && U16(s + 0x60u) == U16(KIRBY + 0x60u));
    ((void (*)(void *))KIRBY_FN_GOAL_START_CALLBACK_THUMB)(star);
}

AP_COPY_EXT void ap_goal_landed_callback(void *star) {
    uint32_t s = (uint32_t)star;
    uint32_t bit;
    ap_goal_poll();
    ((void (*)(void *))KIRBY_FN_GOAL_LANDED_CALLBACK_THUMB)(star);
    /* Native completion has finished the landing delay and launched the return
     * sequence. Zero prizes use this same event; no score threshold exists. */
    bit = ap_goal_complete(RUN, ap_copy_room_epoch(), U16(KIRBY + 0x60u), s,
            (U8(s + 0xB5u) & 1u) && U16(s + 0x60u) == U16(KIRBY + 0x60u),
            U32(s + 0x78u) == KIRBY_FN_GOAL_RETURN_CALLBACK_THUMB);
    if (bit < 16u && ap_copy_room_complete_goal(bit)) {
        ap_show_player_reward_gem(U16(KIRBY + 0x60u),
            1u + ap_reward_art_for_key(AP_REWARD_KEY(AP_REWARD_GOAL, bit)));
    }
}
