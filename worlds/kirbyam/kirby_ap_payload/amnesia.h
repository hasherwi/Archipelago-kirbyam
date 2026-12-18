#ifndef KIRBYAM_AMNESIA_H
#define KIRBYAM_AMNESIA_H

#include <stdint.h>
#include "amnesia_runtime_logic.h"

#define AP_AMNESIA_FX __attribute__((noinline, long_call, section(".aproomrandocode")))

AP_AMNESIA_FX void ap_amnesia_reset_state(void);
AP_AMNESIA_FX void ap_amnesia_poll(void);
AP_AMNESIA_FX uint8_t ap_trap_amnesia(void);
AP_AMNESIA_FX uint8_t ap_amnesia_filter_ability(const void *kirby, uint8_t ability_id);

#endif
