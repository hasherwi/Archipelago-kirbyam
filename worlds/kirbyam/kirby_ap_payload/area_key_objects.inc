/* Native object lifecycle integration (parameterized via generated_rom_symbols.h).
 * No AP object registry or saved pointers: native spawn slots remain authoritative
 * for presence and consumption. */
/* Patch builder fills this reserved ROM table from verified native metadata.
 * Variant 11 adds only the four wood OAM pieces; retail variants stay intact. */
const uint8_t gApHubBoardSpriteData[776]
    __attribute__((used, aligned(4), section(".aphubboards"))) = "APBRD01";
/* Central Circle's original outgoing warp has no decoration object. The
 * builder copies its verified object list and adds this one template. */
#define AP_STARTING_MIRROR_TEMPLATE_OFFSET (13u * 0x24u)
const uint8_t gApStartingMirrorObjectData[524]
    __attribute__((used, aligned(4), section(".aphubboards"))) = "APMIR01";
#define AP_STARTING_MIRROR_TEMPLATE ((uint32_t)(gApStartingMirrorObjectData + AP_STARTING_MIRROR_TEMPLATE_OFFSET))

#define AP_HUB_BOARD_VARIANT 11u
#define AREA_OBJECT_EXT __attribute__((used, noinline, long_call, section(".aphub")))
#define OBJ_U8(p, o) (*(volatile uint8_t*)((uint32_t)(p) + (o)))
#define OBJ_U16(p, o) (*(volatile uint16_t*)((uint32_t)(p) + (o)))
#define OBJ_U32(p, o) (*(volatile uint32_t*)((uint32_t)(p) + (o)))
#define OBJ_S32(p, o) (*(volatile int32_t*)((uint32_t)(p) + (o)))
typedef void (*AreaObjectVoidFn)(void);
typedef uint32_t (*AreaObjectSlotFn)(uint32_t, uint32_t, uint32_t);
#define AREA_NATIVE_SLOT ((AreaObjectSlotFn)KIRBY_FN_CHECK_SPAWN_SLOT_THUMB)

/* Invoked only after the native spawn-slot predicate returned zero. */
AREA_OBJECT_EXT uint32_t ap_area_key_spawn_blocked(uint32_t template, uint32_t level) {
    if (template == AP_STARTING_MIRROR_TEMPLATE)
        return !ap_is_starting_mirror(OBJ_U16(level, 0x5F8u), 101u)
            || ap_transition_allowed(801u, 101u);

    if (OBJ_U8(template, 0) != 1u || OBJ_U8(template, 0xCu) != 0x84u) return 0u;
    return !ap_transition_allowed(OBJ_U16(level, 0x5F8u), OBJ_U16(template, 0x1Eu));
}

static __attribute__((noinline, section(".aphub"))) uint32_t ap_area_current_object(void) {
    uint32_t task = *(volatile uint32_t*)KIRBY_IWRAM_CURRENT_TASK;
    uint32_t offset = OBJ_U16(task, 6u);
    return (OBJ_U16(task, 0x12u) & 0x10u) ? 0x02000000u + (offset << 2) : 0x03000000u + offset;
}

AREA_OBJECT_EXT void ap_area_warp_star_main(void) {
    uint32_t obj = ap_area_current_object();
    /* Never free a transport that already owns passengers. Existing boarding
     * guards reject new passengers; retire it once native flight cleanup ends. */
    if (!(OBJ_U32(obj, 8u) & 0x1000u) && OBJ_U8(obj, 0xB5u) == 0u
        && !ap_transition_allowed(OBJ_U16(obj, 0x60u), OBJ_U16(obj, 0xBEu))) {
        /* Destroy through the native destructor: releases VRAM, room-object
         * registration and the spawn slot. Do not flag an ordinary death. */
        OBJ_U32(obj, 8u) |= 0x1000u;
        ((void (*)(void*))KIRBY_FN_TASK_DESTROY_THUMB)((void*)*(volatile uint32_t*)KIRBY_IWRAM_CURRENT_TASK);
        return;
    }
    ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
}

