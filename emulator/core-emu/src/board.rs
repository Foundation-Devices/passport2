// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The board of the Passport Core around its STM32H753 (schematic of the main
//! PCBA, FD-KL-ASM-SUB-PCBA-MAIN): which device each pin and bus of the chip
//! reaches. The chip calls the board from inside its bus accesses (the
//! outputs, the SPI words, the UART characters, the I2C transfers); the board
//! answers at once (the secure element's answer with its delay), and an input
//! that changes by itself waits in [`Board::service`] for the machine to give
//! it to the chip between two runs.
//!
//! | Chip | Board |
//! |---|---|
//! | SPI1, PA15 CS, PE15 D/C, PA8 RST | ST7789 LCD (color) / Sharp LS018B7DH02, the SPI's NSS on PA15 (mono) |
//! | SPI4, PE11 CS | serial flash: W25Q64JV, 8 MB (color) / MX25V1635F, 2 MB (mono) |
//! | I2C2 | ADP5587 keypad (0x34), CAT24C04 EEPROM (0x50), BQ27520 fuel gauge (0x55) |
//! | UART4 TX (PA0), half duplex | ATECC608A secure element |
//! | USART2 | the console |
//! | PE2 | keypad reset |
//! | PE7 | camera power down (PWDN): high puts the sensor to sleep |
//! | PD14 (color) / PB2 (mono) | power latch: high turns the Passport off |
//! | PB0 | power button, low when pressed |
//! | PE3 | microSD detect, low when a card is in |
//! | PE10 | SOC_INT of the fuel gauge |
//! | PA1 | keypad backlight LED |
//! | ADC2 INP10, INP11 (PC0, PC1) | the two avalanche noise sources |
//! | ADC2 INP4, INP8 (PC4, PC5) | power monitor, voltage and current (mono) |

use std::collections::VecDeque;
use std::path::{Path, PathBuf};

use crate::devices::adp5587::{self, Adp5587};
use crate::devices::atecc608::Atecc608;
use crate::devices::bq27520::{self, Bq27520};
use crate::devices::cat24c04::{self, Cat24c04};
use crate::devices::i2c::{I2cBus, Shared, shared};
use crate::devices::ls018b7dh02::{self, Ls018b7dh02};
use crate::devices::ovm7690::{self, Ovm7690};
use crate::devices::rng::Rng;
use crate::devices::sdcard::SdCard;
use crate::devices::st7789::{self, St7789};
use crate::devices::w25q64::{self, W25q64};
use crate::image::Screen;

/// GPIO ports.
pub const PORT_A: u8 = 0;
pub const PORT_B: u8 = 1;
pub const PORT_D: u8 = 3;
pub const PORT_E: u8 = 4;

/// The time the secure element takes to turn the wire around before its
/// answer (tTURNAROUND, 64 to 131 us), picoseconds. Shorter here: se.c reads
/// with a receiver timeout of 24 bit times (104 us at 230400 baud) from the
/// echo of its last frame, which the first frame of the answer must beat.
const SE_TURNAROUND: u64 = 50_000_000;
pub const UART_CONSOLE: u8 = 2;
pub const UART_SE: u8 = 4;
pub const SPI_LCD: u8 = 1;
pub const SPI_FLASH: u8 = 4;
pub const I2C_CAMERA: u8 = 1;
pub const I2C_BOARD: u8 = 2;
pub const SDMMC_CARD: u8 = 1;
pub const ADC_BOARD: u8 = 2;

/// The keys, by their name in scripts, and their line on the ADP5587 for the
/// color and the mono keypads (event code 97 + line), from the keycode maps
/// of `modpassport_lv-keypad.h` (the `#else` map for the current PCB).
const KEYS: [(&str, u8, u8); 18] = [
    ("up", 0, 7),
    ("9", 1, 9),
    ("0", 2, 0),
    ("#", 3, 8),
    ("6", 4, 13),
    ("3", 5, 14),
    ("ok", 6, 2),
    ("right", 7, 3),
    ("down", 8, 4),
    ("2", 9, 6),
    ("*", 10, 1),
    ("8", 11, 11),
    ("5", 12, 12),
    ("4", 13, 17),
    ("7", 14, 10),
    ("back", 15, 16),
    ("1", 16, 15),
    ("left", 17, 5),
];

