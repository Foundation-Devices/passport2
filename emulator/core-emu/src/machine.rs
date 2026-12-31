// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The machine: the chip of stm32h7-rax, the board around it, and the state
//! directory that keeps the Passport between runs.
//!
//! The state directory holds the memories that keep their content when the
//! Passport is off: `flash.bin` (the 2 MB of the internal flash: bootloader,
//! its ROM secrets, firmware, settings), `spiflash.bin` (8 MB), `eeprom.bin`
//! (512 bytes), `se.bin` (the secure element), and `seed`, which gives this
//! Passport its identity (the unique ID of the chip, the serial number of the
//! secure element, the supply-chain key of the factory).
//!
//! A new Passport is what the factory ships: the bootloader and the firmware
//! in the internal flash with blank ROM secrets, an unconfigured secure
//! element, and the supply-chain key at the start of the serial flash (color)
//! or in the user settings sector of the internal flash (mono). The
//! bootloader provisions it at its first boot.
//!
//! The memories are saved together, as of one instant, like a Passport that
//! loses its power then: every few seconds, after each command of a script, and
//! at the end. Only the user can read them (the secure element holds the seed of
//! the wallet in clear).

use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use stm32h7_rax::devices::adc::AdcInput;
use stm32h7_rax::devices::dcmi::CameraSensor;
use stm32h7_rax::devices::gpio::GpioWatcher;
use stm32h7_rax::devices::i2c::I2cDevice;
use stm32h7_rax::devices::rcc::{RESET_IWDG1, RESET_SOFTWARE};
use stm32h7_rax::devices::sdmmc::{SdCard, SdResponse};
use stm32h7_rax::devices::spi::SpiDevice;
use stm32h7_rax::devices::usart::{Answer, UartDevice};
use stm32h7_rax::{Config, Event, Stm32h7};

use crate::board::{
    ADC_BOARD, Board, BoardConfig, I2C_BOARD, I2C_CAMERA, SDMMC_CARD, SPI_FLASH, SPI_LCD, ToChip, UART_CONSOLE,
    UART_SE, serial_flash,
};
use crate::control::{DISPLAY_ON, Frame};
use crate::devices::cat24c04;
use crate::devices::rng::Rng;
use crate::devices::sdcard::Response;
use crate::file;
use crate::image::{self, FLASH_BASE, FLASH_SIZE, FW_END, Image, Screen, USER_SETTINGS};

pub const PS_PER_S: u64 = 1_000_000_000_000;
pub const PS_PER_MS: u64 = 1_000_000_000;
const HSE_HZ: u32 = 8_000_000;
/// The longest run between two looks at the board: the edges of the inputs
/// (the fuel gauge's pulse is measured in milliseconds) are this precise.
const MAX_SLICE: u64 = PS_PER_MS / 10;
/// The internal flash erases a sector in 1 s (typical): faster here, or a
/// firmware update busy-waits for minutes of host time.
const SECTOR_ERASE: u64 = 50 * PS_PER_MS;
const BANK_ERASE: u64 = 500 * PS_PER_MS;

pub struct Options {
    pub screen: Screen,
    pub state: PathBuf,
    pub bootloader: Option<PathBuf>,
    pub firmware: Option<PathBuf>,
    /// State of charge of the battery, %.
    pub battery: u8,
    /// Run every instruction through the reference interpreter of rax, not
    /// its fast loop (the same results, slower: for checking).
    pub reference: bool,
    /// The image of a microSD card in the slot.
    pub sd: Option<PathBuf>,
    /// The picture the camera sees (PNG).
    pub camera: Option<PathBuf>,
    /// The seed of a new Passport (else from the clock). A Passport keeps its
    /// seed in its state directory.
    pub seed: Option<u64>,
    /// A developer's public key file (`-pub.bin`) for the secure element of a new Passport.
    pub user_pubkey: Option<PathBuf>,
}

