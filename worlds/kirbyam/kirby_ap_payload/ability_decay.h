#ifndef KIRBYAM_ABILITY_DECAY_H
#define KIRBYAM_ABILITY_DECAY_H

#include <stdint.h>
#include "ability_decay_runtime_logic.h"

#define AP_ABILITY_DECAY_FX __attribute__((noinline, long_call, section(".aproomrandocode")))

AP_ABILITY_DECAY_FX uint8_t ap_can_strip_kirby_ability(uint32_t kirby);
AP_ABILITY_DECAY_FX void ap_strip_kirby_ability(uint32_t kirby);
AP_ABILITY_DECAY_FX void ap_ability_decay_reset_state(void);
AP_ABILITY_DECAY_FX void ap_ability_decay_poll(void);

#endif