/// Other names of the keys.
const ALIASES: [(&str, &str); 6] =
    [("enter", "ok"), ("y", "ok"), ("esc", "back"), ("x", "back"), ("backspace", "*"), ("star", "*")];

/// The names of the keys, for the help of the commands.
pub fn key_names() -> Vec<&'static str> {
    KEYS.iter().map(|k| k.0).collect()
}

/// A change for the chip, which the machine gives it between two runs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ToChip {
    /// A pin the board drives.
    Input { port: u8, pin: u8, level: bool },
    /// Characters for a UART receiver, back to back (the console's input).
    Receive { uart: u8, bytes: Vec<u8> },
}

/// The serial flash of each board.
pub fn serial_flash(screen: Screen) -> w25q64::Part {
    match screen {
        Screen::Color => w25q64::W25Q64JV,
        Screen::Mono => w25q64::MX25V1635F,
    }
}

pub struct BoardConfig {
    pub screen: Screen,
    pub seed: u64,
    /// The serial number of the secure element: bytes 2-3 and 4-7.
    pub se_serial: [u8; 6],
    pub se_state: Option<PathBuf>,
    pub spi_flash: Vec<u8>,
    pub spi_flash_id: [u8; 8],
    pub eeprom: Vec<u8>,
    /// State of charge, %.
    pub battery: u8,
    /// The image of a microSD card in the slot.
    pub sd: Option<PathBuf>,
    /// The picture the camera sees (PNG).
    pub camera: Option<PathBuf>,
}

pub struct Board {
    pub screen: Screen,
    pub lcd: St7789,
    pub sharp: Ls018b7dh02,
    pub flash: W25q64,
    pub se: Atecc608,
    se_rng: Rng,
    /// The avalanche noise.
    noise: Rng,
    pub keypad: Shared<Adp5587>,
    pub eeprom: Shared<Cat24c04>,
    pub gauge: Shared<Bq27520>,
    pub i2c2: I2cBus,
    pub camera: Shared<Ovm7690>,
    pub i2c1: I2cBus,
    pub sd: Option<SdCard>,
    /// What the console printed and nobody read yet.
    pub console: VecDeque<u8>,
    /// The power latch turned the Passport off.
    pub powered_off: bool,
    /// The enables of the noise source: PD8 (amplifier 2), PD9 (amplifier 1), PD10 (bias).
    noise_enables: [bool; 3],
    pub power_button: bool,
    pub sd_present: bool,
    /// The inputs given to the chip, to give only the changes.
    driven: Vec<((u8, u8), bool)>,
    /// Time of the board, picoseconds: the last time the chip called it.
    now: u64,
}

impl Board {
    pub fn new(config: BoardConfig) -> Result<Self, String> {
        let keypad = shared(Adp5587::new());
        let eeprom = shared(Cat24c04::new(config.eeprom));
        let gauge = shared(Bq27520::new(config.battery));
        let mut i2c2 = I2cBus::default();
        i2c2.attach(adp5587::ADDRESS_REV_A, keypad.clone());
        i2c2.attach(cat24c04::ADDRESS, eeprom.clone());
        i2c2.attach(cat24c04::ADDRESS + 1, eeprom.clone());
        if config.screen == Screen::Color {
            i2c2.attach(bq27520::ADDRESS, gauge.clone());
        }
        let camera = shared(Ovm7690::new());
        lock(&camera).set_picture(config.camera.as_deref())?;
        let mut i2c1 = I2cBus::default();
        i2c1.attach(ovm7690::ADDRESS, camera.clone());
        let sd = config.sd.as_deref().map(SdCard::open).transpose()?;
        Ok(Self {
            screen: config.screen,
            lcd: St7789::new(),
            sharp: Ls018b7dh02::new(),
            flash: W25q64::new(serial_flash(config.screen), config.spi_flash, config.spi_flash_id),
            se: Atecc608::new(config.se_serial, config.se_state)?,
            se_rng: Rng::new(config.seed ^ 0x5345),
            noise: Rng::new(config.seed ^ 0x4E4F),
            keypad,
            eeprom,
            gauge,
            i2c2,
            camera,
            i2c1,
            sd_present: sd.is_some(),
            sd,
            console: VecDeque::new(),
            powered_off: false,
            noise_enables: [false; 3],
            power_button: false,
            driven: Vec::new(),
            now: 0,
        })
    }