/* Native movement spawners scan only newly exposed screen strips. Recheck
 * eligible keyed stars in the current viewport even if the player is still.
 * This deliberately does not rescan enemies or modify any native slot bits. */
static __attribute__((noinline, section(".aphub"))) void ap_area_spawn_check_template(
    uint8_t player,
    uint32_t level,
    uint16_t room,
    uint32_t template,
    int32_t left,
    int32_t top
) {
    if (OBJ_U8(template, 0u) == 1u && OBJ_U8(template, 0xCu) == 0x84u
        && ap_is_keyed_inter_area_edge(room, OBJ_U16(template, 0x1Eu))
        && !ap_area_key_spawn_blocked(template, level)
        && !AREA_NATIVE_SLOT(OBJ_U8(template, 2u), OBJ_U8(template, 3u), OBJ_U8(level, 0x65Eu))) {
        int32_t x = (int16_t)OBJ_U16(template, 6u) >> 4;
        int32_t y = (int16_t)OBJ_U16(template, 8u) >> 4;
        if ((OBJ_U8(template, 5u) & 1u) || (left <= x && x < left + 0x16 && top <= y && y < top + 0x11)) {
            ((void* (*)(uint8_t, void*))KIRBY_FN_SPAWN_OBJECT_TEMPLATE_THUMB)(player, (void*)template);
        }
    }
}

AREA_OBJECT_EXT void ap_area_spawn_main(void) {
    uint8_t player, count = *(volatile uint8_t*)KIRBY_NUM_HUMAN_PLAYERS_ADDR;
    ((AreaObjectVoidFn)KIRBY_FN_OBJECT_SPAWNER_MAIN_THUMB)();
    if (!ap_area_keys_enabled() || count > 4u) return;
    if (count == 1u) {
        uint32_t level = KIRBY_LEVEL_INFO_BASE_ADDR;
        uint16_t room = OBJ_U16(level, 0x5F8u);
        uint32_t template_base;
        volatile struct ApPerfCache *cache;
        uint32_t epoch;
        int32_t left, top;
        if (room == 0xFFFFu) return;
        template_base = OBJ_U32(OBJ_U32(level, 0x1E4u), 0u);
        cache = ap_perf_cache();
        epoch = AP_COPY_CONTEXT->epoch;
        if (cache->area_spawn_scanned && cache->area_spawn_epoch == epoch
            && cache->area_spawn_room == room
            && cache->area_spawn_template_base == template_base) {
            uint8_t star_count = cache->area_spawn_star_count;
            if (star_count == 0u) return;
            if (star_count <= 4u) {
                left = ((OBJ_S32(level, 0xCu) + OBJ_S32(level, 0x1Cu)) >> 12) - 3;
                top = ((OBJ_S32(level, 0x10u) + OBJ_S32(level, 0x20u)) >> 12) - 3;
                for (uint8_t i = 0u; i < star_count; ++i) {
                    ap_area_spawn_check_template(0u, level, room, cache->area_spawn_star_ptrs[i], left, top);
                }
                return;
            }
        } else {
            uint32_t template = template_base, remaining = 512u;
            uint8_t star_count = 0u;
            left = ((OBJ_S32(level, 0xCu) + OBJ_S32(level, 0x1Cu)) >> 12) - 3;
            top = ((OBJ_S32(level, 0x10u) + OBJ_S32(level, 0x20u)) >> 12) - 3;
            while (OBJ_U8(template, 1u) && remaining--) {
                uint8_t size = OBJ_U8(template, 1u);
                if (size < 0x24u) break;
                if (OBJ_U8(template, 0u) == 1u && OBJ_U8(template, 0xCu) == 0x84u
                    && ap_is_keyed_inter_area_edge(room, OBJ_U16(template, 0x1Eu))) {
                    if (star_count < 4u) {
                        cache->area_spawn_star_ptrs[star_count] = template;
                    }
                    star_count = star_count < 5u ? (uint8_t)(star_count + 1u) : 5u;
                    ap_area_spawn_check_template(0u, level, room, template, left, top);
                }
                template += size;
            }
            cache->area_spawn_epoch = epoch;
            cache->area_spawn_room = room;
            cache->area_spawn_template_base = template_base;
            cache->area_spawn_star_count = star_count;
            cache->area_spawn_scanned = 1u;
            return;
        }
    }
    for (player = 0; player < count; ++player) {
        uint32_t level = KIRBY_LEVEL_INFO_BASE_ADDR + player * KIRBY_LEVEL_INFO_STRIDE;
        uint16_t room = OBJ_U16(level, 0x5F8u);
        uint32_t template, remaining = 512u;
        int32_t left, top;
        if (room == 0xFFFFu) continue;
        template = OBJ_U32(OBJ_U32(level, 0x1E4u), 0u);
        left = ((OBJ_S32(level, 0xCu) + OBJ_S32(level, 0x1Cu)) >> 12) - 3;
        top = ((OBJ_S32(level, 0x10u) + OBJ_S32(level, 0x20u)) >> 12) - 3;
        while (OBJ_U8(template, 1u) && remaining--) {
            uint8_t size = OBJ_U8(template, 1u);
            if (size < 0x24u) break;
            ap_area_spawn_check_template(player, level, room, template, left, top);
            template += size;
        }
    }
}

