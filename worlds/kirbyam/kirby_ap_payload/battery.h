#ifndef KIRBYAM_BATTERY_H
#define KIRBYAM_BATTERY_H
#include "phone.h"
#include "battery_runtime_logic.h"
struct ApBatteryContext { uint32_t cookie, task, epoch, count, active; };
#define AP_BATTERY_CONTEXT ((volatile struct ApBatteryContext *)KIRBY_TRANSPORT_BATTERY_CONTEXT)
#define AP_BATTERY_COOKIE 0x42415431u
#define AP_BATTERY_CAP_CONFIG_ADDR KIRBY_EXT_BATTERY_CAPACITY_CONFIG
#define AP_BATTERY_CAP_MAGIC_LO 0x41425041u
#define AP_BATTERY_CAP_MAGIC_HI 0x00323054u
#define AP_BATTERY_CAP_CONFIG_ENABLED                                                                    \
    ((*(const volatile uint32_t *)AP_BATTERY_CAP_CONFIG_ADDR == AP_BATTERY_CAP_MAGIC_LO                \
      && *(const volatile uint32_t *)(AP_BATTERY_CAP_CONFIG_ADDR + 4u) == AP_BATTERY_CAP_MAGIC_HI)     \
         ? *(const volatile uint32_t *)(AP_BATTERY_CAP_CONFIG_ADDR + 8u)                               \
         : 0u)
AP_V11_EXT void ap_battery_start(void);
AP_COPY_EXT void ap_battery_deactivate(void);
AP_V11_EXT uint32_t ap_battery_native(uintptr_t byte_address, uint32_t operation);
AP_V11_EXT uint32_t ap_battery_grant(uintptr_t kirby);
AP_V11_EXT uint32_t ap_battery_sync_level(uint32_t target);
AP_COPY_EXT uint32_t ap_battery_visible(uintptr_t byte_address);
#endif