    fn power_latch(&self) -> (u8, u8) {
        match self.screen {
            Screen::Color => (PORT_D, 14),
            Screen::Mono => (PORT_B, 2),
        }
    }

    /// A GPIO output of the chip changes.
    pub fn gpio_output(&mut self, port: u8, pin: u8, level: bool, now: u64) {
        self.now = now;
        match (port, pin) {
            (PORT_A, 15) => self.lcd.select(level),
            (PORT_E, 15) => self.lcd.set_data(level),
            (PORT_A, 8) if self.screen == Screen::Color => self.lcd.set_reset(level),
            (PORT_E, 11) => {
                self.flash.set_now(now);
                self.flash.select(level);
            }
            (PORT_E, 2) => lock(&self.keypad).set_reset(level),
            (PORT_E, 7) => lock(&self.camera).set_power_down(level),
            // PA1, the keypad backlight, has no picture
            (PORT_D, pin @ 8..=10) => self.noise_enables[usize::from(pin - 8)] = level,
            p if p == self.power_latch() && level => {
                self.powered_off = true;
                self.sharp.power_off();
            }
            _ => {}
        }
    }

    /// A word on SPI bus `bus`, starting at `now` at `sck_hz` (0: unknown): the word the
    /// device drives back.
    pub fn spi_transfer(&mut self, bus: u8, word: u32, bits: u8, now: u64, sck_hz: u64) -> u32 {
        self.now = now;
        let _ = bits;
        match bus {
            SPI_LCD => {
                match self.screen {
                    Screen::Color => self.lcd.write(word as u8),
                    Screen::Mono => self.sharp.write(word as u8),
                }
                0xFF
            }
            SPI_FLASH => {
                self.flash.set_now(now);
                self.flash.set_clock(sck_hz);
                u32::from(self.flash.transfer(word as u8))
            }
            _ => 0xFF,
        }
    }

    /// The time of the board: the last time the chip called it.
    pub fn now(&self) -> u64 {
        self.now
    }

    /// A character from UART `uart` at `baud`, its stop bit ending at
    /// `now`: the characters of the answer, if any, and the time between the
    /// end of that stop bit and the start of the answer.
    pub fn uart_transmit(&mut self, uart: u8, byte: u16, baud: u32, now: u64) -> Option<(u64, Vec<u8>)> {
        self.now = now;
        match uart {
            UART_CONSOLE => self.console.push_back(byte as u8),
            UART_SE => {
                let mut answer = Vec::new();
                self.se.write(byte as u8, baud, &mut self.se_rng, &mut answer);
                if !answer.is_empty() {
                    return Some((SE_TURNAROUND, answer));
                }
            }
            _ => {}
        }
        None
    }

