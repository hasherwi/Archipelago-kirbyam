ENTRY(ap_hook_entry)

/*
 * Regional ROM memory layout is generated from rom_profiles/<region>.json by
 * generate_rom_profile.py into generated_rom_layout.ld:
 *   - AP_PAYLOAD_ADDR:     start of the primary Thumb payload inside retail
 *                          zero-filled padding (0x0815DB00 on USA).
 *   - AP_CONFIG_ADDR:      fixed 24-byte per-seed configuration ABI at the end
 *                          of the primary payload window (0x0815F688 on USA).
 *   - AP_EXTENSION_ADDR:   appended 64 KiB ROM extension beyond the clean 16 MiB
 *                          cartridge image (0x09000000).
 *   - AP_EXT_*_ADDR / OFF: fixed extension ABI markers and per-seed config slots.
 *
 * Moving the location counter to AP_CONFIG_ADDR makes the linker fail closed if
 * primary .text/.rodata ever grows into the reserved configuration words.
 */
INCLUDE generated_rom_layout.ld

SECTIONS
{
  /* Place primary payload inside the verified retail zero-filled padding window. */
  . = AP_PAYLOAD_ADDR;

  .text : {
    /* Keep the Thumb tail entry within branch range of its C implementation. */
    KEEP(*(.text.ap_request_entry))
    KEEP(*(.text.ap_request_impl))
    *(EXCLUDE_FILE (color_payload.o ability_decay.o amnesia.o miniboss.o) .text*)
    KEEP(*(.apinfo))
    *(EXCLUDE_FILE (color_payload.o goal_game.o ability_decay.o amnesia.o miniboss.o) .rodata*)
  }

  .data : { *(.data*) }
  .bss  : { *(.bss*) *(COMMON) }

  . = AP_CONFIG_ADDR;
  .apconfig : {
    /* Explicit subsection order is the per-seed token-write ABI (6 x u32 = 24 B). */
    KEEP(*(.apconfig.area_keys))
    KEEP(*(.apconfig.minny))
    KEEP(*(.apconfig.health))
    KEEP(*(.apconfig.color))
    KEEP(*(.apconfig.gate))
    KEEP(*(.apconfig.statue))
  }

  /* Append beyond the clean 16 MiB ROM; never allocate presumed internal padding. */
  .apcolors AP_EXTENSION_ADDR : {
    KEEP(*(.apcolorinfo))
    KEEP(*(.aphubinfo))
    KEEP(*(.apgoalinfo))
    KEEP(*(.apfullinfo))
    KEEP(*(.apcueinfo))
    KEEP(*(.apvisualinfo))
    color_payload.o(.text* .rodata*)
    *(.aphub)
    KEEP(*(.aphubboards))
    KEEP(*(.apchestart))
    KEEP(*(.aprewardfx))
    KEEP(*(.apvisitdata))
    KEEP(*(.aphubteleportdata))
    KEEP(*(.apstatuefx))
    KEEP(*(.apstatuefx_data))
    *(.apgrounditem_draw)
    ap_extension_code_end = .;
    . = AP_EXT_AREA_BOSS_GOAL_CONFIG_OFF;
    KEEP(*(.apareabossgoalconfig))
    . = AP_EXT_CANDY912_CONFIG_OFF;
    KEEP(*(.apcandy912config))
    . = AP_EXT_RETAIN_ABILITY_CONFIG_OFF;
    KEEP(*(.apretainabilityconfig))
    . = AP_EXT_GROUND_ITEM_SOURCE_TABLE_OFF;
    KEEP(*(.apgrounditemdata))
    goal_game.o(.rodata*)
    *(.apgrounditem_entry)
    ap_ground_item_table_end = .;
    /* The shared pickup art table includes native statue frames at E388..ED07. */
    . = AP_EXT_WORLD_STATUE_LOGO_OFF;
    KEEP(*(.apstatueart))
    . = AP_EXT_WORLD_STATUE_CONFIG_OFF;
    KEEP(*(.apstatueconfig))
    . = AP_EXT_ITEM_SANITY_HOOK_INFO_OFF;
    KEEP(*(.apitemsanityhook))
    . = AP_EXT_ITEM_SANITY_CONFIG_OFF;
    KEEP(*(.apitemsanityconfig))
    . = AP_EXT_REWARD_ART_CONFIG_OFF;
    KEEP(*(.aprewardconfig))
    *(.apareaboss)
    *(.apgrounditem_hook)
    ap_extension_tail_end = .;
    . = AP_EXT_ROOM_RANDO_CONFIG_OFF;
    KEEP(*(.aproomrando))
    . = AP_EXT_VISIT_ROOM_ART_CONFIG_OFF;
    KEEP(*(.aproomvisitconfig))
    . = AP_EXT_SLEEP_INFO_OFF;
    KEEP(*(.apsleepinfo))
    KEEP(*(.aprandomteleportinfo))
    . = AP_EXT_PHONE_CONFIG_OFF;
    KEEP(*(.apphoneinfo))
    . = AP_EXT_COPY_ROOM_INFO_OFF;
    KEEP(*(.apcopyinfo))
    . = AP_EXT_ENEMY_SOURCE_CONFIG_OFF;
    KEEP(*(.apsourceconfig))
    . = AP_EXT_EXTENSION_V11_CODE_OFF;
    . = ALIGN(4);
    ability_decay.o(.text* .rodata*)
    amnesia.o(.text* .rodata*)
    miniboss.o(.text* .rodata*)
    KEEP(*(.aproomrandocode))
    KEEP(*(.aproomrandodata))
    ap_room_rando_code_end = .;
    . = AP_EXT_BATTERY_CAPACITY_CONFIG_OFF;
    KEEP(*(.apbatterycapconfig))
    . = AP_EXT_PLAYER_PALETTE_TABLE_OFF;
    KEEP(*(.applayerpalettes))
    . = AP_EXT_ABILITY_DECAY_CONFIG_OFF;
    KEEP(*(.apabilitydecayconfig))
    . = AP_EXT_AMNESIA_INFO_OFF;
    KEEP(*(.apamnesiainfo))
    . = AP_EXT_MASTER_GATE_INFO_OFF;
    KEEP(*(.apmastergateinfo))
    . = AP_EXT_DARK_MIND_EYE_SKIP_CONFIG_OFF;
    KEEP(*(.apdarkmindeyeskiptoggle))
    . = AP_EXT_MINIBOSS_CONFIG_OFF;
    KEEP(*(.apminibossconfig))
  }
}

