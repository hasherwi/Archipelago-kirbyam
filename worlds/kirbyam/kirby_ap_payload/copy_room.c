/* Seed-authenticated Copy Room, Phone, Goal Game, and native-save progress sync. */
#include "copy_room.h"
#include "battery.h"
#include "perf_cache.h"
#include "miniboss_runtime_logic.h"
#define U32(a) (*(volatile uint32_t *)(a))
#define U16(a) (*(volatile uint16_t *)(a))
#define U8(a) (*(volatile uint8_t *)(a))
/* Native WORLD save record (words 22..26) paired with the seed auth token. */
#define RECORD ((volatile uint32_t *)KIRBY_EWRAM_WORLD_PROPS_AUTH_RECORD)
#define AUTH ((const volatile uint32_t *)KIRBY_AUTH_TOKEN_ADDR)
#define CTX AP_COPY_CONTEXT
#define COOKIE 0x43504332u
#define SAVE_SLOT U16(KIRBY_EWRAM_SAVE_SLOT_ID)
#define FLAGS U32(KIRBY_EWRAM_DEMO_PLAYBACK_FLAGS)
#define LOCAL U8(KIRBY_EWRAM_CURRENT_PLAYER)
#define HUMANS U8(KIRBY_EWRAM_NUM_HUMAN_PLAYERS)
#define KIRBY KIRBY_EWRAM_KIRBYS
#define INCOMING_FLAG U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x04u)
#define INCOMING_ITEM U32(KIRBY_TRANSPORT_MAILBOX_BASE + 0x08u)
/* WORLD words 16..17 persist optional Mini-Boss Defeat Checks (bits 0..33) in SRAM. */
#define MINIBOSS_FLAGS_LO U32(KIRBY_EWRAM_WORLD_PROPS_MINIBOSS_FLAGS)
#define MINIBOSS_FLAGS_HI U32(KIRBY_EWRAM_WORLD_PROPS_MINIBOSS_FLAGS + 4u)
#define WORD18 U32(KIRBY_EWRAM_WORLD_PROPS_COPY_ROOM_WORD)
/* WORLD word 19 persists Progressive Cell Battery upgrades (0..3) in SRAM. */
#define BATTERY_CAP_WORD U32(KIRBY_EWRAM_WORLD_PROPS_COPY_ROOM_WORD + 4u)
#define BATTERY_CAP_TAG 0x42430000u
#define BATTERY_CAP_SLOT_SHIFT 8u
#define BATTERY_CAP_MAX_UPGRADES 3u
/* WORLD word 21 shares the full seed token in words 22..25. Do not
 * alias native words 1..15, Copy Room word 18, or goal/switch records. */
#define PROGRESS U32(KIRBY_EWRAM_WORLD_PROPS_PROGRESS_WORD)
#define PROGRESS_TAG 0xA8000000u
#define PROGRESS_SLOT_SHIFT 24u
#define PROGRESS_BITS 0x007FFFFFu
#define REQUEST ((volatile uint32_t *)KIRBY_TRANSPORT_COPY_ROOM_REQUEST)
#define PROGRESS_RESTORE ((volatile uint32_t *)AP_PROGRESS_RESTORE_ADDRESS)
#define NATIVE_SAVE ((int16_t (*)(uint32_t,uint16_t))KIRBY_FN_SAVE_WRITE_SECTION_THUMB)

__attribute__((used,section(".apcopyinfo")))
const char ap_copy_room_marker[8] = "APCPY04";

static AP_COPY_EXT uint8_t record_valid(void) {
    if ((RECORD[4] & ~(AP_ACCESS_MASK | AP_GOAL_FLAGS)) != AP_COPY_TAG) return 0u;
    for (uint32_t i=0u; i<4u; ++i) if (RECORD[i] != AUTH[i]) return 0u;
    return 1u;
}
static AP_COPY_EXT void deactivate(void) {
    ap_battery_deactivate();
    ap_perf_cache_reset();
    CTX->epoch=0u; CTX->owned=0u; CTX->slot=AP_COPY_INVALID_SLOT;
    CTX->task=0u; CTX->dirty=0u; CTX->retry=0u;
    REQUEST[0]=0u; REQUEST[2]=0u; REQUEST[3]=0u;
    PROGRESS_RESTORE[1]=0u;
}
static AP_COPY_EXT void initialize(void) {
    if (CTX->cookie == COOKIE) return;
    deactivate(); CTX->serial=0u; CTX->loaded_slot=AP_COPY_INVALID_SLOT;
    CTX->cookie=COOKIE;
}
/* Previews contain normal AI state and stale Kirby memory. Require the actual
 * native player task plus a WORLD load followed by Adventure startup. */