static inline uint32_t ap_mirror_cache_keys(void) {
    uint32_t cookie_ok = (AP_MAILBOX_INIT_COOKIE == AP_MAILBOX_INIT_COOKIE_VALUE) ? 1u : 0u;
    return AP_AREA_KEY_BITFIELD_RUNTIME
        ^ (*(const volatile uint32_t *)(KIRBY_EWRAM_WORLD_PROPS_AUTH_RECORD + 16u) << 16)
        ^ (*(const volatile uint32_t *)KIRBY_EWRAM_WORLD_PROPS_COPY_ROOM_WORD << 24)
        ^ (cookie_ok << 31);
}

static AREA_OBJECT_EXT volatile struct ApMirrorCacheSlot *ap_mirror_cache_slot(
    uint32_t obj,
    uint16_t room
) {
    volatile struct ApPerfCache *cache = ap_perf_cache();
    uint32_t epoch = AP_COPY_CONTEXT->epoch;
    uint32_t keys = ap_mirror_cache_keys();
    if (cache->mirror_sig_epoch != epoch
        || cache->mirror_sig_keys != keys
        || cache->mirror_sig_room != room) {
        cache->mirror_sig_epoch = epoch;
        cache->mirror_sig_keys = keys;
        cache->mirror_sig_room = room;
        uint32_t i = 0u;
        while (i < 16u) {
            cache->mirror_slots[i++].obj = 0u;
        }
    }
    return &cache->mirror_slots[((obj >> 5) ^ (obj >> 9)) & 15u];
}

static inline uint32_t ap_area_mirror_b8(uint32_t obj, uint32_t effect) {
    uint32_t b8 = (uint32_t)OBJ_U16(obj, 0xBEu)
        | ((uint32_t)(OBJ_U16(obj, 0xC0u) & 2u) << 16);
    if (effect != 0u) {
        b8 ^= ((uint32_t)OBJ_U16(effect, 0x18u) << 8)
            ^ ((uint32_t)OBJ_U8(effect, 0x26u) << 24);
    }
    return b8;
}