/// The files of a state directory: `forget` deletes these and nothing else.
const STATE_FILES: [&str; 5] = ["flash.bin", "spiflash.bin", "eeprom.bin", "se.bin", "seed"];
/// The longest host time between two saves of the memories that changed.
const SAVE_PERIOD: Duration = Duration::from_secs(2);
/// The slot of the developer's public key in the secure element (`KEYNUM_user_fw_pubkey`).
const SE_USER_PUBKEY: usize = 10;

/// The public key of a developer's `-pub.bin` file, as Install PubKey takes it: 88 bytes, the
/// key in the last 64, x then y of a point of secp256k1.
fn user_pubkey(path: &Path) -> Result<Vec<u8>, String> {
    let bytes = file::read(path)?;
    if bytes.len() != 88 {
        return Err(format!("{}: not a public key file of 88 bytes (-pub.bin)", path.display()));
    }
    let key = &bytes[24..];
    k256::PublicKey::from_sec1_bytes(&[&[0x04][..], key].concat())
        .map_err(|_| format!("{}: its key is not a point of secp256k1", path.display()))?;
    Ok(key.to_vec())
}

/// Deletes the Passport of the state directory `state`: its files, then the
/// directory if nothing else is in it.
pub fn forget(state: &Path) -> Result<(), String> {
    for name in STATE_FILES {
        for path in [state.join(name), state.join(name).with_extension("new")] {
            match std::fs::remove_file(&path) {
                Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
                    return Err(format!("{}: {e}", path.display()));
                }
                _ => {}
            }
        }
    }
    // other files are not ours: they stay, and the directory with them
    std::fs::remove_dir(state).ok();
    Ok(())
}

/// Why the machine stopped.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Stop {
    /// The firmware turned the Passport off (the power latch).
    PoweredOff,
    /// The power went in the middle of a serial flash operation (the control's `flash cut`).
    PowerCut,
    /// The core stopped: an undefined instruction, a bus error, a lockup.
    Fault {
        pc: u32,
        message: String,
    },
    Breakpoint {
        pc: u32,
    },
}

impl std::fmt::Display for Stop {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Stop::PoweredOff => write!(f, "the Passport turned itself off"),
            Stop::PowerCut => write!(f, "the power was cut during a serial flash operation"),
            Stop::Fault { pc, message } => write!(f, "fault at pc {pc:#010x}: {message}"),
            Stop::Breakpoint { pc } => write!(f, "breakpoint at pc {pc:#010x}"),
        }
    }
}

/// The identity of a Passport, from the seed of its state directory.
struct Identity {
    seed: u64,
    uid: [u8; 12],
    se_serial: [u8; 6],
    spi_flash_id: [u8; 8],
    supply_chain_key: [u8; 32],
}

impl Identity {
    fn new(seed: u64) -> Self {
        let mut rng = Rng::new(seed);
        let mut identity =
            Identity { seed, uid: [0; 12], se_serial: [0; 6], spi_flash_id: [0; 8], supply_chain_key: [0; 32] };
        rng.fill(&mut identity.uid);
        rng.fill(&mut identity.se_serial);
        rng.fill(&mut identity.spi_flash_id);
        rng.fill(&mut identity.supply_chain_key);
        // the bootloader takes an all-0xFF key for a blank flash
        identity.supply_chain_key[0] &= 0x7F;
        identity
    }
}

/// Puts `image` in `flash` over `area` (offsets in the flash), the rest of
/// the area erased; whether the flash changed.
fn install(flash: &mut [u8], area: std::ops::Range<usize>, image: &Image) -> Result<bool, String> {
    let mut new = flash.to_vec();
    new[area.clone()].fill(0xFF);
    image::place(&mut new, area, image)?;
    let changed = new != flash;
    flash.copy_from_slice(&new);
    Ok(changed)
}

pub struct Machine {
    pub chip: Stm32h7,
    pub board: Arc<Mutex<Board>>,
    pub screen: Screen,
    state: PathBuf,
    /// The generation of the internal flash last saved.
    saved_flash: u64,
    saved_spi_flash: u64,
    saved_eeprom: u64,
    saved_se: u64,
    /// The host time of the last save.
    saved_at: Instant,
    pub stopped: Option<Stop>,
}

