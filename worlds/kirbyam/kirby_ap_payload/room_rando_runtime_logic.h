#ifndef KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H
#define KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_ROOM_RANDO_MAGIC 0x524D4150u /* "PAMR" */
#define AP_ROOM_RANDO_VERSION 1u
#define AP_ROOM_RANDO_MAX_CANNON_OVERRIDES 4u

typedef struct __attribute__((packed)) {
    uint16_t source_room;
    uint16_t dest_room;
    uint8_t spawn_x;
    uint8_t spawn_y;
    uint16_t flags;
} ApCannonOverride;

typedef struct __attribute__((packed)) {
    uint32_t magic;
    uint16_t version;
    uint8_t enabled;
    uint8_t cannon_override_count;
    ApCannonOverride cannon_overrides[AP_ROOM_RANDO_MAX_CANNON_OVERRIDES];
} ApRoomRandoConfig;

static inline const ApCannonOverride *ap_room_rando_find_cannon_override(
    const volatile ApRoomRandoConfig *cfg,
    uint16_t source_room
) {
    uint8_t count;
    uint8_t i;
    if (cfg == 0 || cfg->magic != AP_ROOM_RANDO_MAGIC
        || cfg->version != AP_ROOM_RANDO_VERSION || cfg->enabled == 0u) {
        return 0;
    }
    count = cfg->cannon_override_count;
    if (count > AP_ROOM_RANDO_MAX_CANNON_OVERRIDES) {
        count = AP_ROOM_RANDO_MAX_CANNON_OVERRIDES;
    }
    for (i = 0u; i < count; i++) {
        if (cfg->cannon_overrides[i].source_room == source_room) {
            return (const ApCannonOverride *)&cfg->cannon_overrides[i];
        }
    }
    return 0;
}

#endif /* KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H */
