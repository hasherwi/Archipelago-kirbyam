/* Phone-a-Friend ownership & initiation gating (.apcopyinfo extension).
 * Base ROM keeps enabled=0; rom.py enables it per seed via PHONE_CONFIG_OFFSET. */
#include "phone.h"
#include "battery.h"
#include "phone_runtime_logic.h"
#define U32(a) (*(volatile uint32_t *)(a))
#define U16(a) (*(volatile uint16_t *)(a))
#define U8(a) (*(volatile uint8_t *)(a))
__attribute__((used,section(".apphoneinfo")))
const struct { char marker[8]; uint32_t enabled; } gApPhoneConfig = {"APPHN01", 0u};
AP_COPY_EXT uint32_t ap_phone_owned(void) {
    return (ap_battery_upgrades_owned() >= 1u || ap_copy_room_access_owned(AP_PHONE_OWNED)) ? 1u : 0u;
}
AP_COPY_EXT void ap_phone_poll_epoch(uint32_t epoch) {
    volatile struct ApPhoneContext *ctx = AP_PHONE_CONTEXT;
    volatile uint32_t *request = AP_PHONE_REQUEST;
    uint32_t phone_epoch = AP_PHONE_CONFIG_ENABLED == 1u ? epoch : 0u;
    ctx->epoch = 0u; /* Publish epoch last after the snapshot fields. */
    ctx->slot = phone_epoch ? AP_COPY_CONTEXT->slot : AP_COPY_INVALID_SLOT;
    ctx->owned = phone_epoch ? ap_battery_upgrades_owned() : 0u;
    ctx->cookie = AP_PHONE_COOKIE;
    if (!phone_epoch) {
        request[0] = 0u; request[2] = 0u; request[3] = 0u;
        return;
    }
    if (request[0]) {
        if (request[0] == phone_epoch && request[1] >= 1u && request[1] <= 3u
                && ap_battery_sync_level(request[1])) {
            ctx->owned = ap_battery_upgrades_owned();
            request[3] = ctx->owned; request[2] = phone_epoch;
        }
        request[0] = 0u;
    }
    if (AP_BATTERY_CONTEXT->active == 1u && AP_BATTERY_CONTEXT->epoch == phone_epoch) {
        uint16_t room = U16(KIRBY_EWRAM_KIRBYS + 0x60u);
        if (!(room >= 803u && room <= 805u) && AP_BATTERY_CONTEXT->count > ctx->owned) {
            AP_BATTERY_CONTEXT->count = ctx->owned;
            U8(KIRBY_EWRAM_KIRBYS + 0xDCu) = (uint8_t)ctx->owned;
        }
    }
    ctx->epoch = phone_epoch;
}
AP_COPY_EXT void ap_phone_poll(void) {
    ap_phone_poll_epoch(AP_PHONE_CONFIG_ENABLED == 1u ? ap_copy_room_epoch() : 0u);
}
AP_COPY_EXT uint32_t ap_phone_call_blocked(uintptr_t kirby) {
    return ap_phone_blocks_initiation(AP_PHONE_CONFIG_ENABLED,
        ap_copy_room_epoch(), ap_phone_owned(), kirby == KIRBY_EWRAM_KIRBYS,
        U16(kirby + 0x60u), U8(KIRBY_EWRAM_KIRBY_PARTNER_STATE), U8(KIRBY_EWRAM_NUM_KIRBYS));
}