static AP_COPY_EXT uint8_t live_task(uint32_t task) {
    uint32_t payload;
    uint16_t offset, flags;
    if (!task || task < 0x03000000u || task > 0x03007FECu || (task & 3u)
        || U32(task+8u) != KIRBY_FN_KIRBY_TASK_MAIN_THUMB || U16(task+0x10u) != 0x3000u
        || !U16(task+2u) || !U16(task+4u)) return 0u;
    flags=U16(task+0x12u); offset=U16(task+6u);
    if ((flags & 1u) || !offset) return 0u;
    if (flags & 0x10u) payload=0x02000000u+((uint32_t)offset<<2);
    else {
        if (offset > 0x7FFFu) return 0u;
        payload=0x03000000u+offset;
    }
    return U8(payload)==0u;
}
AP_COPY_EXT uint32_t ap_copy_room_epoch(void) {
    initialize();
    if (CTX->epoch && (SAVE_SLOT>2u || SAVE_SLOT!=CTX->slot
        || CTX->loaded_slot!=CTX->slot || (FLAGS&0x76u)
        || LOCAL!=0u || HUMANS!=1u || U32(KIRBY+0xCCu)!=CTX->task
        || !live_task(CTX->task) || !record_valid())) deactivate();
    return CTX->epoch;
}
/* 0..7 are Area Keys 2..9, 8..22 are Hub Connections 1..15. */
static AP_COPY_EXT uint32_t progress_for_slot(uint16_t slot) {
    if (slot > 2u || !record_valid()
        || (PROGRESS & ~PROGRESS_BITS) != (PROGRESS_TAG | ((uint32_t)slot << PROGRESS_SLOT_SHIFT)))
        return 0u;
    return PROGRESS & PROGRESS_BITS;
}

AP_COPY_EXT uint32_t ap_progress_owned(void) {
    return ap_copy_room_epoch() ? progress_for_slot((uint16_t)CTX->slot) : 0u;
}

static AP_COPY_EXT uint8_t progress_apply(uint32_t acquired) {
    uint32_t old = PROGRESS;
    uint32_t owned = progress_for_slot((uint16_t)CTX->slot);
    if ((owned & acquired) == acquired) return 1u;
    PROGRESS = PROGRESS_TAG | (CTX->slot << PROGRESS_SLOT_SHIFT) | owned | acquired;
    /* Only ACK a successful write of this active Adventure file. A failed
     * write does not become ownership in EWRAM; the same offer may retry. */
    if (NATIVE_SAVE(1u,(uint16_t)CTX->slot) != 0) {
        PROGRESS = old;
        return 0u;
    }
    CTX->dirty=0u; /* This native serialization also flushed the shared header. */
    return 1u;
}

AP_COPY_EXT uint8_t ap_progress_receive(uint32_t bit) {
    return ap_copy_room_epoch() && bit < 23u && progress_apply(1u << bit);
}

AP_V11_EXT uint8_t ap_progress_receive_mask(uint32_t mask) {
    return ap_copy_room_epoch() && mask && !(mask & ~PROGRESS_BITS) && progress_apply(mask);
}

static AP_V11_EXT uint32_t battery_upgrades_for_slot(uint16_t slot) {
    uint32_t raw;
    if (slot > 2u || !record_valid()) return 0u;
    raw = BATTERY_CAP_WORD;
    if ((raw & 0xFFFFFF00u) != (BATTERY_CAP_TAG | ((uint32_t)slot << BATTERY_CAP_SLOT_SHIFT))) {
        return 0u;
    }
    raw &= 0xFFu;
    return raw > BATTERY_CAP_MAX_UPGRADES ? BATTERY_CAP_MAX_UPGRADES : raw;
}

AP_V11_EXT uint32_t ap_battery_upgrades_owned(void) {
    return ap_copy_room_epoch() ? battery_upgrades_for_slot((uint16_t)CTX->slot) : 0u;
}

