# KirbyAM native GBA payload Makefile.
#
# Select a regional ROM profile via REGION=<name> (defaults to `us`, backed by
# ../rom_profiles/us.json). Running `make` automatically regenerates the C, GAS,
# and GNU ld symbol headers for the selected region before compiling objects.
#
# Examples:
#   make                   # build USA payload.bin + color_payload.bin
#   make REGION=us clean all
#   make REGION=eu all     # build European payload.bin + color_payload.bin
#   make REGION=jp-rev1 all

PREFIX  :=
CC      := arm-none-eabi-gcc
OBJCOPY := arm-none-eabi-objcopy
REGION  ?= us

# GNU make defaults RM to `rm -f`; on native Windows hosts, prefer cmd's `del`
# and `python` (avoiding the Windows Store `python3` alias).
ifeq ($(OS),Windows_NT)
RM     := cmd /C del /Q /F
PYTHON ?= python
else
PYTHON ?= python3
endif

# Preserve existing local devkitPro defaults when installed at the historical path.
ifneq ("$(wildcard C:/devkitPro/devkitARM/bin/arm-none-eabi-gcc.exe)","")
CC      := C:/devkitPro/devkitARM/bin/arm-none-eabi-gcc.exe
OBJCOPY := C:/devkitPro/devkitARM/bin/arm-none-eabi-objcopy.exe
endif

PROFILE_JSON := ../rom_profiles/$(REGION).json
PROFILE_GEN_DEPS := $(PROFILE_JSON) $(wildcard ../rom_profiles/*.json) ../rom_profile.py generate_rom_profile.py
GENERATED_PROFILE_FILES := \
	generated_rom_symbols.h \
	generated_rom_symbols.inc \
	generated_rom_layout.ld \
	generated_minor_chests.inc \
	generated_ground_items.inc \
	generated_goal_game_doors.inc

CFLAGS  := -mthumb -mcpu=arm7tdmi -Os -ffreestanding -fno-builtin -fno-jump-tables -fno-tree-switch-conversion -nostdlib -Wall -Wextra
LDFLAGS := -T linker.ld -nostdlib

.PHONY: all clean profile-headers

all: profile-headers payload.bin color_payload.bin

# Regenerate regional headers whenever the selected profile changes (idempotent:
# generate_rom_profile.py only rewrites files whose content actually changed).
profile-headers: $(PROFILE_GEN_DEPS)
	$(PYTHON) generate_rom_profile.py --region $(REGION)

$(GENERATED_PROFILE_FILES): | profile-headers

payload.elf: ap_payload.o ap_hook.o color_payload.o copy_room.o goal_game.o phone.o battery.o battery_hook.o fileselect.o candy912_fuse.o retain_ability.o ground_item.o ability_decay.o amnesia.o miniboss.o linker.ld generated_rom_layout.ld
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $(filter %.o,$^) -lgcc

ap_payload.o: ap_payload.c generated_rom_symbols.h generated_minor_chests.inc ground_item.h ground_item_runtime_logic.h title_badge_runtime_logic.h random_teleport_runtime_logic.h boss_shard_art_runtime.h reward_art.h shard_award_runtime.h trap_reward_art.h reward_art_config.h visit_reward_art_runtime.h generated_visit_reward_art_rooms.inc chest_reward_art.h chest_reward_art_runtime.h receipt_sound_runtime.h receipt_visual_runtime.h goal_game_runtime_logic.h copy_room.h phone.h battery.h battery_runtime_logic.h area_key_objects.inc statue_runtime_logic.h statue_art_runtime.h statue_logo.h minor_chest_runtime_logic.h lever_runtime_logic.h vitality_runtime_logic.h hub_connection_runtime_logic.h hub_save_logic.h area_boss_goal_runtime_logic.h generated_hub_switch_tables.inc color_runtime_logic.h color_tables.h enemy_runtime_logic.h candy_runtime_logic.h transition_runtime_logic.h transition_route_logic.h room_rando_runtime_logic.h ability_decay.h ability_decay_runtime_logic.h amnesia.h amnesia_runtime_logic.h dark_mind_eye_skip_runtime_logic.h
	$(CC) $(CFLAGS) -c -o $@ $<

ap_hook.o: ap_hook.s generated_rom_symbols.inc
	$(CC) $(CFLAGS) -c -o $@ $<

payload.bin: payload.elf
	$(OBJCOPY) -O binary --remove-section=.apcolors $< $@

clean:
	-$(RM) *.o payload.elf payload.bin color_payload.bin

color_tables.h: ../data/colors.json ../color_registry.py generate_colors.py
	$(PYTHON) generate_colors.py

color_payload.o: color_payload.c generated_rom_symbols.h color_runtime_logic.h color_tables.h
	$(CC) $(CFLAGS) -c -o $@ $<

color_payload.bin: payload.elf
	$(OBJCOPY) -O binary --only-section=.apcolors $< $@

copy_room.o: copy_room.c generated_rom_symbols.h copy_room.h battery.h battery_runtime_logic.h phone.h miniboss_runtime_logic.h
	$(CC) $(CFLAGS) -c -o $@ $<

phone.o: phone.c generated_rom_symbols.h phone.h phone_runtime_logic.h copy_room.h
	$(CC) $(CFLAGS) -c -o $@ $<

battery.o: battery.c generated_rom_symbols.h battery.h battery_runtime_logic.h phone.h copy_room.h
	$(CC) $(CFLAGS) -c -o $@ $<

battery_hook.o: battery_hook.s generated_rom_symbols.inc
	$(CC) $(CFLAGS) -c -o $@ $<

goal_game.o: goal_game.c generated_rom_symbols.h reward_art.h reward_art_config.h copy_room.h goal_game_runtime_logic.h generated_goal_game_doors.inc
	$(CC) $(CFLAGS) -c -o $@ $<

candy912_fuse.o: candy912_fuse.c generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<

retain_ability.o: retain_ability.c retain_ability_runtime_logic.h generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<

fileselect.o: fileselect.c generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<

ground_item.o: ground_item.c ground_item.h ground_item_runtime_logic.h generated_rom_symbols.h generated_ground_items.inc reward_art.h reward_art_config.h boss_shard_art_runtime.h chest_reward_art_runtime.h
	$(CC) $(CFLAGS) -c -o $@ $<

ability_decay.o: ability_decay.c ability_decay.h ability_decay_runtime_logic.h copy_room.h generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<

amnesia.o: amnesia.c amnesia.h amnesia_runtime_logic.h ability_decay.h ability_decay_runtime_logic.h copy_room.h generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<

miniboss.o: miniboss.c miniboss_runtime_logic.h copy_room.h reward_art.h reward_art_config.h generated_rom_symbols.h
	$(CC) $(CFLAGS) -c -o $@ $<