AREA_OBJECT_EXT void ap_area_mirror_main(void) {
    uint32_t obj = ap_area_current_object();
    uint16_t source = OBJ_U16(obj, 0x60u);
    uint32_t effect = OBJ_U32(obj, 0xB4u);
    uint32_t state = (OBJ_U32(obj, 8u) & 0x1000u)
        | ((uint32_t)OBJ_U8(obj, 0x56u) << 1)
        | ((uint32_t)OBJ_U16(obj, 0xBCu) << 16);
    uint32_t b8 = ap_area_mirror_b8(obj, effect);
    volatile struct ApMirrorCacheSlot *cache_slot = ap_mirror_cache_slot(obj, source);
    if (cache_slot->obj == obj && cache_slot->state == state
        && cache_slot->b4 == effect && cache_slot->b8 == b8) {
        ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
        return;
    }
    uint8_t player = OBJ_U8(obj, 0x56u);
    uint16_t x = OBJ_U16(obj, 0xBCu), y = OBJ_U16(obj, 0xBEu);
    /* Only touch an existing, natively enabled transition decoration. Inactive
     * collision tiles and consumed/session-controlled mirrors remain native. */
    if (player < 4u && !(OBJ_U32(obj, 8u) & 0x1000u)
        && (KIRBY_COLLISION_ATTRIBUTES[KIRBY_GET_COLLISION_TILE_FN(player, x, y)] & 0x4000u)) {
        uint32_t tile = (uint32_t)KIRBY_SPECIAL_TILE_FN(player, x, y);
        uint16_t dest = ap_transition_route_destination(source, OBJ_U16(tile, 8u), OBJ_U8(tile, 0xAu), OBJ_U8(tile, 0xBu));
        if (effect && (ap_is_starting_mirror(source, dest) || ap_is_keyed_inter_area_edge(source, dest))) {
            uint8_t open = ap_transition_allowed(source, dest);
            uint8_t variant = open ? ((OBJ_U16(OBJ_U32(obj, 0xB0u), 0x22u) & 0x100u) ? 9u : 2u) : 6u;
            if (OBJ_U16(effect, 0x18u) != 0x294u || OBJ_U8(effect, 0x26u) != variant) {
                OBJ_U16(effect, 0x18u) = 0x294u;
                OBJ_U8(effect, 0x26u) = variant;
                OBJ_U8(effect, 0x27u) = 0xFFu;
            }
            OBJ_U16(obj, 0xC0u) = (OBJ_U16(obj, 0xC0u) & ~2u) | (open ? 2u : 0u);
        }
    }
    effect = OBJ_U32(obj, 0xB4u);
    cache_slot->obj = obj;
    cache_slot->state = state;
    cache_slot->b4 = effect;
    cache_slot->b8 = ap_area_mirror_b8(obj, effect);
    ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
}

static AREA_OBJECT_EXT void ap_area_board_update(uint32_t effect, uint32_t obj, int32_t board_y) {
    OBJ_U16(effect, 6u) &= ~1u;
    OBJ_U32(effect, 0x34u) = OBJ_U32(obj, 0x40u);
    OBJ_S32(effect, 0x38u) = board_y;
    OBJ_U16(effect, 0x20u) = 0x780u;
}

