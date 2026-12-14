#ifndef KIRBY_AP_AREA_BOSS_GOAL_RUNTIME_LOGIC_H
#define KIRBY_AP_AREA_BOSS_GOAL_RUNTIME_LOGIC_H

#include <stdint.h>

#ifndef AP_AREA_BOSS_CODE
#define AP_AREA_BOSS_CODE inline
#endif

/*
 * Per-seed Area Boss + Require Dark Mind configuration word at 0x09006FF4
 * (ROM file offset 0x1006FF4).
 *
 * Byte 0..1: Magic "AB" (0x4241 little-endian)
 * Byte 2:    Mode (0 = disabled, 1 = any boss, 2 = configured boss, 3 = count)
 * Byte 3:    Parameter (0 for any, boss index 0..7 for configured, 1..8 for count)
 */
#define AP_AREA_BOSS_GOAL_MAGIC      0x4241u
#define AP_AREA_BOSS_GOAL_CONFIG_OFF 0x00004241u

#define AP_AREA_BOSS_GOAL_MODE_OFF        0u
#define AP_AREA_BOSS_GOAL_MODE_ANY        1u
#define AP_AREA_BOSS_GOAL_MODE_CONFIGURED 2u
#define AP_AREA_BOSS_GOAL_MODE_COUNT      3u

static AP_AREA_BOSS_CODE uint8_t ap_area_boss_goal_enabled(uint32_t config) {
    if ((config & 0xFFFFu) != AP_AREA_BOSS_GOAL_MAGIC) {
        return 0u;
    }
    uint32_t mode = (config >> 16) & 0xFFu;
    uint32_t param = (config >> 24) & 0xFFu;
    if (mode == AP_AREA_BOSS_GOAL_MODE_ANY) {
        return param == 0u ? 1u : 0u;
    }
    if (mode == AP_AREA_BOSS_GOAL_MODE_CONFIGURED) {
        return param < 8u ? 1u : 0u;
    }
    if (mode == AP_AREA_BOSS_GOAL_MODE_COUNT) {
        return (param >= 1u && param <= 8u) ? 1u : 0u;
    }
    return 0u;
}

static AP_AREA_BOSS_CODE uint8_t ap_area_boss_goal_popcount8(uint8_t mask) {
    uint8_t count = 0u;
    for (uint8_t i = 0u; i < 8u; ++i) {
        count += (uint8_t)((mask >> i) & 1u);
    }
    return count;
}

static AP_AREA_BOSS_CODE uint8_t ap_area_boss_goal_satisfied(uint32_t config, uint8_t defeated_mask) {
    if (!ap_area_boss_goal_enabled(config)) {
        return 0u;
    }
    uint32_t mode = (config >> 16) & 0xFFu;
    uint32_t param = (config >> 24) & 0xFFu;
    if (mode == AP_AREA_BOSS_GOAL_MODE_ANY) {
        return defeated_mask != 0u ? 1u : 0u;
    }
    if (mode == AP_AREA_BOSS_GOAL_MODE_CONFIGURED) {
        return (defeated_mask & (uint8_t)(1u << param)) != 0u ? 1u : 0u;
    }
    if (mode == AP_AREA_BOSS_GOAL_MODE_COUNT) {
        return ap_area_boss_goal_popcount8(defeated_mask) >= (uint8_t)param ? 1u : 0u;
    }
    return 0u;
}

#endif
