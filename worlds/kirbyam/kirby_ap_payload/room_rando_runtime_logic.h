#ifndef KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H
#define KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_ROOM_RANDO_MAGIC 0x524D4150u /* "PAMR" */
#define AP_ROOM_RANDO_VERSION 1u
#define AP_ROOM_RANDO_MAX_CANNON_OVERRIDES 4u

#define AP_KIRBY_STRUCT_DEST_SPAWN_X_OFFSET 0x108u
#define AP_KIRBY_STRUCT_DEST_SPAWN_Y_OFFSET 0x10Au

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

static inline uint8_t ap_room_rando_is_enabled(const volatile ApRoomRandoConfig *cfg) {
    return (uint8_t)(
        cfg != 0
        && cfg->magic == AP_ROOM_RANDO_MAGIC
        && cfg->version == AP_ROOM_RANDO_VERSION
        && cfg->enabled != 0u
    );
}

static inline const ApCannonOverride *ap_room_rando_find_cannon_override(
    const volatile ApRoomRandoConfig *cfg,
    uint16_t source_room
) {
    uint8_t count;
    uint8_t i;
    if (!ap_room_rando_is_enabled(cfg)) {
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

/* Native cannon_launch sign-extends spawn_x/spawn_y as int8_t before storing
 * int16_t dest coordinates at kirby+0x108/+0x10A. Overwrite with zero-extended
 * uint8_t tile coordinates so rooms wider/taller than 127 tiles work safely. */
static inline void ap_room_rando_fixup_cannon_spawn(void *kirby, uint8_t spawn_x, uint8_t spawn_y) {
    uint8_t *base = (uint8_t *)kirby;
    *(volatile uint16_t *)(base + AP_KIRBY_STRUCT_DEST_SPAWN_X_OFFSET) = (uint16_t)spawn_x;
    *(volatile uint16_t *)(base + AP_KIRBY_STRUCT_DEST_SPAWN_Y_OFFSET) = (uint16_t)spawn_y;
}

#if defined(__arm__) && !defined(__linux__)
#define AP_ROOM_RANDO_RODATA __attribute__((section(".aproomrandodata")))
#else
#define AP_ROOM_RANDO_RODATA
#endif

/* Boss arenas and non-Rainbow Goal rooms in areas 2..9 must stay ungated when
 * returning to Rainbow Route, matching area_keys.py's _BOSS/_GOAL exclusion. */
static inline uint8_t ap_room_rando_is_excluded_rainbow_return_source(uint16_t source_room) {
    static const uint16_t excluded[21] AP_ROOM_RANDO_RODATA = {
        /* 8 Area Boss arenas */
        129u, 219u, 324u, 417u, 516u, 710u, 738u, 822u,
        /* 13 non-Rainbow Goal rooms */
        135u, 148u, 214u, 224u, 326u, 413u, 420u,
        526u, 531u, 547u, 622u, 745u, 825u,
    };
    uint8_t i;
    for (i = 0u; i < 21u; i++) {
        if (excluded[i] == source_room) {
            return 1u;
        }
    }
    return 0u;
}

#endif /* KIRBY_AP_ROOM_RANDO_RUNTIME_LOGIC_H */