AREA_OBJECT_EXT void ap_area_door_decoration(void *door) {
    uint32_t obj = (uint32_t)door;
    uint8_t player = OBJ_U8(obj, 0x56u);
    uint32_t tile = (uint32_t)KIRBY_SPECIAL_TILE_FN(player,
        OBJ_S32(obj, 0x40u) >> 12, (OBJ_S32(obj, 0x44u) - 0xFFF) >> 12);
    uint16_t source = OBJ_U16(obj, 0x60u);
    uint16_t dest = ap_transition_route_destination(source, OBJ_U16(tile, 8u), OBJ_U8(tile, 0xAu), OBJ_U8(tile, 0xBu));
    uint8_t starting_mirror = OBJ_U32(obj, 0xB0u) == AP_STARTING_MIRROR_TEMPLATE;
    /* #1101's boards-only overlay leaves Central Circle's native frame/glass intact. */
    uint8_t board_variant = starting_mirror ? AP_HUB_BOARD_VARIANT : 6u;
    /* Our object only draws the board. Restoring access removes it and
     * leaves the original native background doorway exactly as it was. */
    if (starting_mirror) {
        uint32_t effect = OBJ_U32(obj, 0xB4u);
        /* The retail 801→101 doorway already has a background frame.
         * Hide the AreaDoor helper's own sprite; its separate effect draws the wood. */
        OBJ_U32(obj, 8u) |= 0x400u;
        if (source != 801u || dest != 101u || ap_transition_allowed(source, dest)) {
            if (effect) OBJ_U16(effect, 6u) |= 0x1000u;
            OBJ_U32(obj, 0xB4u) = 0u;
            return;
        }
    }
    if (ap_transition_allowed(source, dest)) {
        /* Variant 6 is the full boarded frame, not the native interior A.
         * Restore the native decoration anchor before its updater reuses it. */
        uint32_t effect = OBJ_U32(obj, 0xB4u);
        if (effect && OBJ_U16(effect, 0x18u) == 0x294u && OBJ_U8(effect, 0x26u) == 6u) {
            uint8_t decorated = (OBJ_U16(OBJ_U32(obj, 0xB0u), 0x22u) & 0x100u) != 0u;
            OBJ_U16(effect, 0x18u) = decorated ? 0x294u : 0x2CFu;
            OBJ_U8(effect, 0x26u) = decorated ? 0xAu : 0u;
            OBJ_U8(effect, 0x27u) = 0xFFu;
            OBJ_U32(effect, 0x38u) = OBJ_U32(obj, 0x44u) - (decorated ? 0xA00u : 0x2800u);
            if (!decorated) OBJ_U16(effect, 6u) |= 1u;
        }
        ((void (*)(void*))KIRBY_FN_AREA_DOOR_DECORATION_THUMB)(door);
    } else {
        uint32_t effect = OBJ_U32(obj, 0xB4u);
        if (!effect) {
            effect = (uint32_t)((void* (*)(void*, uint32_t, uint32_t, uint32_t, uint32_t))KIRBY_FN_CREATE_EFFECT_OBJECT_THUMB)(door, 0, 0x294, board_variant, 0);
            OBJ_U32(obj, 0xB4u) = effect;
        }
        if (OBJ_U16(effect, 0x18u) != 0x294u || OBJ_U8(effect, 0x26u) != board_variant) {
            OBJ_U16(effect, 0x18u) = 0x294u;
            OBJ_U8(effect, 0x26u) = board_variant;
            OBJ_U8(effect, 0x27u) = 0xFFu;
        }
        ap_area_board_update(effect, obj, OBJ_S32(obj, 0x44u));
    }
}

/* Hub background mirrors and door-to-hub frames have a different native
 * decoration layout from MirrorDoor. Only reconcile after their own native
 * initializer has enabled them; never clear Hub/switch collision tiles here. */
