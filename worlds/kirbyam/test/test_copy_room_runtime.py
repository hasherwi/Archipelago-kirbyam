"""Execute shipping C against three native-file save/load spies, not an emulator."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_three_file_ownership_and_save_retries(tmp_path: Path) -> None:
    cc = shutil.which("cc")
    if not cc or not sys.platform.startswith("linux"):
        pytest.skip("Linux mapped-memory host harness and C compiler required")
    payload = Path(__file__).resolve().parents[1] / "kirby_ap_payload"
    source = "\n".join(
        (payload / filename).read_text()
        for filename in ("copy_room.c", "battery.c", "phone.c", "goal_game.c")
    )
    for symbol, name in (
        ("KIRBY_FN_SAVE_WRITE_SECTION_THUMB", "fake_save"),
        ("KIRBY_FN_SAVE_LOAD_SECTION_THUMB", "fake_load"),
        ("KIRBY_FN_SAVE_CLEAR_SECTION_THUMB", "fake_clear"),
        ("KIRBY_FN_START_SINGLE_PLAYER_GAME_THUMB", "fake_start"),
        ("KIRBY_FN_GOAL_LANDED_CALLBACK_THUMB", "fake_landed"),
    ):
        assert symbol in source, f"expected {symbol} in concatenated payload sources"
        source = source.replace(symbol, "&" + name)
    source = r'''
#define _GNU_SOURCE
#include <sys/mman.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
static int16_t fake_save(uint32_t,uint16_t);
static int16_t fake_load(uint32_t,uint16_t);
static void fake_clear(uint32_t);
static void fake_landed(void*);
static void fake_start(uint8_t,uint8_t,const uint16_t*,const int32_t*,const uint32_t*);
''' + source + r'''
#define WORLD ((uint32_t*)0x02028C10u)
static uint32_t files[3][32];
static unsigned saves[3], fail_save, fail_load;
void ap_project_hub_doors(uint32_t owned) {
    for (unsigned i=1;i<=15;i++) WORLD[i]=(owned>>(i+7u))&1u;
}
static int16_t fake_save(uint32_t kind,uint16_t slot) {
    if(kind!=1 || slot>2) return -99;
    saves[slot]++; if(fail_save) return -1;
    memcpy(files[slot], WORLD, sizeof(files[slot]));return 0;
}
static int16_t fake_load(uint32_t kind,uint16_t slot) {
    if(kind!=1) return 0;
    if(fail_load || slot>2) return -1;
    memcpy(WORLD,files[slot],sizeof(files[slot]));return 0;
}
static void fake_clear(uint32_t kind) { if(kind==1) memset(WORLD,0,sizeof(files[0])); }
static void fake_start(uint8_t humans,uint8_t local,const uint16_t*r,const int32_t*p,const uint32_t*s) {
    LOCAL=local;HUMANS=humans;
    U32(KIRBY+0xCC)=0x03001000;U32(0x03001008)=0x0803EE19;
    U16(0x03001010)=0x3000;U16(0x03001002)=1;U16(0x03001004)=1;
    U16(0x03001006)=0x2000;U16(0x03001012)=0;U8(0x03002000)=0;
}
static unsigned landed_finishes, gems;
static void fake_landed(void *star) {
    if (landed_finishes) U32((uintptr_t)star + 0x78u)=0x0800DE21u;
}
uint8_t ap_reward_art_for_key(uint32_t key) {
    return key == AP_REWARD_KEY(AP_REWARD_GOAL, 4u) ? AP_REWARD_TRAP : AP_REWARD_GEM;
}
void ap_show_player_reward_gem(uint16_t room, uint16_t arts) {
    if (room==U16(KIRBY+0x60u) && (arts==AP_REWARD_GEM + 1u || arts==AP_REWARD_TRAP + 1u)) ++gems;
}
#define CHECK(x) do { if(!(x)) {printf("line %d\n",__LINE__);return 1;} }while(0)
#define START() ap_copy_room_start(1,0,0,0,0)
#define COMMAND(v) do{REQUEST[0]=CTX->epoch;REQUEST[1]=(v);ap_copy_room_poll();}while(0)
int main(void) {
    CHECK(mmap((void*)0x02000000,0x40000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
    CHECK(mmap((void*)0x03000000,0x8000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
    CHECK(mmap((void*)0x08F00000,0x1000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
    CHECK(mmap((void*)0x09000000,0x20000,3,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)!=(void*)-1);
    memcpy((void*)AUTH,"0123456789abcdef",16);
    for(unsigned slot=0;slot<3;slot++) {
        for(unsigned i=0;i<32;i++) files[slot][i]=0xA5000000+slot*256+i;
        files[slot][18]=1; /* Old native all-switch bit is never ownership. */
        SAVE_SLOT=slot;FLAGS=0;CHECK(ap_copy_room_load(1,slot)==0);
        CHECK(!ap_copy_room_owned());
        unsigned before=saves[slot];uint32_t preview[32];memcpy(preview,WORLD,sizeof(preview));
        REQUEST[0]=123;REQUEST[1]=1;ap_copy_room_poll();
        CHECK(!memcmp(preview,WORLD,sizeof(preview)) && saves[slot]==before);
        START();CHECK(CTX->slot==slot && CTX->loaded_slot==slot && CTX->epoch);
        CHECK(*ap_copy_room_state(2,18,0)==0 && !ap_copy_room_owned());
        U16(KIRBY+0x60)=801;
        fail_save=1;COMMAND(1);CHECK(ap_copy_room_owned() && WORD18==1 && CTX->dirty);
        CHECK(saves[slot]==before+1 && (files[slot][26]&~1u)!=AP_COPY_TAG);
        fail_save=0;for(unsigned i=0;i<61;i++)ap_copy_room_poll();
        CHECK(!CTX->dirty && saves[slot]==before+2 && files[slot][26]==(AP_COPY_TAG|1));
        CHECK(files[slot][16]==0u && files[slot][17]==0u); /* Foreign mini-boss flags cleared. */
        for(unsigned i=0;i<32;i++) if(i!=16 && i!=17 && i!=18 && i!=19 && i!=21 && (i==0 || i>=16) && (i<22 || i>26))
            CHECK(files[slot][i]==0xA5000000+slot*256+i); /* Hub and all other words preserved. */
        before=saves[slot];COMMAND(1);CHECK(!CTX->dirty && saves[slot]==before);
        for(unsigned i=0;i<5;i++)ap_copy_room_poll();CHECK(ap_copy_room_owned());
        uint32_t old_epoch=CTX->epoch;
        CHECK(ap_copy_room_load(1,slot)==0);CHECK(!ap_copy_room_epoch());START();
        CHECK(ap_copy_room_owned() && CTX->epoch!=old_epoch);
        REQUEST[0]=old_epoch;REQUEST[1]=0;ap_copy_room_poll();CHECK(ap_copy_room_owned());
        before=saves[slot];COMMAND(0); /* Even a current-epoch zero cannot revoke. */
        CHECK(ap_copy_room_owned() && WORD18 && !REQUEST[0]);
        CHECK(files[slot][26]==(AP_COPY_TAG|1) && saves[slot]==before);
        COMMAND(2);CHECK(ap_copy_room_owned() && saves[slot]==before);
    }
    for(unsigned slot=0;slot<3;slot++) {
        SAVE_SLOT=slot;CHECK(ap_copy_room_load(1,slot)==0);START();CHECK(ap_copy_room_owned());
        CHECK(CTX->slot==slot);
    }
    /* A pending command cannot cross a file preview, failed load or clear. */
    uint32_t stale=CTX->epoch;REQUEST[0]=stale;REQUEST[1]=1;
    SAVE_SLOT=0;CHECK(ap_copy_room_load(1,0)==0);CHECK(!REQUEST[0]);START();
    CHECK(ap_copy_room_owned());
    fail_load=1;CHECK(ap_copy_room_load(1,1)==-1);START();CHECK(!ap_copy_room_epoch());fail_load=0;
    SAVE_SLOT=1;ap_copy_room_clear(1);CHECK(!ap_copy_room_epoch());START();CHECK(!ap_copy_room_owned());
    ap_copy_room_poll();unsigned clean_saves=saves[1];
    REQUEST[0]=stale;REQUEST[1]=1;ap_copy_room_poll();
    CHECK(!ap_copy_room_owned() && saves[1]==clean_saves);
    COMMAND(0);CHECK(!ap_copy_room_owned() && saves[1]==clean_saves);
    COMMAND(1);CHECK(ap_copy_room_owned());
    /* Changed native selection / non-adventure task deactivates context, not another save. */
    SAVE_SLOT=2;REQUEST[0]=CTX->epoch;REQUEST[1]=0;CHECK(!ap_copy_room_epoch());
    CHECK(ap_copy_room_load(1,2)==0);START();CHECK(ap_copy_room_owned());
    FLAGS=0x10;CHECK(!ap_copy_room_epoch());FLAGS=0;CHECK(!ap_copy_room_epoch());
    CHECK(ap_copy_room_load(1,2)==0);START();CHECK(ap_copy_room_owned());
    U32(CTX->task+8)=0;CHECK(!ap_copy_room_epoch());
    /* Goal Game completion shares the authenticated native file, not ownership.
     * All sixteen bits survive saving, cold context reload and duplicate grants. */
    for(unsigned slot=0;slot<3;slot++) {
        SAVE_SLOT=slot;CHECK(ap_copy_room_load(1,slot)==0);START();
        CHECK(ap_copy_room_epoch());
        for(unsigned bit=0;bit<16;bit++) CHECK(ap_copy_room_complete_goal(bit));
        CHECK((RECORD[4]&AP_GOAL_FLAGS)==AP_GOAL_FLAGS && ap_copy_room_owned());
        fail_save=1;ap_copy_room_poll();CHECK(CTX->dirty);
        fail_save=0;for(unsigned i=0;i<61;i++)ap_copy_room_poll();
        CHECK(!CTX->dirty && files[slot][26]==(AP_COPY_TAG|AP_GOAL_FLAGS|1));
        unsigned before=saves[slot];
        CHECK(!ap_copy_room_complete_goal(15));CHECK(!ap_copy_room_complete_goal(16));COMMAND(1);
        CHECK(saves[slot]==before && !CTX->dirty);
        memset((void*)CTX,0,sizeof(*CTX));
        CHECK(ap_copy_room_load(1,slot)==0);START();
        CHECK((RECORD[4]&AP_GOAL_FLAGS)==AP_GOAL_FLAGS && ap_copy_room_owned());
    }
    /* A fresh file has no flags and a grant must preserve its partial goal set. */
    SAVE_SLOT=1;ap_copy_room_clear(1);START();
    CHECK(!ap_copy_room_owned() && !(RECORD[4]&AP_GOAL_FLAGS));
    ap_copy_room_complete_goal(3);COMMAND(1);
    CHECK(RECORD[4]==(AP_COPY_TAG|1u|(1u<<5)));
    SAVE_SLOT=2;CHECK(ap_copy_room_load(1,2)==0);START();
    CHECK((RECORD[4]&AP_GOAL_FLAGS)==AP_GOAL_FLAGS); /* File 1 clear stayed isolated. */
    FLAGS=0x10;uint32_t inactive_record=RECORD[4];
    ap_copy_room_complete_goal(0);CHECK(RECORD[4]==inactive_record && !CTX->epoch);
    FLAGS=0;
    /* Native progression: do not ACK a failed write; isolate the files and
     * projected mirror words, even if copied or saved under another seed. */
    SAVE_SLOT=0;ap_copy_room_clear(1);START();
    unsigned before_progress=saves[0];
    fail_save=1;CHECK(!ap_progress_receive(0u) && !ap_progress_owned());
    CHECK(saves[0]==before_progress+1);
    fail_save=0;CHECK(ap_progress_receive(0u) && ap_progress_receive(9u));
    CHECK(saves[0]==before_progress+3 && ap_progress_owned()==(1u|(1u<<9)));
    CHECK(ap_progress_receive(9u) && !ap_progress_receive(23u) && saves[0]==before_progress+3);
    INCOMING_ITEM=3860402u;INCOMING_FLAG=1u;
    CHECK(ap_copy_room_load(1,0)==0 && !INCOMING_FLAG && !ap_progress_owned());
    CHECK(WORLD[2]==1 && WORLD[1]==0);START();
    CHECK(ap_progress_owned()==(1u|(1u<<9)));
    SAVE_SLOT=1;CHECK(ap_copy_room_load(1,1)==0);START();
    CHECK(!ap_progress_owned() && WORLD[2]==0);
    /* Separate epoch-bound recovery transaction; no delivery flag or counter ACK. */
    unsigned before_restore=saves[1];
    uint32_t *restore=(uint32_t *)AP_PROGRESS_RESTORE_ADDRESS;
    volatile uint32_t *counter=(uint32_t *)0x0203B010u;
    *counter=4u;
    restore[0]=(1u | (1u<<9));restore[1]=CTX->epoch-1u;
    ap_copy_room_poll();CHECK(!ap_progress_owned() && !restore[1] && saves[1]==before_restore);
    restore[1]=CTX->epoch;INCOMING_FLAG=1u;
    ap_copy_room_poll();CHECK(!ap_progress_owned() && !restore[1] && INCOMING_FLAG==1u);
    INCOMING_FLAG=0;
    fail_save=1;restore[1]=CTX->epoch;ap_copy_room_poll();
    CHECK(!ap_progress_owned() && WORLD[2]==0 && *counter==4u);
    fail_save=0;restore[1]=CTX->epoch;ap_copy_room_poll();
    CHECK(ap_progress_owned()==(1u|(1u<<9)) && WORLD[2]==1 && *counter==4u && !INCOMING_FLAG);
    unsigned after_restore=saves[1];
    restore[1]=CTX->epoch;ap_copy_room_poll();
    CHECK(saves[1]==after_restore && *counter==4u);
    restore[1]=CTX->epoch;SAVE_SLOT=0;CHECK(ap_copy_room_load(1,0)==0 && !restore[1]);START();
    CHECK(ap_progress_owned()==(1u|(1u<<9)) && *counter==4u);
    SAVE_SLOT=1;CHECK(ap_copy_room_load(1,1)==0);START();
    CHECK(ap_progress_owned()==(1u|(1u<<9)) && *counter==4u);
    /* Even a manual native-file copy cannot carry AP ownership into slot 2. */
    memcpy(files[2],files[0],sizeof(files[0]));files[2][2]=1;
    SAVE_SLOT=2;CHECK(ap_copy_room_load(1,2)==0);START();
    CHECK(!ap_progress_owned() && WORLD[2]==0);
    /* Stale native mirror state plus a different exact seed/slot token. */
    memcpy((void*)AUTH,"fedcba9876543210",16);files[0][2]=1;
    SAVE_SLOT=0;CHECK(ap_copy_room_load(1,0)==0);START();
    CHECK(!ap_progress_owned() && WORLD[2]==0 && PROGRESS==0);
    SAVE_SLOT=0;ap_copy_room_clear(1);START();
    fail_save=1;
    CHECK(!ap_copy_room_receive_starting_mirror());
    CHECK(!ap_copy_room_access_owned(AP_STARTING_MIRROR_OWNED));
    INCOMING_ITEM=AP_STARTING_MIRROR_ITEM; INCOMING_FLAG=1u;
    SAVE_SLOT=1; CHECK(ap_copy_room_load(1,1)==0 && !INCOMING_FLAG); START();
    CHECK(!ap_copy_room_access_owned(AP_STARTING_MIRROR_OWNED));
    fail_save=0;
    SAVE_SLOT=0; CHECK(ap_copy_room_load(1,0)==0); START();
    CHECK(ap_copy_room_receive_starting_mirror());
    CHECK(files[0][26] & AP_STARTING_MIRROR_OWNED);
    memset((void*)CTX,0,sizeof(*CTX));
    memset(WORLD,0,sizeof(files[0]));
    CHECK(ap_copy_room_load(1,0)==0); START();
    CHECK(ap_copy_room_access_owned(AP_STARTING_MIRROR_OWNED));
    ap_copy_room_clear(1); START();
    /* Execute both shipping pollers: Phone refresh must not erase a Goal run. */
    SAVE_SLOT=0;ap_copy_room_clear(1);START();
    const struct ApGoalDoor *door=&ap_goal_doors[0];
    U16(KIRBY+0x60u)=door->destination;U8(KIRBY+0x100u)=6u;
    ap_goal_enter(RUN,CTX->epoch,door->pointer,door->source,door->destination);
    CHECK(RUN->phase==1u && RUN->epoch==CTX->epoch && RUN->bit==door->bit);
    for(unsigned i=0;i<20;i++) { ap_phone_poll();ap_goal_poll(); }
    CHECK(RUN->phase==1u && RUN->epoch==CTX->epoch && RUN->bit==door->bit);
    ap_goal_start(RUN,CTX->epoch,door->destination,0x03002000u,1u);
    for(unsigned i=0;i<20;i++) { ap_phone_poll();ap_goal_poll(); }
    CHECK(RUN->phase==2u && RUN->star==0x03002000u);
    /* Drive native callback and shipping origin/lifecycle gates together.
     * No bonus callback or score is supplied: a normal landing still counts. */
    const uintptr_t star=0x03002000u;
    U8(star+0xB5u)=1u;
    U16(star+0x60u)=door->destination;
    U32(star+0x78u)=0x0800D2E1u;
    ap_goal_landed_callback((void*)star);
    CHECK(gems==0 && !(RECORD[4]&AP_GOAL_FLAGS));
    landed_finishes=1;
    ap_goal_landed_callback((void*)star);
    CHECK(gems==1 && RECORD[4]==(AP_COPY_TAG|(1u<<(door->bit+2u))));
    ap_goal_landed_callback((void*)star);
    CHECK(gems==1);
    ap_copy_room_poll();
    CHECK(ap_copy_room_load(1,0)==0);START();
    U16(KIRBY+0x60u)=door->destination;
    U8(KIRBY+0x100u)=6u;
    ap_goal_enter(RUN,CTX->epoch,door->pointer,door->source,door->destination);
    ap_goal_start(RUN,CTX->epoch,door->destination,star,1u);
    ap_goal_landed_callback((void*)star);
    CHECK(gems==1 && RECORD[4]==(AP_COPY_TAG|(1u<<(door->bit+2u))));
    /* Each Goal Game bit is independent of both permission bits. */
    for(unsigned bit=0;bit<16;bit++) {
        SAVE_SLOT=0;ap_copy_room_clear(1);START();
        ap_copy_room_complete_goal(bit);
        CHECK(RECORD[4]==(AP_COPY_TAG|(1u<<(bit+2u))));
        CHECK(!ap_copy_room_access_owned(AP_ACCESS_MASK));
        ap_copy_room_grant_access(2u);
        CHECK(RECORD[4]==(AP_COPY_TAG|2u|(1u<<(bit+2u))));
        CHECK(!ap_copy_room_owned() && ap_copy_room_access_owned(2u)==2u);
        COMMAND(1);
        CHECK(RECORD[4]==(AP_COPY_TAG|3u|(1u<<(bit+2u))));
        CHECK(ap_copy_room_load(1,0)==0);START();
        CHECK(RECORD[4]==(AP_COPY_TAG|3u|(1u<<(bit+2u))));
    }
    /* Old main Phone-only and old Goal2 records are ambiguous: neither is
     * silently imported as new permissions or new completion evidence. */
    const uint32_t old_flags[]={0x43500000u,0x43500001u,0x43500002u,0x43500003u,0x4351FFFFu};
    for(unsigned i=0;i<sizeof(old_flags)/sizeof(old_flags[0]);i++) {
        SAVE_SLOT=0;ap_copy_room_clear(1);START();
        RECORD[4]=old_flags[i];
        CHECK(!ap_copy_room_epoch());
        START();CHECK(ap_copy_room_epoch() && RECORD[4]==AP_COPY_TAG);
        CHECK(!ap_copy_room_access_owned(AP_ACCESS_MASK));
    }
    /* Mini-boss defeat flags persist per slot in WORLD[16..17] and clear on wrong seed. */
    SAVE_SLOT=0;ap_copy_room_clear(1);START();
    CHECK(ap_copy_room_complete_miniboss(0u) && ap_copy_room_complete_miniboss(33u));
    CHECK(!ap_copy_room_complete_miniboss(0u) && !ap_copy_room_complete_miniboss(34u));
    for(unsigned i=0;i<61;i++)ap_copy_room_poll();
    CHECK(!CTX->dirty && files[0][16]==1u && files[0][17]==(AP_MINIBOSS_FLAGS_HI_TAG|2u));
    memset((void*)CTX,0,sizeof(*CTX));
    memset(WORLD,0,sizeof(files[0]));
    CHECK(ap_copy_room_load(1,0)==0);START();
    CHECK(MINIBOSS_FLAGS_LO==1u && MINIBOSS_FLAGS_HI==(AP_MINIBOSS_FLAGS_HI_TAG|2u));
    /* Wrong seed is never migrated from native word18 or old record. */
    ((uint32_t*)AUTH)[3]^=1;SAVE_SLOT=2;CHECK(ap_copy_room_load(1,2)==0);START();
    CHECK(!ap_copy_room_owned());COMMAND(0);CHECK(files[2][26]==AP_COPY_TAG);
    SAVE_SLOT=0;CHECK(ap_copy_room_load(1,0)==0);START();
    CHECK(MINIBOSS_FLAGS_LO==0u && MINIBOSS_FLAGS_HI==0u);
    for(unsigned slot=3;slot<5;slot++) {
        SAVE_SLOT=slot;ap_copy_room_clear(1);START();CHECK(!ap_copy_room_epoch());
    }
    return 0;
}
'''
    cfile, exe = tmp_path / "runtime.c", tmp_path / "runtime"
    cfile.write_text(source)
    result = subprocess.run([cc, "-std=c99", "-Wno-attributes", "-I", str(payload), str(cfile), "-o", str(exe)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([str(exe)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
