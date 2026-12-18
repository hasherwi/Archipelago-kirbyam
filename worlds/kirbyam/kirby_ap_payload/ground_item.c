#include "ground_item.h"
#include "generated_rom_symbols.h"
#include "reward_art.h"
#include "boss_shard_art_runtime.h"

#define AP_GROUND_ITEM_STATE ((volatile struct ApGroundItemState *)KIRBY_TRANSPORT_GROUND_ITEM_STATE)
#define AP_STATUE_FX __attribute__((noinline, long_call, section(".apstatuefx")))

AP_REWARD_FX uint32_t ap_reward_tiles_for_art(uint8_t art);
AP_STATUE_FX uint8_t ap_statue_tiles_confirmed_cached(uint16_t room, uint32_t destination, uint32_t tiles);

__attribute__((used, aligned(4), section(".apitemsanityhook")))
const volatile struct ApItemSanityHookInfo gApItemSanityHookInfo = {
    .magic = AP_GROUND_ITEM_HOOK_MAGIC,
    .orig_create_bonus = 0u,
};

__attribute__((used, aligned(4), section(".apitemsanityconfig")))
const volatile struct ApItemSanityConfig gApItemSanityConfig = {
    .magic = AP_GROUND_ITEM_CFG_MAGIC,
    .enabled = 0u,
    .reserved = 0u,
    .count = AP_GROUND_ITEM_COUNT,
    .variants = {0},
    .pad = {0},
};

__attribute__((used, aligned(2), section(".apgrounditemdata")))
static const uint16_t gApGroundItemSourceOffsets[AP_GROUND_ITEM_COUNT] = {
#include "generated_ground_items.inc"
};

static inline uint8_t ap_ground_item_config_enabled(void) {
    return gApItemSanityConfig.magic == AP_GROUND_ITEM_CFG_MAGIC
        && gApItemSanityConfig.enabled != 0u
        && gApItemSanityConfig.count == AP_GROUND_ITEM_COUNT;
}

AP_GROUND_ITEM_DRAW_FX static uint16_t ap_ground_item_lookup_active(
    const uint8_t *object, uint8_t *out_art
) {
    if (!ap_ground_item_config_enabled() || object == 0) {
        return 0xFFFFu;
    }
    if (object[0] != 1u) {
        return 0xFFFFu;
    }
    uint8_t obj_type = object[0x82u];
    if (obj_type < AP_GROUND_ITEM_TYPE_FIRST || obj_type > AP_GROUND_ITEM_TYPE_LAST) {
        return 0xFFFFu;
    }
    uint32_t tmpl = *(const volatile uint32_t *)(object + 0xB0u);
    if (tmpl < 0x08000000u || tmpl >= 0x09000000u) {
        return 0xFFFFu;
    }
    /* Only static placements (subtype2 == 0) participate. */
    if (*(const volatile uint8_t *)(uintptr_t)(tmpl + 0x10u) != 0u) {
        return 0xFFFFu;
    }
    uint16_t count = gApItemSanityConfig.count;
    if (count > AP_GROUND_ITEM_COUNT) {
        count = AP_GROUND_ITEM_COUNT;
    }
    uint16_t idx = ap_ground_item_find_index(
        KIRBY_GROUND_ITEM_SOURCE_BASE, gApGroundItemSourceOffsets, count, tmpl
    );
    if (idx == 0xFFFFu || ap_ground_item_is_collected(AP_GROUND_ITEM_STATE, idx)) {
        return 0xFFFFu;
    }
    if (out_art != 0) {
        *out_art = gApItemSanityConfig.variants[idx];
    }
    return idx;
}

AP_GROUND_ITEM_ENTRY_FX void ap_ground_item_init_state(void) {
    ap_ground_item_ensure_init(AP_GROUND_ITEM_STATE);
}

AP_GROUND_ITEM_ENTRY_FX void ap_ground_item_reset_state(void) {
    AP_GROUND_ITEM_STATE->magic = 0u;
    ap_ground_item_init_state();
}

AP_GROUND_ITEM_DRAW_FX void ap_ground_item_redirect_object(const void *object, uint8_t before) {
    const uint8_t *obj = (const uint8_t *)object;
    uint8_t art = 0u;
    if (ap_ground_item_lookup_active(obj, &art) == 0xFFFFu) {
        return;
    }
    uint32_t tiles = ap_reward_tiles_for_art(art);
    uint32_t dest = *(const volatile uint32_t *)(obj + 0x10u);
    uint8_t after = *(const volatile uint8_t *)KIRBY_IWRAM_TILE_UPLOAD_HEAD;
    (void)ap_ground_item_redirect_upload(
        (volatile struct ApGroundItemTileUpload *)KIRBY_IWRAM_TILE_UPLOAD_RING,
        before,
        after,
        dest,
        tiles
    );
}