/// The content of a saved serial flash, for a chip of `size`. A Founders Edition from before
/// had one of 8 MB: the flash cache and the user settings, its last 256K, are at the end of
/// the chip of 2 MB too, where their addresses wrap around to.
fn fit_spi_flash(mut bytes: Vec<u8>, size: usize) -> Vec<u8> {
    const SETTINGS: usize = 256 << 10;
    if bytes.len() > size {
        let settings = bytes.split_off(bytes.len() - SETTINGS);
        bytes.truncate(size - SETTINGS);
        bytes.extend(settings);
    }
    bytes
}

impl Machine {
    pub fn new(options: Options) -> Result<Self, String> {
        let state = options.state;
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&state)
            .map_err(|e| format!("{}: {e}", state.display()))?;
        // the files of a Passport from before they were the user's only
        for name in STATE_FILES {
            let path = state.join(name);
            if path.exists() {
                std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600))
                    .map_err(|e| format!("{}: {e}", path.display()))?;
            }
        }
        let seed_path = state.join("seed");
        let seed = match std::fs::read_to_string(&seed_path) {
            Ok(text) => {
                let seed: u64 = text.trim().parse().map_err(|_| format!("{}: not a number", seed_path.display()))?;
                if options.seed.is_some_and(|wanted| wanted != seed) {
                    return Err(format!(
                        "{}: this Passport has the seed {seed}; --fresh for a new one with --seed",
                        state.display()
                    ));
                }
                seed
            }
            Err(_) => {
                let seed = options.seed.unwrap_or_else(|| {
                    std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH)
                        .map_or(1, |d| d.as_nanos() as u64)
                });
                file::write(&seed_path, format!("{seed}\n").as_bytes())?;
                seed
            }
        };
        let identity = Identity::new(seed);

        // The internal flash.
        let flash_path = state.join("flash.bin");
        let existing = flash_path.exists();
        let mut flash = if existing { file::read(&flash_path)? } else { vec![0xFF; FLASH_SIZE] };
        flash.resize(FLASH_SIZE, 0xFF);
        let bootloader_area = 0..(options.screen.bootloader_area() as usize - image::NVROM_SIZE);
        match &options.bootloader {
            Some(path) => {
                let image = Image::from_file(file::read(path)?, FLASH_BASE);
                let installed = install(&mut flash, bootloader_area, &image).map_err(|e| {
                    format!("{}: {e} (a bootloader with its secrets added? give the one without)", path.display())
                })?;
                if installed && existing {
                    eprintln!("core-emu: installed the bootloader of {}", path.display());
                }
            }
            None if !existing => return Err("a new Passport needs its bootloader (--bootloader)".into()),
            None => {}
        }
        let firmware_base = options.screen.firmware_header_base();
        match &options.firmware {
            Some(path) => {
                let bytes = file::read(path)?;
                let info = image::firmware_info(&bytes).map_err(|e| format!("{}: {e}", path.display()))?;
                if info.screen != options.screen {
                    return Err(format!(
                        "{}: a firmware for the {} Passport, not the {} one",
                        path.display(),
                        info.screen.name(),
                        options.screen.name()
                    ));
                }
                let area = (firmware_base - FLASH_BASE) as usize..(FW_END - FLASH_BASE) as usize;
                let image = Image::Raw { address: firmware_base, bytes };
                let installed = install(&mut flash, area, &image).map_err(|e| format!("{}: {e}", path.display()))?;
                if installed && existing {
                    eprintln!("core-emu: installed firmware {} ({}) in the internal flash", info.version, info.date);
                }
            }
            None if !existing => return Err("a new Passport needs its firmware (--firmware)".into()),
            None => {}
        }

        // The serial flash, the EEPROM.
        let spi_path = state.join("spiflash.bin");
        let spi_size = serial_flash(options.screen).size;
        let mut spi_flash =
            if spi_path.exists() { fit_spi_flash(file::read(&spi_path)?, spi_size) } else { vec![0xFF; spi_size] };
        if !existing {
            // where the first boot of each bootloader reads the key from, then erases it
            let key = match options.screen {
                Screen::Color => &mut spi_flash[..32],
                Screen::Mono => &mut flash[(USER_SETTINGS - FLASH_BASE) as usize..][..32],
            };
            key.copy_from_slice(&identity.supply_chain_key);
        }
        let eeprom_path = state.join("eeprom.bin");
        let eeprom = if eeprom_path.exists() { file::read(&eeprom_path)? } else { vec![0xFF; cat24c04::SIZE] };

        let mut board = Board::new(BoardConfig {
            screen: options.screen,
            seed: identity.seed,
            se_serial: identity.se_serial,
            se_state: Some(state.join("se.bin")),
            spi_flash,
            spi_flash_id: identity.spi_flash_id,
            eeprom,
            battery: options.battery,
            sd: options.sd,
            camera: options.camera,
        })?;
        if let Some(path) = &options.user_pubkey {
            let key = user_pubkey(path)?;
            if !board.se.provisioned() {
                board.se.preset(SE_USER_PUBKEY, &key);
            } else if board.se.slot(SE_USER_PUBKEY)[..key.len()] != key[..] {
                return Err(format!(
                    "{}: this Passport does not have the key of {}; --fresh for a new one with --user-pubkey",
                    state.display(),
                    path.display()
                ));
            }
        }

        let config = Config {
            hse_hz: HSE_HZ,
            uid: identity.uid,
            external_ram: Vec::new(),
            qspi_flash: Vec::new(),
            qspi_dual: false,
            boot_address: FLASH_BASE,
            seed: identity.seed,
        };
        let mut chip =
            Stm32h7::with_images(config, &[stm32h7_rax::machine::Image::Raw { address: FLASH_BASE, bytes: &flash }])?;
        // A loop that polls memory only (HAL_GetTick) can only end with an
        // interrupt: time jumps to it, as in WFI.
        chip.set_skip_busy_waits(true);
        // rax's fast loop of decoded instructions; the reference interpreter
        // gives the same run, slower
        chip.set_fast(!options.reference);
        let mut machine = Machine {
            chip,
            board: Arc::new(Mutex::new(board)),
            screen: options.screen,
            state,
            saved_flash: u64::MAX,
            saved_spi_flash: u64::MAX,
            saved_eeprom: u64::MAX,
            saved_se: u64::MAX,
            saved_at: Instant::now(),
            stopped: None,
        };
        machine.save()?;
        machine.attach();
        machine.give_board_to_chip();
        Ok(machine)
    }

    /// Wires the board to the peripherals of the chip.
    fn attach(&mut self) {
        let mut periph = self.chip.periph();
        periph.gpio_watcher = Some(Box::new(Wire(self.board.clone(), 0)));
        for uart in [UART_CONSOLE, UART_SE] {
            periph.usart(usize::from(uart)).device = Some(Box::new(Wire(self.board.clone(), uart)));
        }
        for bus in [SPI_LCD, SPI_FLASH] {
            periph.spi(usize::from(bus)).device = Some(Box::new(Wire(self.board.clone(), bus)));
        }
        for bus in [I2C_CAMERA, I2C_BOARD] {
            periph.i2c(usize::from(bus)).device = Some(Box::new(Wire(self.board.clone(), bus)));
        }
        periph.sdmmc(usize::from(SDMMC_CARD)).card = Some(Box::new(Wire(self.board.clone(), SDMMC_CARD)));
        periph.dcmi.sensor = Some(Box::new(Wire(self.board.clone(), 0)));
        periph.adc(usize::from(ADC_BOARD)).input = Some(Box::new(Wire(self.board.clone(), ADC_BOARD)));
        periph.flash.timing.sector_erase = [SECTOR_ERASE; 4];
        periph.flash.timing.bank_erase = [BANK_ERASE; 4];
    }

    pub fn board(&self) -> MutexGuard<'_, Board> {
        self.board.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Virtual time, picoseconds.
    pub fn now(&self) -> u64 {
        self.chip.now()
    }

    fn give_board_to_chip(&mut self) {
        let now = self.chip.now();
        let changes = self.board().service(now);
        if changes.is_empty() {
            return;
        }
        let mut periph = self.chip.periph();
        for change in changes {
            match change {
                ToChip::Input { port, pin, level } => periph.set_input(usize::from(port), u32::from(pin), level),
                ToChip::Receive { uart, bytes } => {
                    let frames: Vec<u16> = bytes.into_iter().map(u16::from).collect();
                    periph.usart(usize::from(uart)).receive(&frames);
                }
            }
        }
    }

    /// Runs for `duration` picoseconds of virtual time, or until the machine
    /// stops (then also in [`Machine::stopped`]).
    pub fn run_for(&mut self, duration: u64) -> Result<(), Stop> {
        if let Some(stop) = &self.stopped {
            return Err(stop.clone());
        }
        let end = self.chip.now().saturating_add(duration);
        while self.chip.now() < end {
            let now = self.chip.now();
            // an event already due is served after this slice, not a reason for an empty one
            let next = self.board().next_event(now).filter(|&t| t > now).unwrap_or(u64::MAX);
            let slice = (end - now).min(MAX_SLICE).min(next - now);
            let event = self.chip.run_for(slice);
            match event {
                None => {}
                Some(Event::SystemReset { .. }) => self.chip.system_reset(RESET_SOFTWARE),
                Some(Event::WatchdogReset { .. }) => self.chip.system_reset(RESET_IWDG1),
                Some(Event::Fault { pc, message }) => return Err(self.stop(Stop::Fault { pc, message })),
                Some(Event::Breakpoint { pc, .. }) => return Err(self.stop(Stop::Breakpoint { pc })),
            }
            if self.board().powered_off {
                return Err(self.stop(Stop::PoweredOff));
            }
            if self.board().flash.cut_due(self.chip.now()) {
                return Err(self.stop(Stop::PowerCut));
            }
            self.give_board_to_chip();
        }
        Ok(())
    }

    fn stop(&mut self, stop: Stop) -> Stop {
        self.stopped = Some(stop.clone());
        if let Err(e) = self.save() {
            eprintln!("core-emu: {e}");
        }
        stop
    }

    /// Saves the memories that changed when the last save is `SAVE_PERIOD` old: a kill loses
    /// that much of the run at most, and the memories stay in step.
    pub fn save_now_and_then(&mut self) {
        if self.saved_at.elapsed() >= SAVE_PERIOD
            && let Err(e) = self.save()
        {
            eprintln!("core-emu: {e}");
        }
    }

    /// Writes the memories that changed to the state directory: all their new files first,
    /// then their renames back to back, so that a kill leaves the memories of one save.
    pub fn save(&mut self) -> Result<(), String> {
        self.saved_at = Instant::now();
        let mut staged = Vec::new();
        let flash = self.chip.flash_generation();
        if flash != self.saved_flash {
            staged.push(file::stage(&self.state.join("flash.bin"), &self.chip.flash())?);
        }
        let board = self.board.clone();
        let board = board.lock().unwrap_or_else(|e| e.into_inner());
        // as a power cut now leaves it: an operation still BUSY part done (saved again once it ends)
        let persisted = board.flash.persisted(self.chip.now());
        let partial = matches!(persisted, std::borrow::Cow::Owned(_));
        if partial || board.flash.generation != self.saved_spi_flash {
            staged.push(file::stage(&self.state.join("spiflash.bin"), &persisted)?);
        }
        let spi_flash = if partial { u64::MAX } else { board.flash.generation };
        drop(persisted);
        let eeprom = crate::board::lock(&board.eeprom);
        let eeprom_generation = eeprom.generation;
        if eeprom_generation != self.saved_eeprom {
            staged.push(file::stage(&self.state.join("eeprom.bin"), &eeprom.bytes)?);
        }
        drop(eeprom);
        let se = board.se.generation;
        if se != self.saved_se {
            staged.push(file::stage(&self.state.join("se.bin"), &board.se.state())?);
        }
        drop(board);
        for file in staged {
            file.commit()?;
        }
        (self.saved_flash, self.saved_spi_flash, self.saved_eeprom, self.saved_se) =
            (flash, spi_flash, eeprom_generation, se);
        Ok(())
    }

    /// The picture of the screen, for the control client, as bright as the
    /// backlight makes it (color: TIM4 CH3).
    pub fn frame(&self) -> Frame {
        let (width, height, mut pixels, on) = self.board().picture();
        if self.screen == Screen::Color {
            let light = self.backlight();
            if light < 1.0 {
                for p in &mut pixels {
                    let scale = |c: u32| ((c as f64 * light) as u32).min(255);
                    *p = scale(*p >> 16 & 0xFF) << 16 | scale(*p >> 8 & 0xFF) << 8 | scale(*p & 0xFF);
                }
            }
        }
        Frame { width, height, state: if on { DISPLAY_ON } else { 0 }, pixels }
    }

    /// The backlight, 0 to 1: the duty of TIM4 CH3 for the full brightness
    /// of backlight.c (49999 of 65536) is 1; a timer not started yet, 1.
    pub fn backlight(&self) -> f64 {
        let mut periph = self.chip.periph();
        let timer = periph.timer(4);
        if !timer.enabled() || !timer.output_enabled(3) {
            return 1.0;
        }
        (timer.duty(3) * 65536.0 / 50000.0).clamp(0.0, 1.0)
    }

    /// The accesses to the peripherals with no model, since the last call.
    pub fn take_log(&mut self) -> Vec<String> {
        std::mem::take(&mut self.chip.periph().log)
    }
}

