.syntax unified
.thumb

/* Regional native Thumb addresses & displaced-prologue resume targets. */
.include "generated_rom_symbols.inc"

.global ap_hook_entry
.type ap_hook_entry, %function
.extern ap_poll_mailbox_c
.extern ap_on_minor_chest_reward_popup

ap_hook_entry:
    // Legacy hook site behavior: run mailbox poll, then replay overwritten
    // instructions from 0x08152696/0x08152698.
    push {r0-r3, lr}

    bl ap_poll_mailbox_c

    pop  {r0-r3}
    mov  r7, r9
    mov  r6, r8
    pop  {pc}

.global ap_minor_chest_reward_popup_hook
.type ap_minor_chest_reward_popup_hook, %function
ap_minor_chest_reward_popup_hook:
    // The patched site replaces `ldr r4, [r2, #0x4C]; adds r0, r4, #0`.
    // Keep all caller-live scratch registers except r0, which is overwritten
    // by the displaced instructions. Four pushed registers keep SP aligned.
    // Replaying adds also restores the exact N/Z/C/V effect of the native site.
    push {r1-r3, lr}
    bl ap_on_minor_chest_reward_popup
    pop {r1-r3}
    pop {r0}
    mov lr, r0
    ldr r4, [r2, #0x4C]
    adds r0, r4, #0
    bx lr

.section .text.ap_request_entry,"ax",%progbits
.global ap_on_request_copy_ability_transition
.type ap_on_request_copy_ability_transition, %function
.thumb_func
ap_on_request_copy_ability_transition:
    // Native object swallow has Object2* in r5. Capture before the C prologue;
    // tail-call preserves the native return address and stack alignment.
    movs r2, r5
    mov r3, lr
    b ap_on_request_copy_ability_transition_c

.section .text.ap_hub_entry,"ax",%progbits
.balign 4
.global ap_after_tasks
.type ap_after_tasks, %function
.thumb_func
ap_after_tasks:
    // Eight-byte long tail call keeps the fixed payload/config window intact.
    // Preserve LR and stack alignment; the extension returns to GameLoop.
    ldr r3, 1f
    bx r3
1:  .word ap_hub_tasks
.size ap_after_tasks, .-ap_after_tasks

// Preserve native LR/arguments across long calls into the ROM extension.

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_prepare_automatic_transition_entry
.type ap_prepare_automatic_transition_entry, %function
.thumb_func
ap_prepare_automatic_transition_entry:
    ldr r3, 1f
    bx r3
1:  .word ap_prepare_automatic_transition
.size ap_prepare_automatic_transition_entry, .-ap_prepare_automatic_transition_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_on_button_special_transition_entry
.type ap_on_button_special_transition_entry, %function
.thumb_func
ap_on_button_special_transition_entry:
    ldr r3, 1f
    bx r3
1:  .word ap_on_button_special_transition
.size ap_on_button_special_transition_entry, .-ap_on_button_special_transition_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_on_warp_star_transition_entry
.type ap_on_warp_star_transition_entry, %function
.thumb_func
ap_on_warp_star_transition_entry:
    ldr r3, 1f
    bx r3
1:  .word ap_on_warp_star_transition
.size ap_on_warp_star_transition_entry, .-ap_on_warp_star_transition_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_area_spawn_level_entry
.type ap_area_spawn_level_entry, %function
.thumb_func
ap_area_spawn_level_entry:
    push {r4, lr}
    ldr r3, 2f
    bl 1f
    cmp r0, #0
    bne 3f
    movs r0, r6
    movs r1, r7
    ldr r3, 4f
    bl 1f
3:  pop {r4}
    pop {r1}
    bx r1
1:  bx r3
.balign 4
2:  .word KIRBY_FN_CHECK_SPAWN_SLOT_THUMB
4:  .word ap_area_key_spawn_blocked
.size ap_area_spawn_level_entry, .-ap_area_spawn_level_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_area_spawn_strip_entry
.type ap_area_spawn_strip_entry, %function
.thumb_func
ap_area_spawn_strip_entry:
    push {r4, lr}
    ldr r3, 2f
    bl 1f
    cmp r0, #0
    bne 3f
    movs r0, r5
    movs r1, r7
    ldr r3, 4f
    bl 1f
3:  pop {r4}
    pop {r1}
    bx r1
1:  bx r3
.balign 4
2:  .word KIRBY_FN_CHECK_SPAWN_SLOT_THUMB
4:  .word ap_area_key_spawn_blocked
.size ap_area_spawn_strip_entry, .-ap_area_spawn_strip_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_area_door_decoration_entry
.type ap_area_door_decoration_entry, %function
.thumb_func
ap_area_door_decoration_entry:
    ldr r3, 1f
    bx r3
1:  .word ap_area_door_decoration
.size ap_area_door_decoration_entry, .-ap_area_door_decoration_entry

.section .text.ap_copy_room_load_entry,"ax",%progbits
.balign 4
.global ap_copy_room_load_entry
.type ap_copy_room_load_entry, %function
.thumb_func
ap_copy_room_load_entry:
    ldr r3, 1f
    bx r3
1: .word ap_copy_room_load

.section .text.ap_copy_room_clear_entry,"ax",%progbits
.balign 4
.global ap_copy_room_clear_entry
.type ap_copy_room_clear_entry, %function
.thumb_func
ap_copy_room_clear_entry:
    ldr r3, 1f
    bx r3
1: .word ap_copy_room_clear

.section .text.ap_copy_room_state_entry,"ax",%progbits
.balign 4
.global ap_copy_room_state_entry
.type ap_copy_room_state_entry, %function
.thumb_func
ap_copy_room_state_entry:
    ldr r3, 1f
    bx r3
1: .word ap_copy_room_state

.section .text.ap_goal_entries,"ax",%progbits
.balign 4
.global ap_goal_transition_entry
.type ap_goal_transition_entry, %function
.thumb_func
ap_goal_transition_entry:
    ldr r3, 1f
    bx r3
1: .word ap_goal_transition
// R entry only. L return to Central Circle enters 0x08056E40 separately.
// The denied path returns before native call state, battery or animation writes.
.section .aphub,"ax",%progbits
.balign 4
.global ap_phone_call_entry
.type ap_phone_call_entry, %function
.thumb_func
ap_phone_call_entry:
    push {r0-r2, lr}
    bl ap_phone_call_blocked
    cmp r0, #0
    bne 2f
    pop {r0-r2}
    pop {r3}
    mov lr, r3
    // Replay the exact eight displaced bytes from the native Phone R entry
    // (0x08056C2C on USA), then resume at the next Thumb instruction.
    push {r4-r7, lr}
    mov r7, r8
    push {r7}
    sub sp, #4
    ldr r3, 1f
    bx r3
.balign 4
1:  .word KIRBY_PHONE_GATE_RESUME_THUMB
2:  pop {r0-r2, pc}
.size ap_phone_call_entry, .-ap_phone_call_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_chest_reward_art_entry
.type ap_chest_reward_art_entry, %function
.thumb_func
ap_chest_reward_art_entry:
    push {r3}
    ldr r3, 1f
    mov ip, r3
    pop {r3}
    bx ip
.balign 4
1:  .word ap_chest_reward_art
.size ap_chest_reward_art_entry, .-ap_chest_reward_art_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_big_switch_reward_art_entry
.type ap_big_switch_reward_art_entry, %function
.thumb_func
ap_big_switch_reward_art_entry:
    ldr r3, 1f
    bx r3
.balign 4
1:  .word ap_big_switch_reward_art
.size ap_big_switch_reward_art_entry, .-ap_big_switch_reward_art_entry

.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_room_visit_reward_art_entry
.type ap_room_visit_reward_art_entry, %function
.thumb_func
ap_room_visit_reward_art_entry:
    adds r1, r5, #0  @ Kirby*; native room ID is still in r0.
    ldr r3, 1f
    bx r3
.balign 4
1:  .word ap_record_room_visit_for_reward_art
.size ap_room_visit_reward_art_entry, .-ap_room_visit_reward_art_entry

.section .text.ap_transition_entries,"ax",%progbits
.macro BOSS_SHARD_ART_ENTRY entry, handler
.balign 4
.global \entry
.type \entry, %function
.thumb_func
\entry:
    ldr r3, 1f
    bx r3
.balign 4
1:  .word \handler
.size \entry, .-\entry
.endm

BOSS_SHARD_ART_ENTRY ap_init_boss_shard_sprite_entry, ap_init_boss_shard_sprite
BOSS_SHARD_ART_ENTRY ap_update_reward_or_statue_sprite_entry, ap_update_reward_or_statue_sprite
BOSS_SHARD_ART_ENTRY ap_draw_reward_or_statue_sprite_entry, ap_draw_reward_or_statue_sprite

.section .text.ap_statue_entries,"ax",%progbits
.macro AP_STATUE_ENTRY entry, handler
.balign 4
.global \entry
.type \entry, %function
.thumb_func
\entry:
    ldr r3, 1f
    bx r3
.balign 4
1:  .word \handler
.size \entry, .-\entry
.endm

AP_STATUE_ENTRY ap_init_world_statue_sprite_entry, ap_init_world_statue_sprite
AP_STATUE_ENTRY ap_init_world_statue_grant_entry, ap_init_world_statue_grant
AP_STATUE_ENTRY ap_reload_world_statue_sprite_entry, ap_reload_world_statue_sprite

// Retain Ability on Hit (Issue #1132): return effective drop ability in r2
// (0 skips native drop block; kirby->ability preserves native drop/Sleep wake).
.section .text.ap_transition_entries,"ax",%progbits
.balign 4
.global ap_retain_ability_damage_entry
.type ap_retain_ability_damage_entry, %function
.thumb_func
ap_retain_ability_damage_entry:
    push {r0, r1, r3, lr}
    ldr r3, 1f
    bl 2f
    movs r2, r0
    pop {r0, r1, r3, pc}
2:  bx r3
.balign 4
1:  .word ap_retain_ability_on_damage
.size ap_retain_ability_damage_entry, .-ap_retain_ability_damage_entry

// UFO water-entry guard: redirect human UFO Kirby from KirbyStartWaterMovement
// back to UFO hover (sub_0806A798) instead of normal KirbySwim.
.section .aphub,"ax",%progbits
.balign 4
.global ap_retain_water_entry
.type ap_retain_water_entry, %function
.thumb_func
ap_retain_water_entry:
    push {r0-r2, lr}
    bl ap_retain_ability_redirect_ufo
    cmp r0, #0
    bne 2f
    pop {r0-r2}
    pop {r3}
    mov lr, r3
    // Replay the exact eight displaced bytes from USA 0x08059810.
    push {r4, lr}
    sub sp, #4
    adds r4, r0, #0
    adds r0, #98
    ldr r3, 1f
    bx r3
.balign 4
1:  .word KIRBY_RESUME_AP_RETAIN_WATER_ENTRY
2:  pop {r0-r2, pc}
.size ap_retain_water_entry, .-ap_retain_water_entry

// UFO elemental recovery-hop guard: redirect human UFO Kirby from sub_0804CE74
// back to UFO hover so ladder/B-attack/puff-up-flight cancels cannot fire.
.section .aphub,"ax",%progbits
.balign 4
.global ap_retain_recovery_hop_entry
.type ap_retain_recovery_hop_entry, %function
.thumb_func
ap_retain_recovery_hop_entry:
    push {r0-r2, lr}
    bl ap_retain_ability_redirect_ufo
    cmp r0, #0
    bne 2f
    pop {r0-r2}
    pop {r3}
    mov lr, r3
    // Replay the exact eight displaced bytes from USA 0x0804CE74.
    push {r4, r5, lr}
    adds r4, r0, #0
    ldr r0, [r4, #88]
    movs r1, #2
    ldr r3, 1f
    bx r3
.balign 4
1:  .word KIRBY_RESUME_AP_RETAIN_RECOVERY_HOP_ENTRY
2:  pop {r0-r2, pc}
.size ap_retain_recovery_hop_entry, .-ap_retain_recovery_hop_entry

// UFO hover-entry palette restore: when resuming UFO hover after hurt/tumble/
// elemental animations (animationIndex > 0x37), refresh UFO's full palette.
.section .aphub,"ax",%progbits
.balign 4
.global ap_retain_ufo_hover_entry
.type ap_retain_ufo_hover_entry, %function
.thumb_func
ap_retain_ufo_hover_entry:
    push {r0-r2, lr}
    bl ap_retain_ability_prepare_ufo_hover
    pop {r0-r2}
    pop {r3}
    mov lr, r3
    // Replay the exact eight displaced bytes from USA 0x0806A798.
    push {r4, lr}
    sub sp, #4
    adds r4, r0, #0
    movs r2, #0
    ldr r3, 1f
    bx r3
.balign 4
1:  .word KIRBY_RESUME_AP_RETAIN_UFO_HOVER_ENTRY
.size ap_retain_ufo_hover_entry, .-ap_retain_ufo_hover_entry