AP_V11_EXT uint8_t ap_battery_set_upgrades(uint32_t upgrades) {
    uint32_t old_word, old_rec, cur;
    if (!ap_copy_room_epoch()) return 0u;
    if (upgrades > BATTERY_CAP_MAX_UPGRADES) upgrades = BATTERY_CAP_MAX_UPGRADES;
    cur = battery_upgrades_for_slot((uint16_t)CTX->slot);
    if (upgrades <= cur && (upgrades == 0u || (RECORD[4] & AP_PHONE_OWNED))) return 1u;
    old_word = BATTERY_CAP_WORD;
    old_rec = RECORD[4];
    BATTERY_CAP_WORD = BATTERY_CAP_TAG | (CTX->slot << BATTERY_CAP_SLOT_SHIFT) | upgrades;
    if (upgrades >= 1u) {
        RECORD[4] = old_rec | AP_PHONE_OWNED;
    }
    if (NATIVE_SAVE(1u, (uint16_t)CTX->slot) != 0) {
        BATTERY_CAP_WORD = old_word;
        RECORD[4] = old_rec;
        return 0u;
    }
    CTX->dirty = 0u;
    if (upgrades >= 1u) {
        CTX->retry = 0u;
    }
    return 1u;
}

AP_COPY_EXT uint32_t ap_copy_room_owned(void) {
    return ap_copy_room_epoch() ? (RECORD[4] & AP_COPY_OWNED) : 0u;
}
AP_COPY_EXT uint32_t ap_copy_room_access_owned(uint32_t mask) {
    return ap_copy_room_epoch() ? (RECORD[4] & mask & AP_ACCESS_MASK) : 0u;
}
AP_COPY_EXT void ap_copy_room_grant_access(uint32_t mask) {
    if (!ap_copy_room_epoch() || !mask || (mask & ~AP_ACCESS_MASK)) return;
    if ((RECORD[4] & mask) != mask) {
        RECORD[4] |= mask; CTX->dirty=1u; CTX->retry=0u;
    }
    CTX->owned=RECORD[4]&AP_COPY_OWNED;
}
AP_COPY_EXT uint8_t ap_copy_room_receive_starting_mirror(void) {
    uint32_t old;
    if (!ap_copy_room_epoch()) return 0u;
    old = RECORD[4];
    if (old & AP_STARTING_MIRROR_OWNED) return 1u;
    RECORD[4] = old | AP_STARTING_MIRROR_OWNED;
    if (NATIVE_SAVE(1u, (uint16_t)CTX->slot) != 0) {
        RECORD[4] = old;
        return 0u;
    }
    CTX->dirty = 0u;
    CTX->retry = 0u;
    return 1u;
}

static AP_COPY_EXT void abandon_progress_offer(void) {
    uint32_t item = INCOMING_ITEM;
    if (INCOMING_FLAG == 1u && ((item >= 3860041u && item <= 3860048u)
        || (item >= 3860401u && item <= AP_STARTING_MIRROR_ITEM))) {
        /* Reset the offer without incrementing the native receipt counter.
         * The client's receipt journal treats this as unacknowledged. */
        INCOMING_FLAG = 0u;
    }
}

AP_COPY_EXT int16_t ap_copy_room_load(uint32_t kind, uint16_t slot) {
    int16_t result;
    initialize();
    if (kind==1u) { abandon_progress_offer(); deactivate(); CTX->loaded_slot=AP_COPY_INVALID_SLOT; }
    result=((int16_t (*)(uint32_t,uint16_t))KIRBY_FN_SAVE_LOAD_SECTION_THUMB)(kind,slot);
    if (kind==1u && result==0 && slot<=2u) {
        CTX->loaded_slot=slot;
        ap_project_hub_doors(progress_for_slot(slot));
    }
    return result;
}
AP_COPY_EXT void ap_copy_room_clear(uint32_t kind) {
    initialize();
    if (kind==1u) { abandon_progress_offer(); deactivate(); CTX->loaded_slot=AP_COPY_INVALID_SLOT; }
    ((void (*)(uint32_t))KIRBY_FN_SAVE_CLEAR_SECTION_THUMB)(kind);
    if (kind==1u && SAVE_SLOT<=2u) CTX->loaded_slot=SAVE_SLOT;
}
/* Only the two Adventure starts use this wrapper. Native file selection,
 * Collection, Boss Endurance, demo and linked startup remain unchanged. */