/// The board on the wires of the chip, and the number of the peripheral
/// (UART, SPI or I2C bus) it is on: the chip calls it from inside its bus
/// accesses, so it only records and answers, never calls back into the chip.
struct Wire(Arc<Mutex<Board>>, u8);

impl Wire {
    fn board(&self) -> MutexGuard<'_, Board> {
        self.0.lock().unwrap_or_else(|e| e.into_inner())
    }
}

impl GpioWatcher for Wire {
    fn output(&mut self, port: u8, pin: u8, level: bool, now: u64) {
        self.board().gpio_output(port, pin, level, now);
    }
}

impl UartDevice for Wire {
    fn transmit(&mut self, data: u16, baud: u32, now: u64) -> Option<Answer> {
        let (delay, bytes) = self.board().uart_transmit(self.1, data, baud, now)?;
        Some(Answer { delay, frames: bytes.into_iter().map(u16::from).collect() })
    }
}

impl SpiDevice for Wire {
    fn transfer(&mut self, word: u32, bits: u8) -> u32 {
        let mut board = self.board();
        let now = board.now();
        board.spi_transfer(self.1, word, bits, now, 0)
    }

    fn transfer_at(&mut self, word: u32, bits: u8, at: u64, sck_hz: u64) -> u32 {
        self.board().spi_transfer(self.1, word, bits, at, sck_hz)
    }

