.syntax unified
.cpu arm7tdmi
/* Regional battery hook LR return addresses generated from rom_profiles/<region>.json. */
.include "generated_rom_symbols.inc"
/*
 * All patched BL sites share this ARM dispatcher: each Thumb stub pushes {r3}
 * and branches to ARM mode, which pushes {r0-r12, lr}, restores the original r3
 * from [sp,#56] into [sp,#12], pushes CPSR, and compares LR against generated
 * return addresses (hottest per-frame HUD checks first) before calling C.
 */
.section .text.battery_entries,"ax",%progbits
.thumb
.balign 4
.global ap_battery_hud_init
.type ap_battery_hud_init,%function
.thumb_func
ap_battery_hud_init:
.global ap_battery_hud_compare
.type ap_battery_hud_compare,%function
.thumb_func
ap_battery_hud_compare:
.global ap_battery_hud_cache
.type ap_battery_hud_cache,%function
.thumb_func
ap_battery_hud_cache:
.global ap_battery_hud_alt_compare
.type ap_battery_hud_alt_compare,%function
.thumb_func
ap_battery_hud_alt_compare:
.global ap_battery_hud_alt_cache
.type ap_battery_hud_alt_cache,%function
.thumb_func
ap_battery_hud_alt_cache:
.global ap_battery_hud_render
.type ap_battery_hud_render,%function
.thumb_func
ap_battery_hud_render:
.global ap_battery_refill_a
.type ap_battery_refill_a,%function
.thumb_func
ap_battery_refill_a:
.global ap_battery_refill_b
.type ap_battery_refill_b,%function
.thumb_func
ap_battery_refill_b:
.global ap_battery_death_a
.type ap_battery_death_a,%function
.thumb_func
ap_battery_death_a:
.global ap_battery_death_b
.type ap_battery_death_b,%function
.thumb_func
ap_battery_death_b:
.global ap_battery_spend
.type ap_battery_spend,%function
.thumb_func
ap_battery_spend:
.global ap_battery_pickup
.type ap_battery_pickup,%function
.thumb_func
ap_battery_pickup:
.global ap_battery_goal_pickup
.type ap_battery_goal_pickup,%function
.thumb_func
ap_battery_goal_pickup:
    push {r3}
    ldr r3, 1f
    bx r3
    .balign 4
1:  .word ap_battery_dispatch_arm
.section .aphub,"ax",%progbits
.arm
.balign 4
ap_battery_dispatch_arm:
    stmdb sp!, {r0-r12,lr}
    ldr r3, [sp,#56]
    str r3, [sp,#12]
    mrs r3, cpsr
    stmdb sp!, {r3}
    /* Order hottest per-frame HUD polling sites first to minimize dispatch branches. */
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_COMPARE
    cmp lr, r3
    beq ap_battery_hud_compare_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_ALT_COMPARE
    cmp lr, r3
    beq ap_battery_hud_alt_compare_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_RENDER
    cmp lr, r3
    beq ap_battery_hud_render_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_CACHE
    cmp lr, r3
    beq ap_battery_hud_cache_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_ALT_CACHE
    cmp lr, r3
    beq ap_battery_hud_alt_cache_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_HUD_INIT
    cmp lr, r3
    beq ap_battery_hud_init_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_REFILL_A
    cmp lr, r3
    beq ap_battery_refill_a_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_REFILL_B
    cmp lr, r3
    beq ap_battery_refill_b_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_DEATH_A
    cmp lr, r3
    beq ap_battery_death_a_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_DEATH_B
    cmp lr, r3
    beq ap_battery_death_b_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_SPEND
    cmp lr, r3
    beq ap_battery_spend_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_PICKUP
    cmp lr, r3
    beq ap_battery_pickup_arm
    ldr r3, =KIRBY_RET_AP_BATTERY_GOAL_PICKUP
    cmp lr, r3
    beq ap_battery_pickup_arm
    /* Not an API: an unknown callsite performs no memory operation. */
    b .Lbat_return
    .ltorg
.macro ENTRY name
.arm
.balign 4
\name\()_arm:
.endm
.macro CALL target
    ldr ip, =\target
    mov lr, pc
    bx ip
.endm
.macro RETURN
    b .Lbat_return
.endm

ENTRY ap_battery_hud_init
    ldr r0, [sp,#4]
    CALL ap_battery_visible
    str r0, [sp,#4]
    ldr r1, [sp,#28]
    strb r0, [r1,#12]
    RETURN

ENTRY ap_battery_hud_compare
    ldr r0, [sp,#12]
    CALL ap_battery_visible
    str r0, [sp,#12]
    ldr r1, [sp,#4]
    ldr r2, [sp,#12]
    cmp r1, r2
    mrs r1, cpsr
    str r1, [sp]
    RETURN

ENTRY ap_battery_hud_cache
    ldr r0, [sp,#16]
    CALL ap_battery_visible
    str r0, [sp,#4]
    ldr r1, [sp,#24]
    strb r0, [r1,#12]
    RETURN

ENTRY ap_battery_hud_alt_compare
    ldr r0, [sp,#20]
    CALL ap_battery_visible
    str r0, [sp,#4]
    ldr r1, [sp,#8]
    ldr r2, [sp,#4]
    cmp r1, r2
    mrs r1, cpsr
    str r1, [sp]
    RETURN

ENTRY ap_battery_hud_alt_cache
    ldr r0, [sp,#20]
    CALL ap_battery_visible
    str r0, [sp,#4]
    ldr r1, [sp,#28]
    strb r0, [r1,#12]
    RETURN

ENTRY ap_battery_hud_render
    ldr r0, [sp,#4]
    CALL ap_battery_visible
    str r0, [sp,#4]
    ldr r1, [sp,#4]
    cmp r1, #1
    mrs r1, cpsr
    str r1, [sp]
    RETURN

ENTRY ap_battery_refill_a
    ldr r0, [sp,#8]
    b .Lbat_refill_common

ENTRY ap_battery_refill_b
    ldr r0, [sp,#20]
.Lbat_refill_common:
    mov r1, #0
    CALL ap_battery_native
    ldr r2, [sp]
    msr cpsr_f, r2
    movs r2, #3
    mrs r2, cpsr
    str r2, [sp]
    str r0, [sp,#4]
    RETURN

ENTRY ap_battery_death_a
    ldr r0, [sp,#20]
    b .Lbat_death_common

ENTRY ap_battery_death_b
    ldr r0, [sp,#8]
.Lbat_death_common:
    mov r1, #1
    CALL ap_battery_native
    ldr r2, [sp]
    msr cpsr_f, r2
    movs r2, #1
    mrs r2, cpsr
    str r2, [sp]
    str r0, [sp,#4]
    RETURN

ENTRY ap_battery_spend
    ldr r0, [sp,#4]
    mov r1, #2
    CALL ap_battery_native
    ldr r2, [sp,#8]
    subs r2, r2, #1
    mrs r2, cpsr
    str r2, [sp]
    str r0, [sp,#8]
    RETURN

ENTRY ap_battery_pickup
    ldr r0, [sp,#8]
    mov r1, #3
    CALL ap_battery_native
    ldr r2, [sp,#4]
    adds r2, r2, #1
    mrs r2, cpsr
    str r2, [sp]
    str r0, [sp,#4]
.Lbat_return:
    ldmia sp!, {ip}
    msr cpsr_f, ip
    ldmia sp!, {r0-r12,lr}
    add sp, sp, #4
    bx lr
    .ltorg