    /// A conversion of the ADC `adc`: the raw value at `bits` bits.
    pub fn adc_sample(&mut self, adc: u8, channel: u8, bits: u8) -> u32 {
        let full = (1u64 << bits) - 1;
        // millivolts on the pin, of the 3 V reference
        let millivolts = |mv: u64| (mv * full / 3000) as u32;
        match (adc, channel) {
            // avalanche noise, from its amplifier (channel 10: PD8, 11: PD9) and its bias (PD10);
            // the firmware only tests that it isn't stuck. Off, the output stays low.
            (ADC_BOARD, 10 | 11) => {
                let [amplifier_2, amplifier_1, bias] = self.noise_enables;
                let amplifier = if channel == 10 { amplifier_2 } else { amplifier_1 };
                if amplifier && bias { (self.noise.next_u64() & full) as u32 } else { 0 }
            }
            // the battery through the divider of battery_adc_task.py: (44.7 + 22.1) / 44.7
            (ADC_BOARD, 4) => millivolts(u64::from(self.battery_millivolts()) * 447 / 668),
            // the current: 5 mV per mA, 50 mA
            (ADC_BOARD, 8) => millivolts(250),
            _ => 0,
        }
    }

    /// The voltage of the battery. The mono Passport runs on two AAA cells: the curve of
    /// battery_adc_task.py, from 2.4 V (0 %) to 3.1 V (100 %). The color one has a Li-ion cell
    /// and its fuel gauge.
    fn battery_millivolts(&self) -> u16 {
        let gauge = lock(&self.gauge);
        if self.screen == Screen::Color {
            return gauge.millivolts;
        }
        const CURVE: [(u8, u16); 5] = [(0, 2400), (25, 2800), (50, 2975), (75, 3025), (100, 3100)];
        let soc = gauge.soc;
        let i = CURVE.iter().rposition(|&(at, _)| at <= soc).unwrap_or(0).min(CURVE.len() - 2);
        let ((p0, v0), (p1, v1)) = (CURVE[i], CURVE[i + 1]);
        v0 + ((u32::from(v1 - v0) * u32::from(soc - p0)).div_ceil(u32::from(p1 - p0))) as u16
    }

    /// The SPI of `bus` drives its own NSS (the mono Passport's LCD).
    pub fn spi_nss(&mut self, bus: u8, active: bool) {
        if bus == SPI_LCD && self.screen == Screen::Mono {
            self.sharp.select(active);
        }
    }

    /// Presses or releases the key `name`; `false` for a name that is not a key.
    pub fn key(&mut self, name: &str, down: bool) -> bool {
        let name = ALIASES.iter().find(|a| a.0 == name).map_or(name, |a| a.1);
        let Some(&(_, color, mono)) = KEYS.iter().find(|k| k.0 == name) else {
            return false;
        };
        let line = if self.screen == Screen::Color { color } else { mono };
        lock(&self.keypad).key(line, down);
        true
    }

    /// A microSD card in the slot (its image), or none.
    pub fn insert_sd(&mut self, image: Option<&Path>) -> Result<(), String> {
        self.sd = image.map(SdCard::open).transpose()?;
        self.sd_present = self.sd.is_some();
        Ok(())
    }

    /// The I2C bus `bus`.
    pub fn i2c(&mut self, bus: u8) -> &mut I2cBus {
        if bus == I2C_CAMERA { &mut self.i2c1 } else { &mut self.i2c2 }
    }

    /// A frame of the camera.
    pub fn camera_frame(&self) -> Vec<u8> {
        lock(&self.camera).frame()
    }

    pub fn set_battery(&mut self, soc: u8) {
        lock(&self.gauge).set_soc(soc);
    }

    /// The levels of the pins the board drives.
    fn inputs(&mut self, now: u64) -> Vec<((u8, u8), bool)> {
        let soc_int = lock(&self.gauge).soc_int(now);
        vec![
            ((PORT_B, 0), !self.power_button),
            ((PORT_E, 3), !self.sd_present),
            ((PORT_E, 8), true),
            ((PORT_E, 9), true),
            ((PORT_E, 10), soc_int),
            ((PORT_B, 12), lock(&self.keypad).int_level()),
        ]
    }