    fn nss(&mut self, active: bool) {
        self.board().spi_nss(self.1, active);
    }
}

impl I2cDevice for Wire {
    fn start(&mut self, address: u8, read: bool) -> bool {
        self.board().i2c(self.1).start(address, read)
    }

    fn write(&mut self, byte: u8) -> bool {
        self.board().i2c(self.1).write(byte)
    }

    fn read(&mut self) -> u8 {
        self.board().i2c(self.1).read()
    }

    fn stop(&mut self) {
        self.board().i2c(self.1).stop()
    }
}

impl SdCard for Wire {
    fn command(&mut self, index: u8, argument: u32) -> SdResponse {
        let Some(card) = self.board().sd.as_mut().map(|card| card.command(index, argument)) else {
            return SdResponse::None;
        };
        match card {
            Response::None => SdResponse::None,
            Response::Short(r) => SdResponse::Short(r),
            Response::Ocr(r) => SdResponse::ShortNoCrc(r),
            Response::Long(r) => SdResponse::Long(r),
        }
    }

    fn read_block(&mut self, buf: &mut [u8]) -> bool {
        self.board().sd.as_mut().is_some_and(|card| card.read_block(buf))
    }

    fn write_block(&mut self, data: &[u8]) -> bool {
        self.board().sd.as_mut().is_some_and(|card| card.write_block(data))
    }
}