AP_COPY_EXT void ap_copy_room_start(uint8_t humans, uint8_t local, const uint16_t *rooms,
                                   const int32_t *positions, const uint32_t *spawn) {
    uint32_t task;
    initialize(); deactivate();
    ((void (*)(uint8_t,uint8_t,const uint16_t*,const int32_t*,const uint32_t*))KIRBY_FN_START_SINGLE_PLAYER_GAME_THUMB)(
        humans,local,rooms,positions,spawn);
    task=U32(KIRBY+0xCCu);
    if (SAVE_SLOT>2u || CTX->loaded_slot!=SAVE_SLOT || (FLAGS&0x76u)
        || humans!=1u || local!=0u || LOCAL!=0u || HUMANS!=1u || !live_task(task)) return;
    if (!record_valid()) {
        RECORD[4]=0u;
        PROGRESS=0u; /* Old/foreign ownership must not bind to the new token. */
        BATTERY_CAP_WORD=0u;
        MINIBOSS_FLAGS_LO=0u;
        MINIBOSS_FLAGS_HI=0u;
        for (uint32_t i=0u; i<4u; ++i) RECORD[i]=AUTH[i];
        RECORD[4]=AP_COPY_TAG;
        CTX->dirty=1u;
    }
    CTX->slot=SAVE_SLOT; CTX->task=task; CTX->owned=RECORD[4]&AP_COPY_OWNED;
    ++CTX->serial; if (!CTX->serial) CTX->serial=1u;
    CTX->epoch=CTX->serial;
    ap_battery_start();
}
AP_COPY_EXT uint32_t ap_copy_room_poll_epoch(void) {
    uint32_t epoch=ap_copy_room_epoch(), request=REQUEST[0];
    if (request) {
        if (epoch && request==epoch && REQUEST[1]==1u) {
            /* Receipt is permanent within this authenticated native file.
             * Empty/replayed histories and zero commands cannot revoke it. */
            if (!(RECORD[4]&AP_COPY_OWNED)) {
                RECORD[4]|=AP_COPY_OWNED; CTX->dirty=1u; CTX->retry=0u;
            }
            CTX->owned=AP_COPY_OWNED; REQUEST[3]=AP_COPY_OWNED; REQUEST[2]=epoch;
        }
        REQUEST[0]=0u;
    }
    /* Never modify preview buffers or save outside the active native file. */
    if (!epoch) return 0u;
    WORD18=(RECORD[4] & AP_COPY_OWNED);
    /* Restore saved-evidence bits without touching the ordinary receipt mailbox
     * or its physical count. Re-read native ownership on the next client tick. */
    uint32_t restore_epoch=PROGRESS_RESTORE[1];
    if (restore_epoch) {
        uint32_t mask=PROGRESS_RESTORE[0];
        PROGRESS_RESTORE[1]=0u;
        if (restore_epoch==epoch && !INCOMING_FLAG && mask && !(mask & ~PROGRESS_BITS)
            && progress_apply(mask)) ap_project_hub_doors(progress_for_slot((uint16_t)CTX->slot));
    }
    if (CTX->dirty) {
        if (CTX->retry) --CTX->retry;
        else if (NATIVE_SAVE(1u,(uint16_t)CTX->slot)==0) CTX->dirty=0u;
        else CTX->retry=60u;
    }
    return epoch;
}
AP_COPY_EXT void ap_copy_room_poll(void) {
    (void)ap_copy_room_poll_epoch();
}
/* SpecialHubMirrorInit calls before changing collision. Other native lookups
 * and Boss Endurance's separate statue room keep their original behavior. */
AP_COPY_EXT uint32_t *ap_copy_room_state(uint32_t kind, uint32_t index, uint32_t player) {
    if (kind==2u && index==18u) {
        WORD18=ap_copy_room_owned();
        return (uint32_t *)KIRBY_EWRAM_WORLD_PROPS_COPY_ROOM_WORD;
    }
    return ((uint32_t *(*)(uint32_t,uint32_t,uint32_t))KIRBY_FN_WORLD_PROPS_ENTRY_THUMB)(kind,index,player);
}

/* Report only a newly recorded completion. The visual caller must not
 * replay when visiting a cabinet whose bit the native file already owns. */
AP_COPY_EXT uint8_t ap_copy_room_complete_goal(uint32_t bit) {
    uint32_t flag;
    if (bit >= 16u || !ap_copy_room_epoch()) return 0u;
    flag = 1u << (bit + 2u);
    if (RECORD[4] & flag) return 0u;
    RECORD[4] |= flag;
    CTX->dirty = 1u;
    CTX->retry = 0u;
    return 1u;
}

AP_V11_EXT uint8_t ap_copy_room_complete_miniboss(uint32_t bit) {
    uint32_t lo, hi;
    if (bit >= AP_MINIBOSS_COUNT || !ap_copy_room_epoch() || CTX->slot > 2u) return 0u;
    lo = MINIBOSS_FLAGS_LO;
    hi = MINIBOSS_FLAGS_HI;
    if (!ap_miniboss_record_bit(&lo, &hi, (uint16_t)CTX->slot, bit)) return 0u;
    MINIBOSS_FLAGS_LO = lo;
    MINIBOSS_FLAGS_HI = hi;
    CTX->dirty = 1u;
    CTX->retry = 0u;
    return 1u;
}
