#ifndef KIRBYAM_PERF_CACHE_H
#define KIRBYAM_PERF_CACHE_H

#include <stdint.h>
#include "generated_rom_symbols.h"

#define AP_PERF_CACHE_MAGIC 0x50455246u /* "PERF" */

struct ApStatueTileCacheSlot {
    uint32_t destination;
    uint32_t replacement;
    uint32_t word_first;
    uint32_t word_mid;
    uint32_t word_last;
};

struct ApMirrorCacheSlot {
    uint32_t obj;
    uint32_t state;
    uint32_t b4;
    uint32_t b8;
};

struct ApPerfCache {
    uint32_t magic;

    /* Per-frame & auth cache for ap_copy_room_epoch */
    uint32_t frame_epoch_counter;
    uint32_t frame_epoch;
    uint32_t auth_valid_epoch;
    uint32_t auth_valid_slot;
    uint32_t auth_valid_rec0;

    /* A1: ap_area_spawn_main keyed-warp-star template cache (player 0) */
    uint32_t area_spawn_epoch;
    uint32_t area_spawn_template_base;
    uint16_t area_spawn_room;
    uint8_t area_spawn_scanned;
    uint8_t area_spawn_star_count;
    uint32_t area_spawn_star_ptrs[4];

    /* A2: ap_restore_hub_switch_checks cache */
    uint32_t hub_saved_valid;
    uint32_t hub_saved_raw4;
    uint32_t hub_saved_auth0;
    uint32_t hub_saved_bits;

    /* A4: ap_statue_tiles_confirmed direct-mapped sentinel cache */
    uint32_t statue_cache_epoch;
    uint16_t statue_cache_room;
    uint16_t mirror_sig_room;
    struct ApStatueTileCacheSlot statue_slots[4];

    /* C1: ap_area_hub_mirror_main / ap_area_mirror_main fast-path cache */
    uint32_t mirror_sig_epoch;
    uint32_t mirror_sig_keys;
    struct ApMirrorCacheSlot mirror_slots[16];
};

#define AP_PERF_CACHE_PTR ((volatile struct ApPerfCache *)KIRBY_TRANSPORT_PERF_CACHE)

_Static_assert(KIRBY_TRANSPORT_RECEIPT_MAILBOX + 0x40u <= KIRBY_TRANSPORT_PERF_CACHE,
               "Perf cache overlaps receipt mailbox");
_Static_assert(sizeof(struct ApPerfCache) <= 0x200u
               && KIRBY_TRANSPORT_PERF_CACHE + sizeof(struct ApPerfCache) <= 0x02040000u,
               "Perf cache exceeds reserved EWRAM transport slack");

static inline void ap_perf_cache_zero(volatile struct ApPerfCache *cache) {
    volatile uint32_t *words = (volatile uint32_t *)(uintptr_t)cache;
    uint32_t n = sizeof(struct ApPerfCache) / sizeof(uint32_t);
    for (uint32_t i = 0u; i < n; ++i) {
        words[i] = 0u;
    }
}

static inline volatile struct ApPerfCache *ap_perf_cache(void) {
    volatile struct ApPerfCache *cache = AP_PERF_CACHE_PTR;
    if (cache->magic != AP_PERF_CACHE_MAGIC) {
        ap_perf_cache_zero(cache);
        cache->frame_epoch_counter = 0xFFFFFFFFu;
        cache->area_spawn_room = 0xFFFFu;
        cache->statue_cache_room = 0xFFFFu;
        cache->mirror_sig_room = 0xFFFFu;
        cache->magic = AP_PERF_CACHE_MAGIC;
    }
    return cache;
}

static inline void ap_perf_cache_reset(void) {
    AP_PERF_CACHE_PTR->magic = 0u;
}

static inline void ap_bios_cpuset(const void *src, void *dst, uint32_t cnt) {
#if defined(__arm__) || defined(__thumb__)
    register uint32_t r0 __asm__("r0") = (uint32_t)(uintptr_t)src;
    register uint32_t r1 __asm__("r1") = (uint32_t)(uintptr_t)dst;
    register uint32_t r2 __asm__("r2") = cnt;
    __asm__ volatile("swi 0x0B" : "+r"(r0), "+r"(r1), "+r"(r2) : : "r3", "memory", "cc");
#else
    const uint32_t fixed = (cnt & (1u << 24)) != 0u;
    const uint32_t mode32 = (cnt & (1u << 26)) != 0u;
    uint32_t units = cnt & 0x1FFFFFu;
    if (mode32) {
        const volatile uint32_t *s = (const volatile uint32_t *)src;
        volatile uint32_t *d = (volatile uint32_t *)dst;
        for (uint32_t i = 0u; i < units; ++i) d[i] = fixed ? s[0] : s[i];
    } else {
        const volatile uint16_t *s = (const volatile uint16_t *)src;
        volatile uint16_t *d = (volatile uint16_t *)dst;
        for (uint32_t i = 0u; i < units; ++i) d[i] = fixed ? s[0] : s[i];
    }
#endif
}

static inline void ap_bios_cpufastset(const void *src, void *dst, uint32_t cnt) {
#if defined(__arm__) || defined(__thumb__)
    register uint32_t r0 __asm__("r0") = (uint32_t)(uintptr_t)src;
    register uint32_t r1 __asm__("r1") = (uint32_t)(uintptr_t)dst;
    register uint32_t r2 __asm__("r2") = cnt;
    __asm__ volatile("swi 0x0C" : "+r"(r0), "+r"(r1), "+r"(r2) : : "r3", "memory", "cc");
#else
    const uint32_t fixed = (cnt & (1u << 24)) != 0u;
    uint32_t words = cnt & 0x1FFFFFu;
    const volatile uint32_t *s = (const volatile uint32_t *)src;
    volatile uint32_t *d = (volatile uint32_t *)dst;
    for (uint32_t i = 0u; i < words; ++i) d[i] = fixed ? s[0] : s[i];
#endif
}

#endif