impl CameraSensor for Wire {
    fn frame(&mut self) -> Vec<u8> {
        self.board().camera_frame()
    }
}

impl AdcInput for Wire {
    fn sample(&mut self, channel: u8, bits: u8) -> u32 {
        self.board().adc_sample(self.1, channel, bits)
    }
}

#[cfg(test)]
mod tests {
    use k256::elliptic_curve::sec1::ToEncodedPoint;

    use super::*;
    use crate::devices::w25q64;

    #[test]
    fn a_new_passport_has_the_supply_chain_key_where_its_bootloader_reads_it() {
        // the magic of the firmware header, as bytes
        for (screen, magic) in [(Screen::Color, b"PASS"), (Screen::Mono, b"SSAP")] {
            let dir = std::env::temp_dir().join(format!("core-emu-machine-{}-{}", std::process::id(), screen.name()));
            std::fs::create_dir_all(&dir).unwrap();
            let (bootloader, firmware) = (dir.join("bootloader.bin"), dir.join("firmware.bin"));
            std::fs::write(&bootloader, [0u8; 4]).unwrap();
            let mut header = vec![0u8; image::FW_HEADER_SIZE];
            header[..4].copy_from_slice(magic);
            std::fs::write(&firmware, header).unwrap();
            let machine = Machine::new(Options {
                screen,
                state: dir.join("state"),
                bootloader: Some(bootloader),
                firmware: Some(firmware),
                battery: 80,
                reference: false,
                sd: None,
                camera: None,
                seed: Some(1),
                user_pubkey: None,
            })
            .unwrap();
            let key = Identity::new(1).supply_chain_key;
            let at = (USER_SETTINGS - FLASH_BASE) as usize;
            let in_flash = machine.chip.flash()[at..at + 32] == key;
            let in_serial_flash = machine.board().flash.bytes[..32] == key;
            assert_eq!((in_flash, in_serial_flash), (screen == Screen::Mono, screen == Screen::Color), "{screen:?}");
            std::fs::remove_dir_all(&dir).unwrap();
        }
    }

