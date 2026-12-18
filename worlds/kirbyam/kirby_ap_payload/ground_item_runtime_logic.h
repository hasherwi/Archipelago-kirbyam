#ifndef KIRBYAM_GROUND_ITEM_RUNTIME_LOGIC_H
#define KIRBYAM_GROUND_ITEM_RUNTIME_LOGIC_H

#include <stdint.h>

#define AP_GROUND_ITEM_MAGIC 0x31494741u      /* "AGI1" */
#define AP_GROUND_ITEM_HOOK_MAGIC 0x31424941u /* "AIB1" */
#define AP_GROUND_ITEM_CFG_MAGIC 0x31534941u  /* "AIS1" */
#define AP_GROUND_ITEM_COUNT 371u
#define AP_GROUND_ITEM_BITFIELD_WORDS 12u
#define AP_GROUND_ITEM_TYPE_FIRST 0x5Eu
#define AP_GROUND_ITEM_TYPE_LAST 0x64u
#define AP_GROUND_ITEM_ART_SIZE 128u

struct ApItemSanityHookInfo {
    uint32_t magic;
    uint32_t orig_create_bonus;
};

struct ApItemSanityConfig {
    uint32_t magic;
    uint8_t enabled;
    uint8_t reserved;
    uint16_t count;
    uint8_t variants[AP_GROUND_ITEM_COUNT];
    uint8_t pad[5];
};

struct ApGroundItemState {
    uint32_t magic;
    uint32_t event_nonce;
    uint32_t sync_nonce;
    uint32_t native_idle_fn;
    uint32_t collected_bits[AP_GROUND_ITEM_BITFIELD_WORDS];
    uint32_t synced_bits[AP_GROUND_ITEM_BITFIELD_WORDS];
};

struct ApGroundItemTileUpload {
    uint32_t source;
    uint32_t destination;
    uint16_t size;
    uint16_t padding;
};

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(struct ApItemSanityHookInfo) == 8u, "ApItemSanityHookInfo must be 8 bytes");
_Static_assert(sizeof(struct ApItemSanityConfig) == 0x180u, "ApItemSanityConfig must be 0x180 bytes");
_Static_assert(sizeof(struct ApGroundItemState) == 0x70u, "ApGroundItemState must be 0x70 bytes");
#endif

#if defined(__GNUC__)
#define AP_GROUND_ITEM_INLINE static inline __attribute__((always_inline))
#else
#define AP_GROUND_ITEM_INLINE static inline
#endif

AP_GROUND_ITEM_INLINE uint16_t ap_ground_item_find_index(
    uint32_t base_addr, const uint16_t *sorted_word_offsets, uint16_t count, uint32_t template_addr
) {
    if (template_addr < base_addr || (template_addr & 3u) != 0u) {
        return 0xFFFFu;
    }
    uint32_t word_off = (template_addr - base_addr) >> 2;
    if (word_off > 0xFFFFu) {
        return 0xFFFFu;
    }
    uint16_t target = (uint16_t)word_off;
    uint16_t lo = 0u;
    uint16_t hi = count;
    while (lo < hi) {
        uint16_t mid = (uint16_t)(lo + ((hi - lo) >> 1));
        uint16_t val = sorted_word_offsets[mid];
        if (val < target) {
            lo = (uint16_t)(mid + 1u);
        } else if (val > target) {
            hi = mid;
        } else {
            return mid;
        }
    }
    return 0xFFFFu;
}

AP_GROUND_ITEM_INLINE void ap_ground_item_ensure_init(volatile struct ApGroundItemState *state) {
    if (state->magic != AP_GROUND_ITEM_MAGIC) {
        state->event_nonce = 0u;
        state->sync_nonce = 0u;
        state->native_idle_fn = 0u;
        for (uint32_t i = 0u; i < AP_GROUND_ITEM_BITFIELD_WORDS; ++i) {
            state->collected_bits[i] = 0u;
            state->synced_bits[i] = 0u;
        }
        state->magic = AP_GROUND_ITEM_MAGIC;
    }
}

AP_GROUND_ITEM_INLINE uint8_t ap_ground_item_is_collected(
    const volatile struct ApGroundItemState *state, uint16_t index
) {
    if (state->magic != AP_GROUND_ITEM_MAGIC || index >= AP_GROUND_ITEM_COUNT) {
        return 0u;
    }
    uint32_t combined = state->collected_bits[index >> 5] | state->synced_bits[index >> 5];
    return (uint8_t)((combined >> (index & 31u)) & 1u);
}

AP_GROUND_ITEM_INLINE uint8_t ap_ground_item_mark_collected_ready(
    volatile struct ApGroundItemState *state, uint16_t index
) {
    if (state->magic != AP_GROUND_ITEM_MAGIC || index >= AP_GROUND_ITEM_COUNT) {
        return 0u;
    }
    uint32_t word = index >> 5;
    uint32_t mask = 1u << (index & 31u);
    if ((state->collected_bits[word] | state->synced_bits[word]) & mask) {
        return 0u;
    }
    state->collected_bits[word] |= mask;
    state->event_nonce += 1u;
    return 1u;
}

AP_GROUND_ITEM_INLINE uint8_t ap_ground_item_mark_collected(
    volatile struct ApGroundItemState *state, uint16_t index
) {
    if (index >= AP_GROUND_ITEM_COUNT) {
        return 0u;
    }
    ap_ground_item_ensure_init(state);
    return ap_ground_item_mark_collected_ready(state, index);
}

AP_GROUND_ITEM_INLINE uint8_t ap_ground_item_redirect_upload(
    volatile struct ApGroundItemTileUpload *ring,
    uint8_t before,
    uint8_t after,
    uint32_t dest,
    uint32_t art_tiles
) {
    if (before >= 64u || after >= 64u || !art_tiles
        || dest < 0x06014000u || dest > 0x06018000u - AP_GROUND_ITEM_ART_SIZE) {
        return 0u;
    }
    uint8_t cur = before;
    uint8_t redirected = 0u;
    while (cur != after) {
        volatile struct ApGroundItemTileUpload *upload = &ring[cur];
        if (upload->destination == dest && upload->size >= AP_GROUND_ITEM_ART_SIZE) {
            upload->source = art_tiles;
            if (upload->size > AP_GROUND_ITEM_ART_SIZE) {
                upload->size = AP_GROUND_ITEM_ART_SIZE;
            }
            redirected = 1u;
        }
        cur = (uint8_t)((cur + 1u) & 63u);
    }
    return redirected;
}

#endif