ASSERT(SIZEOF(.apconfig) == 24, "KirbyAM runtime config must be exactly 24 bytes")
ASSERT(SIZEOF(.apcolors) <= AP_EXTENSION_LIMIT, "Curated palette extension exceeds AP_EXTENSION_LIMIT")
ASSERT(ADDR(.text) + SIZEOF(.text) <= AP_CONFIG_ADDR, "KirbyAM payload overlaps fixed configuration ABI")
ASSERT(SIZEOF(.data) == 0 && SIZEOF(.bss) == 0, "KirbyAM ROM payload must not contain writable static storage")

ASSERT(ap_extension_code_end <= AP_EXT_AREA_BOSS_GOAL_CONFIG_ADDR, "Area Boss goal config overlaps extension code")
ASSERT(ap_ground_item_table_end <= AP_EXT_COLLECTIBLE_ART_TABLE_ADDR, "Ground item source table overlaps collectible art")
ASSERT(gApItemSanityHookInfo == AP_EXT_ITEM_SANITY_HOOK_INFO_ADDR, "Item sanity hook info address changed")
ASSERT(gApItemSanityConfig == AP_EXT_ITEM_SANITY_CONFIG_ADDR, "Item sanity config address changed")
ASSERT(gApCandy912Fuse == AP_EXT_CANDY912_CONFIG_ADDR, "Candy 9-12 fuse config address changed")
ASSERT(gApRetainAbilityConfig == AP_EXT_RETAIN_ABILITY_CONFIG_ADDR, "Retain Ability config address changed")
ASSERT(gApAreaBossGoalConfig == AP_EXT_AREA_BOSS_GOAL_CONFIG_ADDR, "Area Boss goal config address changed")
ASSERT(ap_room_rando_code_end <= AP_EXT_BATTERY_CAPACITY_CONFIG_ADDR, "v1.1 extension code overlaps battery capacity config")
ASSERT(gApRewardArtConfig == AP_EXT_REWARD_ART_CONFIG_ADDR, "Reward art config address changed")
ASSERT(ap_extension_tail_end <= AP_EXT_ROOM_RANDO_CONFIG_ADDR, "Extension tail code overlaps room rando config")
ASSERT(gApRoomRandoConfig == AP_EXT_ROOM_RANDO_CONFIG_ADDR, "Room rando config address changed")
ASSERT(gApBatteryCapacityConfig == AP_EXT_BATTERY_CAPACITY_CONFIG_ADDR, "Battery capacity config address changed")
ASSERT(gApPlayerPaletteTable == AP_EXT_PLAYER_PALETTE_TABLE_ADDR, "Player palette table address changed")
ASSERT(gApAbilityDecayConfig == AP_EXT_ABILITY_DECAY_CONFIG_ADDR, "Ability decay config address changed")
ASSERT(gApAmnesiaInfo == AP_EXT_AMNESIA_INFO_ADDR, "Amnesia marker address changed")
ASSERT(gApDarkMindEyeSkipConfig == AP_EXT_DARK_MIND_EYE_SKIP_CONFIG_ADDR, "Dark Mind Eye skip config address changed")
ASSERT(gApMinibossConfig == AP_EXT_MINIBOSS_CONFIG_ADDR, "Mini-boss config address changed")
ASSERT(gApVisitRoomArtConfig == AP_EXT_VISIT_ROOM_ART_CONFIG_ADDR, "Room visit config address changed")
ASSERT(gApSleepInfo == AP_EXT_SLEEP_INFO_ADDR, "Sleep marker address changed")
ASSERT(gApRandomTeleportInfo == AP_EXT_RANDOM_TELEPORT_INFO_ADDR, "Random Teleport marker address changed")
ASSERT(gApEnemySourceConfig == AP_EXT_ENEMY_SOURCE_CONFIG_ADDR, "Enemy source config address changed")

ASSERT(ap_full_completion_marker == AP_EXT_FULL_COMPLETION_INFO_ADDR, "Full completion marker address changed")
ASSERT(ap_copy_room_marker == AP_EXT_COPY_ROOM_INFO_ADDR, "Copy Room marker address changed")

ASSERT(gApGoalInfo == AP_EXT_GOAL_INFO_ADDR, "Goal Game marker address changed")
ASSERT(gApPhoneConfig == AP_EXT_PHONE_CONFIG_ADDR, "Phone config address changed")

ASSERT(gApReceiptCueInfo == AP_EXT_RECEIPT_CUE_INFO_ADDR, "Receipt cue marker address changed")

ASSERT(gApWorldStatueLogo == AP_EXT_WORLD_STATUE_LOGO_ADDR, "World-statue logo address changed")
ASSERT(gApWorldStatueConfig == AP_EXT_WORLD_STATUE_CONFIG_ADDR, "World-statue seed config address changed")
ASSERT(gApReceiptVisualInfo == AP_EXT_RECEIPT_VISUAL_INFO_ADDR, "Receipt visual marker address changed")