AP_GROUND_ITEM_ENTRY_FX uint8_t ap_ground_item_draw_sprite(void *sprite) {
    typedef void (*DisplayFn)(void *);
    uint8_t *data = (uint8_t *)sprite;
    uint8_t *obj = data - 0x10u;
    uint8_t art = 0u;
    if (ap_ground_item_lookup_active(obj, &art) == 0xFFFFu) {
        return 0u;
    }
    uint32_t destination = *(const volatile uint32_t *)data;
    uint32_t tiles = ap_reward_tiles_for_art(art);
    uint16_t room = *(const volatile uint16_t *)(obj + 0x60u);
    if (!ap_statue_tiles_confirmed_cached(room, destination, tiles)) {
        return 0u;
    }
    volatile uint32_t *frame = (volatile uint32_t *)(data + 4u);
    volatile uint32_t *draw_flags = (volatile uint32_t *)(data + 8u);
    volatile uint16_t *anim = (volatile uint16_t *)(data + 0xCu);
    uint32_t original_frame = *frame;
    uint32_t original_flags = *draw_flags;
    uint16_t original_anim = *anim;
    uint8_t original_palette = data[0x1Fu];

    *anim = AP_GEM_RENDER_ANIM;
    *frame = 0u;
    *draw_flags = original_flags & ~0xC00u;
    data[0x1Fu] = 15u;
    ((DisplayFn)KIRBY_FN_SPRITE_DISPLAY_THUMB)(sprite);
    data[0x1Fu] = original_palette;
    *draw_flags = original_flags;
    *frame = original_frame;
    *anim = original_anim;
    return 1u;
}

__attribute__((noinline, section(".apgrounditem_hook")))
static void ap_ground_item_idle(void *object) {
    typedef void (*IdleFn)(void *);
    uint8_t *obj = (uint8_t *)object;
    ap_ground_item_init_state();
    uint32_t native_idle = *(const volatile uint32_t *)(obj + 0x88u);
    if (native_idle == 0u) {
        native_idle = AP_GROUND_ITEM_STATE->native_idle_fn;
    }
    uint8_t art = 0u;
    uint16_t idx = ap_ground_item_lookup_active(obj, &art);
    if (idx == 0xFFFFu || native_idle == 0u) {
        if (native_idle != 0u) {
            *(volatile uint32_t *)(obj + 0x78u) = native_idle;
            /* Force native sprite reload if server sync marked this item collected in-room. */
            obj[0x2Bu] = 0xFFu;
            ((IdleFn)(uintptr_t)native_idle)(object);
        }
        return;
    }

    uint32_t self_addr = (uint32_t)(uintptr_t)ap_ground_item_idle | 1u;
    uint8_t orig_type = obj[0x82u];
    /* Run BonusSetFunc under OBJ_1UP (0x63) so collision, pause guards, room
     * counter, and SE_ITEM_COLLECT execute identically without sub_08033540
     * locking Kirbys in the room; then cancel the pending BonusAddLives callback. */
    obj[0x82u] = 0x63u;
    ((IdleFn)(uintptr_t)native_idle)(object);
    obj[0x82u] = orig_type;

    if (*(const volatile uint32_t *)(obj + 0x78u) != self_addr) {
        *(volatile uint32_t *)(obj + 0x78u) = native_idle;
        *(volatile int16_t *)(obj + 0x80u) = 0;
        *(volatile uint32_t *)(obj + 0x08u) |= 0x1000u;
        (void)ap_ground_item_mark_collected_ready(AP_GROUND_ITEM_STATE, idx);
        uint16_t room = *(const volatile uint16_t *)(obj + 0x60u);
        int32_t x = *(const volatile int32_t *)(obj + 0x40u);
        int32_t y = *(const volatile int32_t *)(obj + 0x44u);
        (void)ap_show_room_reward_gem(room, x, y, 0u, art);
    }
}

__attribute__((used, noinline, section(".apgrounditem_entry")))
void *ap_create_bonus_hook(const void *obj_template, uint8_t player_id) {
    typedef void *(*CreateBonusFn)(const void *, uint8_t);
    ap_ground_item_init_state();
    uint8_t before = *(const volatile uint8_t *)KIRBY_IWRAM_TILE_UPLOAD_HEAD;
    CreateBonusFn native_create = (CreateBonusFn)(uintptr_t)gApItemSanityHookInfo.orig_create_bonus;
    void *obj = native_create(obj_template, player_id);
    if (obj == 0) {
        return 0;
    }
    uint8_t art = 0u;
    if (ap_ground_item_lookup_active((const uint8_t *)obj, &art) != 0xFFFFu) {
        ap_ground_item_redirect_object(obj, before);
        uint8_t *raw = (uint8_t *)obj;
        uint32_t native_idle = *(const volatile uint32_t *)(raw + 0x78u);
        *(volatile uint32_t *)(raw + 0x88u) = native_idle;
        AP_GROUND_ITEM_STATE->native_idle_fn = native_idle;
        *(volatile uint32_t *)(raw + 0x78u) = (uint32_t)(uintptr_t)ap_ground_item_idle | 1u;
    }
    return obj;
}