AREA_OBJECT_EXT void ap_area_hub_mirror_main(void) {
    uint32_t obj = ap_area_current_object();
    uint32_t slot = 0u;
    uint16_t source = OBJ_U16(obj, 0x60u), dest = 0xFFFFu;
    uint8_t subtype = OBJ_U8(obj, 0x82u);
    uint32_t state = (OBJ_U32(obj, 8u) & 0x1400u) | ((uint32_t)subtype << 16);
    uint32_t b4 = OBJ_U32(obj, 0xB4u);
    uint32_t b8 = (subtype == 0x8Cu) ? (uint32_t)OBJ_U16(obj, 0xB8u) : OBJ_U32(obj, 0xB8u);
    volatile struct ApMirrorCacheSlot *cache_slot = ap_mirror_cache_slot(obj, source);
    if (cache_slot->obj == obj && (cache_slot->state & 0x7FFFFFFFu) == state
        && cache_slot->b4 == b4 && cache_slot->b8 == b8) {
        if (!(cache_slot->state & 0x80000000u)) {
            ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
            return;
        }
        uint32_t eff = (subtype == 0x8Cu) ? b4 : b8;
        if (eff != 0u && OBJ_U16(eff, 0x18u) == 0x294u && OBJ_U8(eff, 0x26u) == AP_HUB_BOARD_VARIANT) {
            ap_area_board_update(eff, obj, OBJ_S32(obj, 0x44u) + ((subtype == 0x8Cu) ? 0x1000 : 0));
            ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
            return;
        }
    }
    int32_t board_y = 0;
    uint8_t boarded = 0u;
    if (!(OBJ_U32(obj, 8u) & 0x1000u)) {
        if (subtype == 0x8Cu) {
            dest = OBJ_U16(obj, 0xB8u); /* FFFF until the Hub initializer passes. */
            slot = obj + 0xB4u;
            board_y = OBJ_S32(obj, 0x44u) + 0x1000;
        } else if (!(OBJ_U32(obj, 8u) & 0x400u) && OBJ_U32(obj, 0xB4u)) {
            uint8_t player = OBJ_U8(obj, 0x56u);
            uint16_t x = OBJ_S32(obj, 0x40u) >> 12;
            uint16_t y = (OBJ_S32(obj, 0x44u) - 0xFFF) >> 12;
            if (player < 4u && (KIRBY_COLLISION_ATTRIBUTES[KIRBY_GET_COLLISION_TILE_FN(player, x, y)] & 0x4000u)) {
                uint32_t tile = (uint32_t)KIRBY_SPECIAL_TILE_FN(player, x, y);
                dest = ap_transition_route_destination(source, OBJ_U16(tile, 8u), OBJ_U8(tile, 0xAu), OBJ_U8(tile, 0xBu));
                slot = obj + 0xB8u;
                board_y = OBJ_S32(obj, 0x44u);
            }
        }
        if (slot && (ap_is_starting_mirror(source, dest) || ap_is_keyed_inter_area_edge(source, dest))) {
            uint32_t effect = OBJ_U32(slot, 0u);
            if (!ap_transition_allowed(source, dest)) {
                boarded = 1u;
                if (!effect) {
                    effect = (uint32_t)((void* (*)(void*, uint32_t, uint32_t, uint32_t, uint32_t))KIRBY_FN_CREATE_EFFECT_OBJECT_THUMB)((void*)obj, 0, 0x294, AP_HUB_BOARD_VARIANT, 0);
                    OBJ_U32(slot, 0u) = effect;
                }
                if (OBJ_U16(effect, 0x18u) != 0x294u || OBJ_U8(effect, 0x26u) != AP_HUB_BOARD_VARIANT) {
                    OBJ_U16(effect, 0x18u) = 0x294u;
                    OBJ_U8(effect, 0x26u) = AP_HUB_BOARD_VARIANT;
                    OBJ_U8(effect, 0x27u) = 0xFFu;
                }
                ap_area_board_update(effect, obj, board_y);
            } else if (effect && OBJ_U16(effect, 0x18u) == 0x294u && OBJ_U8(effect, 0x26u) == AP_HUB_BOARD_VARIANT) {
                OBJ_U16(effect, 6u) |= 0x1000u;
                OBJ_U32(slot, 0u) = 0u;
            }
        }
    }
    cache_slot->obj = obj;
    cache_slot->state = state | (boarded ? 0x80000000u : 0u);
    cache_slot->b4 = OBJ_U32(obj, 0xB4u);
    cache_slot->b8 = (subtype == 0x8Cu) ? (uint32_t)OBJ_U16(obj, 0xB8u) : OBJ_U32(obj, 0xB8u);
    ((AreaObjectVoidFn)KIRBY_FN_OBJECT_TASK_MAIN_THUMB)();
}