    /// A color Passport in `dir`, its bootloader a loop that does nothing (`b .`).
    fn spinning(dir: &Path) -> Machine {
        std::fs::create_dir_all(dir).unwrap();
        let (bootloader, firmware) = (dir.join("bootloader.bin"), dir.join("firmware.bin"));
        // a stack, a reset handler, and the handler
        let mut code = 0x2400_1000u32.to_le_bytes().to_vec();
        code.extend((FLASH_BASE + 9).to_le_bytes());
        code.extend([0xFE, 0xE7]);
        std::fs::write(&bootloader, code).unwrap();
        let mut header = vec![0u8; image::FW_HEADER_SIZE];
        header[..4].copy_from_slice(b"PASS");
        std::fs::write(&firmware, header).unwrap();
        Machine::new(Options {
            screen: Screen::Color,
            state: dir.join("state"),
            bootloader: Some(bootloader),
            firmware: Some(firmware),
            battery: 80,
            reference: false,
            sd: None,
            camera: None,
            seed: Some(1),
            user_pubkey: None,
        })
        .unwrap()
    }

    #[test]
    fn a_founders_edition_saved_with_8_mb_keeps_its_settings() {
        const K: usize = 1 << 10;
        let mut old = vec![0xFF; 8 << 20];
        old[0] = 1; // a PSBT
        old[7936 * K] = 2; // the flash cache
        old[8064 * K] = 3; // the user settings
        old[8192 * K - 1] = 4;
        let new = fit_spi_flash(old.clone(), 2 << 20);
        assert_eq!(new.len(), 2 << 20);
        assert_eq!((new[0], new[1792 * K], new[1920 * K], new[2048 * K - 1]), (1, 2, 3, 4));
        assert_eq!(fit_spi_flash(new.clone(), 2 << 20), new, "saved with 2 MB: as it is");
        assert_eq!(fit_spi_flash(old.clone(), 8 << 20), old, "color");
    }