    /// What the chip gets from the board at `now`: the inputs that changed,
    /// an answer of the secure element that is due.
    pub fn service(&mut self, now: u64) -> Vec<ToChip> {
        self.now = now;
        let mut out = Vec::new();
        for (pin, level) in self.inputs(now) {
            match self.driven.iter_mut().find(|(p, _)| *p == pin) {
                Some((_, old)) if *old == level => {}
                Some((_, old)) => {
                    *old = level;
                    out.push(ToChip::Input { port: pin.0, pin: pin.1, level });
                }
                None => {
                    self.driven.push((pin, level));
                    out.push(ToChip::Input { port: pin.0, pin: pin.1, level });
                }
            }
        }
        out
    }

    /// When the board next has something for the chip, picoseconds.
    pub fn next_event(&self, now: u64) -> Option<u64> {
        [lock(&self.gauge).next_event(now), self.flash.next_event(now)].into_iter().flatten().min()
    }

    /// The screen: its size and 0x00RRGGBB pixels, and whether it is on.
    pub fn picture(&self) -> (usize, usize, Vec<u32>, bool) {
        match self.screen {
            Screen::Color => (st7789::WIDTH, st7789::HEIGHT, self.lcd.picture(), self.lcd.display_on()),
            Screen::Mono => (ls018b7dh02::WIDTH, ls018b7dh02::HEIGHT, self.sharp.picture(), self.sharp.display_on()),
        }
    }

    /// Takes what the console printed.
    pub fn take_console(&mut self) -> Vec<u8> {
        self.console.drain(..).collect()
    }
}

