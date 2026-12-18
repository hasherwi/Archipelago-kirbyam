#ifndef KIRBYAM_GROUND_ITEM_H
#define KIRBYAM_GROUND_ITEM_H

#include <stdint.h>
#include "ground_item_runtime_logic.h"

#define AP_GROUND_ITEM_ENTRY_FX __attribute__((noinline, long_call, section(".apgrounditem_entry")))
#define AP_GROUND_ITEM_DRAW_FX __attribute__((noinline, long_call, section(".apgrounditem_draw")))
#define AP_GROUND_ITEM_HOOK_FX __attribute__((noinline, long_call, section(".apgrounditem_hook")))

AP_GROUND_ITEM_ENTRY_FX void ap_ground_item_init_state(void);
AP_GROUND_ITEM_ENTRY_FX void ap_ground_item_reset_state(void);
AP_GROUND_ITEM_DRAW_FX void ap_ground_item_redirect_object(const void *object, uint8_t before);
AP_GROUND_ITEM_ENTRY_FX uint8_t ap_ground_item_draw_sprite(void *sprite);

#endif
