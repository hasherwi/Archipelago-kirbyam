/* Native Phone battery capacity (0..3) & charge/spend gating for P1 Kirby (+0xDC). */
#include "battery.h"
/* Player 1 Kirby struct (gKirbys[0]) and its native battery counter (+0xDC). */
#define LOCAL_KIRBY KIRBY_EWRAM_KIRBYS
#define LOCAL_BYTE (LOCAL_KIRBY+0xDCu)
#define BATCTX AP_BATTERY_CONTEXT
_Static_assert(sizeof(struct ApBatteryContext)==20u, "battery RAM contract");
_Static_assert(KIRBY_TRANSPORT_PHONE_REQUEST+16u==KIRBY_TRANSPORT_BATTERY_CONTEXT, "Phone request boundary");
_Static_assert(KIRBY_TRANSPORT_BATTERY_CONTEXT+sizeof(struct ApBatteryContext)<=0x02040000u, "EWRAM boundary");
__attribute__((used, section(".apbatterycapconfig")))
const struct { char marker[8]; uint32_t enabled; uint32_t reserved; } gApBatteryCapacityConfig = {"APBAT02", 1u, 0u};

static AP_V11_EXT uint8_t in_tutorial(void) {
    uint16_t room = *(const volatile uint16_t *)(LOCAL_KIRBY + 0x60u);
    return (room >= 803u && room <= 805u) ? 1u : 0u;
}

AP_COPY_EXT void ap_battery_deactivate(void) { BATCTX->active=0u; BATCTX->epoch=0u; }
/* Called only by the actual Adventure start wrapper after native creation and
 * authenticated task/epoch publication. Reconnect and ownership never call it. */
AP_V11_EXT void ap_battery_start(void) {
    uint32_t start;
    ap_battery_deactivate();
    if (AP_PHONE_CONFIG_ENABLED!=1u || !ap_copy_room_epoch()) return;
    start = in_tutorial() ? 3u : ap_battery_upgrades_owned();
    if (start > 3u) start = 3u;
    BATCTX->cookie=AP_BATTERY_COOKIE; BATCTX->task=AP_COPY_CONTEXT->task;
    BATCTX->epoch=AP_COPY_CONTEXT->epoch; BATCTX->count=start;
    *(volatile uint8_t *)LOCAL_BYTE=(uint8_t)start; BATCTX->active=1u;
}
static AP_COPY_EXT uint32_t active(uintptr_t address) {
    uint32_t epoch;
    if (address!=LOCAL_BYTE || AP_PHONE_CONFIG_ENABLED!=1u) return 0u;
    if (BATCTX->cookie!=AP_BATTERY_COOKIE || BATCTX->active!=1u) {
        ap_battery_deactivate(); return 0u;
    }
    epoch=ap_copy_room_epoch();
    if (!epoch || BATCTX->epoch!=epoch || BATCTX->task!=AP_COPY_CONTEXT->task) {
        ap_battery_deactivate(); return 0u;
    }
    return 1u;
}
AP_V11_EXT uint32_t ap_battery_native(uintptr_t address, uint32_t operation) {
    uint32_t count, result, cap;
    uint32_t wide=active(address);
    count=wide ? BATCTX->count : *(volatile uint8_t *)address;
    if (!wide || in_tutorial()) {
        if (!ap_battery_change(count, operation, &result)) return count;
    } else {
        cap=ap_battery_upgrades_owned();
        if (!ap_battery_change_progressive(count, operation, cap, &result)) return count;
    }
    if (wide) BATCTX->count=result;
    *(volatile uint8_t *)address=(uint8_t)ap_battery_proxy(result);
    return ap_battery_proxy(result);
}
AP_V11_EXT uint32_t ap_battery_grant(uintptr_t kirby) {
    uint32_t result, cap;
    uintptr_t address=kirby+0xDCu;
    if (AP_PHONE_CONFIG_ENABLED!=1u) {
        ap_battery_native(address, AP_BATTERY_PICKUP); return 1u;
    }
    cap = ap_battery_upgrades_owned();
    if (!active(address) || !ap_battery_change_progressive(BATCTX->count, AP_BATTERY_GRANT, cap, &result)) return 0u;
    BATCTX->count=result; *(volatile uint8_t *)address=(uint8_t)ap_battery_proxy(result);
    return 1u;
}
AP_V11_EXT uint32_t ap_battery_sync_level(uint32_t target) {
    uint32_t cur, delta, next;
    if (AP_PHONE_CONFIG_ENABLED != 1u || !ap_copy_room_epoch()) return 0u;
    if (target > 3u) target = 3u;
    if (target == 0u) return 0u;
    cur = ap_battery_upgrades_owned();
    if (!ap_battery_set_upgrades(target)) return 0u;
    if (target > cur && active(LOCAL_BYTE) && !in_tutorial()) {
        delta = target - cur;
        next = BATCTX->count + delta;
        if (next > target) next = target;
        BATCTX->count = next;
        *(volatile uint8_t *)LOCAL_BYTE = (uint8_t)ap_battery_proxy(next);
    }
    return 1u;
}
AP_COPY_EXT uint32_t ap_battery_visible(uintptr_t address) {
    if (AP_PHONE_CONFIG_ENABLED != 1u || address != LOCAL_BYTE || BATCTX->active != 1u || in_tutorial()) {
        return *(volatile uint8_t *)address;
    }
    if (active(address) && !ap_phone_owned()) return 0u;
    return *(volatile uint8_t *)address;
}