    #[test]
    fn a_cut_at_the_start_of_a_program_saves_none_of_it() {
        let dir = std::env::temp_dir().join(format!("core-emu-cut-{}", std::process::id()));
        let mut machine = spinning(&dir);
        let start = machine.now();
        {
            let mut board = machine.board();
            let flash = &mut board.flash;
            flash.arm_cut(Some(w25q64::Cut { kind: w25q64::Kind::Program, count: 1, fraction: 0.0 }));
            flash.set_now(start);
            let mut program = vec![0x02, 0, 0x10, 0];
            program.extend([0x00; 16]);
            for bytes in [vec![0x06], program] {
                flash.select(false);
                for b in bytes {
                    flash.transfer(b);
                }
                flash.select(true);
            }
        }
        // the machine sees the cut only at the end of its first slice, a quarter into the program
        assert_eq!(machine.run_for(PS_PER_MS), Err(Stop::PowerCut));
        assert!(machine.now() > start);
        let saved = std::fs::read(dir.join("state").join("spiflash.bin")).unwrap();
        assert_eq!(saved[0x1000..0x1010], [0xFF; 16]);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_serial_flash_takes_its_bytes_at_the_clock_spi4_sets() {
        const GPIOE: u32 = 0x5802_1000;
        const SPI4: u32 = 0x4001_3400;
        const EOT: u32 = 1 << 3;
        let dir = std::env::temp_dir().join(format!("core-emu-spi-clock-{}", std::process::id()));
        let mut machine = spinning(&dir);
        // out of reset SPI4's kernel clock is APB2's, the 64 MHz HSI: Read JEDEC ID and three
        // bytes in, 32 bits, at /16 and at /2
        for (mbr, sck_hz, us) in [(3, 4_000_000, 8), (0, 32_000_000, 1)] {
            let chip = &mut machine.chip;
            chip.write_u32(GPIOE + 0x18, 1 << (11 + 16));
            chip.write_u32(GPIOE, 1 << 22);
            chip.write_u32(SPI4 + 0x08, (mbr << 28) | 7);
            chip.write_u32(SPI4 + 0x0C, 1 << 22);
            chip.write_u32(SPI4 + 0x04, 4);
            chip.write_u32(SPI4, 1);
            chip.write_u32(SPI4, 1 | (1 << 9));
            chip.write_u32(SPI4 + 0x20, 0x9F);
            let us_ps = PS_PER_MS / 1_000;
            machine.run_for(us * us_ps * 9 / 10).unwrap();
            assert_eq!(machine.chip.read_u32(SPI4 + 0x14).unwrap() & EOT, 0, "/{}: still going", 2 << mbr);
            machine.run_for(us * us_ps * 2 / 10).unwrap();
            assert_eq!(machine.chip.read_u32(SPI4 + 0x14).unwrap() & EOT, EOT, "/{}: done", 2 << mbr);
            assert_eq!(machine.chip.read_u32(SPI4 + 0x30), Some(0x1740_EFFF));
            assert_eq!(machine.board().flash.fastest_hz, sck_hz);
            let chip = &mut machine.chip;
            chip.write_u32(GPIOE + 0x18, 1 << 11);
            chip.write_u32(SPI4 + 0x18, EOT | (1 << 4));
            chip.write_u32(SPI4, 0);
        }
        assert_eq!(machine.board().flash.too_fast, 0);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_user_pubkey_is_a_point_of_secp256k1() {
        let dir = std::env::temp_dir().join(format!("core-emu-pubkey-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let pub_bin = |name: &str, key: &[u8]| {
            let path = dir.join(name);
            std::fs::write(&path, [&[0; 24][..], key].concat()).unwrap();
            path
        };
        let generator = k256::AffinePoint::GENERATOR.to_encoded_point(false);
        let point = &generator.as_bytes()[1..];
        assert_eq!(user_pubkey(&pub_bin("g-pub.bin", point)).unwrap(), point);
        assert!(user_pubkey(&pub_bin("zero-pub.bin", &[0; 64])).is_err(), "the empty slot of a provisioned Passport");
        let mut off_curve = point.to_vec();
        off_curve[63] ^= 1;
        assert!(user_pubkey(&pub_bin("off-pub.bin", &off_curve)).is_err());
        let _ = std::fs::remove_dir_all(dir);
    }
}
