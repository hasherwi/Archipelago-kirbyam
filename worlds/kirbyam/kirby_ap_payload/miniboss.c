/* Native Optional Mini-Boss Defeat Checks handler (#1149). */
#include <stdint.h>

#include "generated_rom_symbols.h"
#include "copy_room.h"
#include "reward_art.h"
#include "reward_art_config.h"
#include "miniboss_runtime_logic.h"

__attribute__((used, aligned(4), section(".apminibossconfig")))
const volatile uint32_t gApMinibossConfig = AP_MINIBOSS_CONFIG_OFF;

AP_V11_EXT __attribute__((used)) void ap_on_miniboss_defeat(void *object) {
    ((void (*)(void *))KIRBY_FN_MINIBOSS_DEFEAT_THUMB)(object);
    if (!object || !ap_miniboss_checks_is_enabled(gApMinibossConfig)) {
        return;
    }
    const uint8_t *obj = (const uint8_t *)object;
    uint32_t tmpl_addr = *(const volatile uint32_t *)(obj + 0xB0u);
    if (tmpl_addr < 0x08000000u || tmpl_addr >= 0x0A000000u) {
        return;
    }
    const uint8_t *tmpl = (const uint8_t *)(uintptr_t)tmpl_addr;
    uint16_t obj_room = *(const volatile uint16_t *)(obj + 0x60u);
    uint16_t p1_room = *(const volatile uint16_t *)(KIRBY_EWRAM_KIRBYS + 0x60u);
    uint8_t species = obj[0x82u];
    uint8_t state_bank = tmpl[2];
    uint8_t state_bit = tmpl[3];
    uint8_t check_bit = 0u;
    if (!ap_miniboss_match_encounter(obj_room, p1_room, species, state_bank, state_bit, &check_bit)) {
        return;
    }
    if (!ap_copy_room_complete_miniboss(check_bit)) {
        return;
    }
    uint8_t art = ap_reward_art_for_key(AP_REWARD_KEY(AP_REWARD_MINIBOSS, check_bit));
    ap_show_player_reward_gem(obj_room, (uint16_t)(art + 1u));
}
