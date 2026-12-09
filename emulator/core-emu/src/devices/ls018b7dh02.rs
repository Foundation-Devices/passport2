// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The Sharp LS018B7DH02 memory LCD of the mono Passport (Founders Edition),
//! on SPI1 with the SPI's own NSS on PA15 (active high: SCS). 230 x 303 pixels
//! shown of lines of 240 bits, one bit a pixel, 1 for white, the most
//! significant bit the leftmost pixel (lcd-sharp-ls018b7dh02.c).
//!
//! Each line is a 2-byte header then 30 bytes of pixels: the first byte has
//! M0 (0x80, data update) and the lowest bit of the 0-based line address, the
//! second the rest of the address, bit-reversed. Lines follow each other in
//! one transfer; two zero bytes end a frame. 0x20 (M2) clears the whole
//! memory to white. 0x40 (M1) is the VCOM bit.

pub const WIDTH: usize = 230;
pub const HEIGHT: usize = 303;
const LINE_BYTES: usize = 30;
const M0_UPDATE: u8 = 0x80;
const M2_CLEAR: u8 = 0x20;

const WHITE: u32 = 0x00E8_E8E0;
const BLACK: u32 = 0x0018_1818;

enum State {
    /// The first byte of a header, a clear command or a dummy byte.
    Command,
    /// The second byte of a header: the address, with its lowest bit.
    Address(u16),
    /// The pixels of a line.
    Pixels { line: usize, at: usize },
    /// The dummy byte after a clear.
    AfterClear,
}

pub struct Ls018b7dh02 {
    /// Line after line, 240 pixels each: true for white.
    memory: Vec<bool>,
    pub generation: u64,
    selected: bool,
    state: State,
    /// The display showed something.
    on: bool,
}

impl Default for Ls018b7dh02 {
    fn default() -> Self {
        Self::new()
    }
}

impl Ls018b7dh02 {
    pub fn new() -> Self {
        Self { memory: vec![true; 240 * HEIGHT], generation: 0, selected: false, state: State::Command, on: false }
    }

    /// SCS, the chip select, active high: a transfer starts with it.
    pub fn select(&mut self, active: bool) {
        if active && !self.selected {
            self.state = State::Command;
        }
        self.selected = active;
    }

    pub fn display_on(&self) -> bool {
        self.on
    }

    /// The Passport turns off: a memory LCD keeps no picture without power.
    pub fn power_off(&mut self) {
        self.memory.fill(true);
        self.generation += 1;
        self.on = false;
    }

    /// A byte on SPI1.
    pub fn write(&mut self, byte: u8) {
        if !self.selected {
            return;
        }
        self.state = match std::mem::replace(&mut self.state, State::Command) {
            State::Command if byte & M2_CLEAR != 0 => {
                self.memory.fill(true);
                self.generation += 1;
                self.on = true;
                State::AfterClear
            }
            State::Command if byte & M0_UPDATE != 0 => State::Address(u16::from(byte & 1)),
            State::Command | State::AfterClear => State::Command,
            State::Address(low) => {
                let line = usize::from(low | u16::from(byte.reverse_bits()) << 1);
                State::Pixels { line, at: 0 }
            }
            State::Pixels { line, at } => {
                if line < HEIGHT {
                    for bit in 0..8 {
                        self.memory[line * 240 + at * 8 + bit] = byte & (0x80 >> bit) != 0;
                    }
                    self.generation += 1;
                    self.on = true;
                }
                if at + 1 == LINE_BYTES { State::Command } else { State::Pixels { line, at: at + 1 } }
            }
        };
    }

    /// What the panel shows: 0x00RRGGBB for each pixel.
    pub fn picture(&self) -> Vec<u32> {
        let mut pixels = Vec::with_capacity(WIDTH * HEIGHT);
        for line in 0..HEIGHT {
            for x in 0..WIDTH {
                pixels.push(if self.memory[line * 240 + x] { WHITE } else { BLACK });
            }
        }
        pixels
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The header of line `y`, as lcd-sharp-ls018b7dh02.c makes it.
    fn header(y: u16) -> [u8; 2] {
        [0x80 | (y & 1) as u8, ((y >> 1) as u8).reverse_bits()]
    }

    #[test]
    fn lines_of_a_frame() {
        let mut lcd = Ls018b7dh02::new();
        lcd.select(true);
        for y in [0u16, 301] {
            for b in header(y) {
                lcd.write(b);
            }
            let mut line = [0xFFu8; LINE_BYTES];
            line[0] = 0x7F; // the first pixel black
            for b in line {
                lcd.write(b);
            }
        }
        lcd.write(0);
        lcd.write(0);
        lcd.select(false);
        let picture = lcd.picture();
        assert_eq!(picture[0], BLACK);
        assert_eq!(picture[1], WHITE);
        assert_eq!(picture[301 * WIDTH], BLACK);
        assert_eq!(picture[300 * WIDTH], WHITE);
        assert!(lcd.display_on());
    }

    #[test]
    fn clear_makes_it_white() {
        let mut lcd = Ls018b7dh02::new();
        lcd.select(true);
        for b in header(5).into_iter().chain([0u8; LINE_BYTES]) {
            lcd.write(b);
        }
        lcd.select(false);
        assert_eq!(lcd.picture()[5 * WIDTH], BLACK);
        lcd.select(true);
        lcd.write(M2_CLEAR | 0x40);
        lcd.write(0);
        lcd.select(false);
        assert_eq!(lcd.picture()[5 * WIDTH], WHITE);
    }

    #[test]
    fn power_off_blanks_it() {
        let mut lcd = Ls018b7dh02::new();
        lcd.select(true);
        for b in header(5).into_iter().chain([0u8; LINE_BYTES]) {
            lcd.write(b);
        }
        lcd.select(false);
        lcd.power_off();
        assert!(lcd.picture().iter().all(|&p| p == WHITE));
        assert!(!lcd.display_on());
    }
}