pub fn lock<T: ?Sized>(shared: &Shared<T>) -> std::sync::MutexGuard<'_, T> {
    shared.lock().unwrap_or_else(|e| e.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn board(screen: Screen) -> Board {
        Board::new(BoardConfig {
            screen,
            seed: 1,
            se_serial: [1, 2, 3, 4, 5, 6],
            se_state: None,
            spi_flash: Vec::new(),
            spi_flash_id: [0; 8],
            eeprom: Vec::new(),
            battery: 80,
            sd: None,
            camera: None,
        })
        .unwrap()
    }

    #[test]
    fn the_first_service_drives_every_input_then_only_changes() {
        let mut b = board(Screen::Color);
        let first = b.service(0);
        assert!(first.contains(&ToChip::Input { port: PORT_B, pin: 0, level: true }), "button released");
        assert!(first.contains(&ToChip::Input { port: PORT_E, pin: 3, level: true }), "no card");
        assert!(b.service(1).is_empty());
        b.power_button = true;
        assert_eq!(b.service(2), [ToChip::Input { port: PORT_B, pin: 0, level: false }]);
    }

    #[test]
    fn the_secure_element_answers_after_its_turnaround() {
        let mut b = board(Screen::Color);
        assert_eq!(b.uart_transmit(UART_SE, 0x00, 115_200, 1000), None, "a wake has no answer until the transmit flag");
        // the transmit flag 0x88, LSB first
        let mut answer = None;
        for bit in 0..8 {
            let c = if 0x88 >> bit & 1 != 0 { 0x7F } else { 0x7D };
            answer = b.uart_transmit(UART_SE, c, 230_400, 2000);
        }
        let (delay, frames) = answer.unwrap();
        assert_eq!(delay, SE_TURNAROUND);
        assert_eq!(frames.len(), 32, "04 11 33 43 as 32 bits");
    }

    /// The percentage of battery_adc_task.py for a sample of ADC2 channel 4 (adc.c: 16 bits of 3 V).
    fn mono_percent(raw: u32) -> i32 {
        let pin = f64::from(raw * 3000 / 0xFFFF);
        let voltage = (pin * (44.7 + 22.1) / 44.7).round().clamp(2400.0, 3100.0);
        let segments =
            [(3100.0, 100.0), (3100.0, 100.0), (3025.0, 75.0), (2975.0, 50.0), (2800.0, 25.0), (2400.0, 0.0)];
        for i in 1..segments.len() {
            let ((v, p), (prev_v, prev_p)) = (segments[i], segments[i - 1]);
            if voltage >= v {
                let run = p - prev_p;
                if run == 0.0 {
                    return p as i32;
                }
                let m = (v - prev_v) / run;
                return ((voltage - (v - m * p)) / m) as i32;
            }
        }
        0
    }

    #[test]
    fn the_mono_battery_reads_its_state_of_charge() {
        let mut b = board(Screen::Mono);
        for soc in (0..=100).step_by(5) {
            b.set_battery(soc);
            let percent = mono_percent(b.adc_sample(ADC_BOARD, 4, 16));
            assert!((percent - i32::from(soc)).abs() <= 2, "{soc} % reads {percent} %");
        }
    }

    #[test]
    fn the_noise_needs_its_amplifier_and_its_bias() {
        let mut b = board(Screen::Color);
        assert_eq!(b.adc_sample(ADC_BOARD, 11, 16), 0, "off");
        for pin in 8..=10 {
            b.gpio_output(PORT_D, pin, true, 0);
        }
        let samples: Vec<u32> = (0..4).map(|_| b.adc_sample(ADC_BOARD, 11, 16)).collect();
        assert!(samples.iter().any(|&s| s != samples[0]), "noise: {samples:?}");
        b.gpio_output(PORT_D, 10, false, 0);
        assert_eq!(b.adc_sample(ADC_BOARD, 10, 16), 0, "no bias");
    }

    #[test]
    fn keys_follow_the_keymap_of_each_screen() {
        let mut b = board(Screen::Color);
        assert!(b.key("ok", true));
        assert!(!b.key("nope", true));
        // ok is line 6 on the color keypad: code 103, as the firmware's map
        b.i2c2.start(adp5587::ADDRESS_REV_A, false);
        for reg in [0x20u8, 0xFF] {
            b.i2c2.write(reg);
        }
        b.i2c2.stop();
        assert!(b.key("ok", false));
        assert!(b.key("enter", true));
        b.i2c2.start(adp5587::ADDRESS_REV_A, false);
        b.i2c2.write(0x04);
        b.i2c2.start(adp5587::ADDRESS_REV_A, true);
        assert_eq!(b.i2c2.read(), 103, "the release of the first press");
        b.i2c2.stop();
        b.i2c2.start(adp5587::ADDRESS_REV_A, false);
        b.i2c2.write(0x04);
        b.i2c2.start(adp5587::ADDRESS_REV_A, true);
        assert_eq!(b.i2c2.read(), 103 | 0x80);
        b.i2c2.stop();
    }

    #[test]
    fn camera_init_puts_the_camera_off_until_a_scanner_wakes_it() {
        let mut b = board(Screen::Color);
        let wake = |b: &mut Board| {
            b.i2c1.start(ovm7690::ADDRESS, false);
            for byte in [0x0E, 0x00] {
                b.i2c1.write(byte);
            }
            b.i2c1.stop();
        };
        let camera = |b: &Board| {
            let camera = lock(&b.camera);
            (camera.on, camera.frames)
        };
        wake(&mut b);
        b.camera_frame();
        assert_eq!(camera(&b), (true, 1));
        // the pulse of camera_init() after a reset of the chip, which keeps the board
        b.gpio_output(PORT_E, 7, true, 0);
        b.gpio_output(PORT_E, 7, false, 1);
        assert_eq!(camera(&b), (false, 1));
        wake(&mut b);
        assert_eq!(camera(&b), (true, 1));
    }

    #[test]
    fn the_power_latch_turns_off() {
        let mut b = board(Screen::Color);
        b.gpio_output(PORT_D, 14, false, 0);
        assert!(!b.powered_off);
        b.gpio_output(PORT_D, 14, true, 1);
        assert!(b.powered_off);
    }
}
