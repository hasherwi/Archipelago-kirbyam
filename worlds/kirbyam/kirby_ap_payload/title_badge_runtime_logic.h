#ifndef KIRBYAM_TITLE_BADGE_RUNTIME_LOGIC_H
#define KIRBYAM_TITLE_BADGE_RUNTIME_LOGIC_H

#include <stdint.h>

struct ApTitleBadgeState {
    uint32_t owner_task;
    uint32_t vram;
};

static inline uint8_t ap_title_badge_is_ready(
    const uint8_t *title,
    uint32_t ready_offset,
    uint32_t ready_mask,
    uint8_t ready_invert
) {
    uint32_t masked = *(const uint32_t *)(title + ready_offset) & ready_mask;
    return ready_invert ? (masked == 0u) : (masked != 0u);
}

static inline void ap_title_badge_prepare_frame(
    volatile struct ApTitleBadgeState *state,
    uint32_t task_addr,
    uint32_t frame_counter
) {
    if (frame_counter == 0u || state->owner_task != task_addr) {
        state->owner_task = 0u;
        state->vram = 0u;
    }
}

static inline uint32_t ap_title_badge_take_vram_for_destroy(
    volatile struct ApTitleBadgeState *state,
    uint32_t task_addr
) {
    if (state->owner_task != task_addr) {
        return 0u;
    }
    uint32_t vram = state->vram;
    state->owner_task = 0u;
    state->vram = 0u;
    return vram;
}

#endif /* KIRBYAM_TITLE_BADGE_RUNTIME_LOGIC_H */
