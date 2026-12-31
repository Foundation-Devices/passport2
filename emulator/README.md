<!--
SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The emulated Passport Core

`core-emu` emulates a Passport Core: the STM32H753 of
[stm32h7-rax](https://github.com/GPTechinno/stm32h7-rax) (rax's Cortex-M7 with the
peripherals of the chip) and the devices of the board around it. It runs the unmodified
bootloader and firmware: the files a real Passport runs, the signed releases included.
`core-launcher` shows it in a window ([Blit](https://github.com/nicoburniske/blit)), as
prime-launcher does for the Passport Prime.

This is not the simulator of `../simulator`, which runs the MicroPython code of the firmware
on the computer with Python stand-ins for the hardware.

**Test wallets only.** Every key of an emulated Passport comes from one 64-bit seed in its
state directory (`seed`): the identity of the chip, the secure element, the noise source.
Anyone with that file has the wallets. Never send funds to them.

## Run

Unix only (core-emu uses Unix sockets), tried on Linux. The window is Wayland only on Linux,
and its file choosers need `xdg-desktop-portal` (else, a client of `--listen` gives the files).

```sh
nix develop ..#emulator          # or, with direnv: echo 'use flake ..#emulator' > .envrc
just build
just run --bootloader BOOTLOADER --firmware FIRMWARE    # the window
just emu --bootloader BOOTLOADER --firmware FIRMWARE    # headless, the console on stdout
```

The recipes run in `emulator/`: paths are from there.

- `BOOTLOADER`: `../ports/stm32/boards/Passport/bootloader/arm/release/bootloader-COLOR-LIGHT.elf`
  (or its `.bin`, without the secrets that `add-secrets` appends), from
  `just build-bootloader color`. The mono Passport (Founders Edition) runs the Gen 1 bootloader
  of [passport-firmware](https://github.com/Foundation-Devices/passport-firmware), which this
  repository does not build: `just mono-bootloader` builds it in
  `work/passport-firmware/ports/stm32/boards/Passport/bootloader/arm/release/bootloader.elf`.
- `FIRMWARE`: the file of a release, for example `v2.3.11-passport.bin` of
  [the releases](https://github.com/Foundation-Devices/passport2/releases) (`-founders-` for
  the mono Passport), or `../ports/stm32/build-Passport/firmware-COLOR.bin` signed with cosign.

The Passport lives in `~/.foundation/core-emu/color` (or `mono`): its internal flash, its
serial flash, its EEPROM, its secure element and the seed of its identity. A new one is what
the factory ships: the bootloader provisions it at its first boot (the pairing secret in the
flash, the configuration of the secure element), and it keeps its PIN, its seed and its
settings from one run to the next. `--fresh` (or New Passport in the window, once it knows both
images) starts a new one: it deletes these files of the state directory, and nothing else. `--seed N` gives a new
Passport its seed, for the same Passport each time; else the seed comes from the clock.
A different firmware file given later is installed in place of the one in the flash.

`--user-pubkey FILE` gives a new Passport a developer's public key (the 88-byte `-pub.bin`
file that Settings > Advanced > Developer PubKey > Install PubKey takes, `beta-pub.bin` of a
beta release): its first boot runs firmware signed with that key. A real Passport cannot: at
its first boot the bootloader checks the firmware with the key before it provisions the secure
element, which reads no slot before its data is locked, and the provisioning writes zeros over
the key. The emulated secure element gives the key to that read, and writes it in its slot (10)
when its data is locked, as Install PubKey would right after. A Passport provisioned already
must have that key, or start again with `--fresh`. A key that Install PubKey refuses, not a point
of secp256k1 (all zeros, for one), stops core-emu at its start.

These memories are saved together, as of one instant, like a Passport that loses its power
then: every 2 seconds when they changed, after each command of a script, at the end, and on
Ctrl-C (SIGINT, SIGTERM, SIGHUP). A kill loses 2 seconds of the run at most. Only the user can
read them: the secure element holds the seed of the wallet in clear.

Every option is a flag and an environment variable (`CORE_EMU_FIRMWARE`, `CORE_EMU_BOOTLOADER`,
`CORE_EMU_SCREEN`, `CORE_EMU_STATE`, `CORE_EMU_SEED`, `CORE_EMU_USER_PUBKEY`, `CORE_EMU_BATTERY`,
`CORE_EMU_SD`, `CORE_EMU_CAMERA`, `CORE_EMU_SCALE` (1, 1.5 or 2), `CORE_EMU` for the emulator
of the launcher, `CORE_EMU_LISTEN`); in the launcher, a control of the window too, but for the
seed, the key and the socket.

The window shows the Passport as the simulator does (`../simulator/background-gen1.2.png`
for the color one, `background-gen1.png` for the Founders Edition), with the screen of the
emulator in it; a click on a key of the picture presses it. The panel shows the speed of the
emulator each second: millions of instructions of the core per second, and the ratio of
virtual time to real time. The keys of the computer are the keys of the Passport too: digits,
`*`, `#`, arrows, Enter (OK), Escape or Backspace (×). P is the power button, S writes the
screen to `core-N.png`.

`--listen SOCKET` lets a program, a test harness for example, drive the Passport beside the
person at the window. A client of this Unix socket sends the command lines of the control socket
(`core-emu/src/control.rs`) and gets the answer of each as core-emu sends it, and nothing else:
no frames (`screenshot FILE` instead) and no speed. Clients can be several: each gets the answers
of its own lines only. A line that is not UTF-8 gets an error and does not reach core-emu. A line
that core-emu does not answer, as it ended or the window started a new one, gets an error; `quit`
ends core-emu, and the launcher with it. The panel shows the choices of the window only: a card, a
picture or a battery level from a client is not on it, and a new core-emu starts without it. Only
the user can connect, from the start. The launcher removes the socket at its end, and replaces the
one of a launcher that was killed (a socket that refuses connections); anything else at that path
stops it. Launchers lock `SOCKET.lock`, a file that stays, from their start to their end, so a
second launcher at the same path stops too.

### Headless

`core-emu` runs a script (`--script FILE`, `-c COMMAND`; a line that starts with `#` is a
comment), then `--until TEXT` (the console) and `--seconds N`, and writes
`--screenshot FILE`. With none of these, it runs until the Passport turns itself off. The
commands (see `core-emu/src/script.rs`): `wait SECONDS`, `key NAME down|up`, `press NAME...`,
`until TEXT`, `power down|up`, `battery PERCENT`, `sd FILE|off`, `camera FILE|off`,
`flash cut COUNT program|erase|any [FRACTION]|off`, `flash fault once|always|off`,
`screenshot FILE`, `get run-state|time|pc|registers|console|stats|camera|flash`, `peek ADDRESS`,
`string ADDRESS` (memory only: a read of a peripheral can change it). `get camera` answers
whether the firmware has the camera on (while a QR scanner is open) and how many frames the
DCMI took since core-emu started: `on 42`, `off 42`.

The serial flash is saved as a power cut would leave it: a program or an erase still BUSY is
part done: the cells it changes, in the order it changes them, are new up to the share of
its time gone by, and old after. For the tests of torn writes, `flash cut 3 erase 0.5` takes
the power halfway through the third next erase: the chip takes no command after it, and the
run state is `off: the power was cut during a serial flash operation`. `get flash` counts
the programs, erases and reads since core-emu started, to aim at one.
`flash fault once` gives the first byte of the next read wrong, `flash fault always` that of
every read, another value each time: a flaky bus, for the firmware's redundant reads.

An SPI frame takes its bits at the clock the firmware sets: the SPI's kernel clock (120 MHz
on SPI4 from APB2) through its prescaler, so a faster flash clock makes reads faster, as on
the board. `get flash` also gives the fastest SCK the serial flash saw and how many commands
were faster than its data sheet allows (50 MHz for Read Data, 03h; 133 MHz for the others),
which core-emu logs once per opcode: `programs 2 erases 1 reads 9 fastest-mhz 7.5 too-fast 0`.
Such a command still works here. core-emu doesn't model the board's signal integrity, which
can fail below those limits.

```sh
just emu --fresh --seed 1 --bootloader BOOTLOADER --firmware v2.3.11-passport.bin \
    -c "wait 20" -c "press ok" --seconds 5 --screenshot work/out.png
```

Virtual time only: a run with the same state and the same commands does the same thing.
With the launcher (`--control FD`), the machine runs at the pace of a real Passport.

### Finding where it stops

- `--log` prints the first access to each peripheral register that has no model, with its PC.
- `CORE_EMU_TRACE=se` prints the commands and answers of the secure element.
- `-c "wait 6" -c "get registers"` and `-c "string ADDRESS"` read the core and memory where
  it stands; `arm-none-eabi-addr2line -f -e bootloader-COLOR-LIGHT.elf PC` names the function
  of the bootloader. A firmware stuck in a loop that toggles the LEDs is MicroPython's
  `__fatal_error`: its message is the string at `r7`.

## Layout

```
core-emu/        the machine (library and program)
  src/machine.rs     the chip, the board, the state directory, the run loop
  src/board.rs       the board: which device each pin and bus of the chip reaches
  src/devices/       ST7789 LCD, Sharp LS018B7DH02 LCD, ADP5587 keypad, ATECC608A (from
                     prime-rax), W25Q64 or MX25V1635F flash, CAT24C04 EEPROM, BQ27520 fuel gauge, OVM7690
                     camera, microSD card
  src/control.rs     the control socket (the protocol of prime-rax)
  src/script.rs      the commands
  src/image.rs       the images and the layout of the flash
  src/file.rs        the files of the state directory
launcher/        core-launcher: the window (face.rs, window.rs), Blit's drawing (graphics.rs),
                 the start of core-emu (emu.rs), the client of the control socket (link.rs,
                 from prime-launcher), the socket of --listen (listen.rs)
```

## The board

From the schematic of the main PCBA (FD-KL-ASM-SUB-PCBA-MAIN) and the drivers of the bootloader
and the firmware:

| Chip | Device |
|---|---|
| SPI1, PA15 CS, PE15 D/C, PA8 RST | ST7789 240 × 320 LCD (color); Sharp LS018B7DH02 230 × 303 (mono) |
| SPI4, PE11 CS | serial flash: W25Q64JV, 8 MB (color), MX25V1635F, 2 MB (mono), where an address past the end wraps around (settings, updates; supply-chain key at 0 in the factory, color only: the mono one has it at 0x081E0000 in the internal flash) |
| I2C2 | ADP5587 keypad controller (0x34), CAT24C04 EEPROM (0x50), BQ27520 fuel gauge (0x55) |
| UART4 TX (PA0), half duplex | ATECC608A secure element, single-wire interface |
| USART2 | the console, 115200 |
| PB0, PE3, PE8-10 | power button, microSD detect, charger and fuel gauge lines |
| PD14 (color), PB2 (mono) | power latch |
| ADC2 (PD8-PD10 enables), SDMMC1, DCMI + I2C1 | avalanche noise, battery voltage (mono), microSD, OVM7690 camera |

## Dependencies

Blit comes from crates.io (its `blit` crate is published as blit-ui). stm32h7-rax is a git
dependency at a fixed revision (`rev` in `Cargo.toml`) and pins rax by revision too. The
recipes build with `--locked`; `just bump` moves stm32h7-rax to the head of its main branch.

## Status

Runs the release color bootloader and the official firmware: first-boot provisioning of the
secure element, the signature checks, MicroPython up to the setup screens, the keys, the
settings in the serial flash. A run with the fast loop of rax is the same as one with its
reference interpreter (`CORE_EMU_REFERENCE=true`), byte for byte.

Runs the mono Passport too, with the release build of its Gen 1 bootloader and the official
founders firmware: the first boot, the manual setup (PIN, a new seed and its microSD backup) to
the home screen, the shutdown, and the next boot with its PIN.

Wired but not run end to end yet: the flows of the microSD card (updates, and backups on the
color Passport) and of the camera (QR codes). To do: the console's input.
