// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The ST7789 LCD controller of the color Passport (240 x 320 IPS panel, on
//! the 22-pin FFC J2), on SPI1: chip select PA15, data/command PE15, reset
//! PA8, all three GPIO outputs of the chip. 4-line serial interface, 8-bit
//! words, write only.
//!
//! The bootloader resets and sets it up (st7789.c): RGB565 (COLMOD 0x55),
//! MADCTL 0, INVON, SLPOUT, NORON, DISPON. The firmware only sends windows
//! (CASET, RASET) and pixels (RAMWR), two bytes each, high byte first. The
//! panel is IPS: its colors are right with the inversion on, so a pixel shows
//! inverted while INVON is off.

pub const WIDTH: usize = 240;
pub const HEIGHT: usize = 320;

const SWRESET: u8 = 0x01;
const SLPIN: u8 = 0x10;
const SLPOUT: u8 = 0x11;
const INVOFF: u8 = 0x20;
const INVON: u8 = 0x21;
const DISPOFF: u8 = 0x28;
const DISPON: u8 = 0x29;
const CASET: u8 = 0x2A;
const RASET: u8 = 0x2B;
const RAMWR: u8 = 0x2C;
const MADCTL: u8 = 0x36;
const COLMOD: u8 = 0x3A;
const RAMWRC: u8 = 0x3C;

const MADCTL_MY: u8 = 0x80;
const MADCTL_MX: u8 = 0x40;
const MADCTL_MV: u8 = 0x20;

pub struct St7789 {
    /// The frame memory: RGB565, 240 x 320, in the order of the panel.
    ram: Vec<u16>,
    /// Goes up at each change of what the panel shows.
    pub generation: u64,
    selected: bool,
    /// The level of the data/command line: high for data.
    data: bool,
    in_reset: bool,
    command: u8,
    params: Vec<u8>,
    /// The window of RAMWR: x start, x end, y start, y end (logical).
    window: [u16; 4],
    /// The next pixel of RAMWR.
    x: u16,
    y: u16,
    /// The high byte of a pixel, waiting for its low byte.
    high: Option<u8>,
    madctl: u8,
    sleeping: bool,
    display_on: bool,
    inverted: bool,
}

impl Default for St7789 {
    fn default() -> Self {
        Self::new()
    }
}

impl St7789 {
    pub fn new() -> Self {
        Self {
            ram: vec![0; WIDTH * HEIGHT],
            generation: 0,
            selected: false,
            data: false,
            in_reset: false,
            command: 0,
            params: Vec::new(),
            window: [0, WIDTH as u16 - 1, 0, HEIGHT as u16 - 1],
            x: 0,
            y: 0,
            high: None,
            madctl: 0,
            sleeping: true,
            display_on: false,
            inverted: false,
        }
    }

    /// The state after a hardware or software reset; the frame memory keeps
    /// its content.
    fn reset(&mut self) {
        let ram = std::mem::take(&mut self.ram);
        let generation = self.generation + 1;
        *self = Self { ram, generation, selected: self.selected, data: self.data, ..Self::new() };
    }

    /// The reset line, active low.
    pub fn set_reset(&mut self, level: bool) {
        if !level && !self.in_reset {
            self.reset();
        }
        self.in_reset = !level;
    }

    /// The chip select, active low. A command ends with it.
    pub fn select(&mut self, level: bool) {
        self.selected = !level;
        self.high = None;
    }

    /// The data/command line.
    pub fn set_data(&mut self, level: bool) {
        self.data = level;
    }

    /// Whether the panel shows the frame memory.
    pub fn display_on(&self) -> bool {
        self.display_on && !self.sleeping && !self.in_reset
    }

    /// The (x, y) of the panel for a logical (column, row) of the window.
    fn panel_xy(&self, column: u16, row: u16) -> Option<(usize, usize)> {
        let (mut x, mut y) = (usize::from(column), usize::from(row));
        if self.madctl & MADCTL_MV != 0 {
            std::mem::swap(&mut x, &mut y);
        }
        if x >= WIDTH || y >= HEIGHT {
            return None;
        }
        if self.madctl & MADCTL_MX != 0 {
            x = WIDTH - 1 - x;
        }
        if self.madctl & MADCTL_MY != 0 {
            y = HEIGHT - 1 - y;
        }
        Some((x, y))
    }

    fn pixel(&mut self, value: u16) {
        if let Some((x, y)) = self.panel_xy(self.x, self.y) {
            self.ram[y * WIDTH + x] = value;
        }
        let [xs, xe, ys, ye] = self.window;
        if self.x >= xe {
            self.x = xs;
            self.y = if self.y >= ye { ys } else { self.y + 1 };
        } else {
            self.x += 1;
        }
    }

    fn start(&mut self, command: u8) {
        self.command = command;
        self.params.clear();
        self.high = None;
        let shown = self.display_on();
        match command {
            SWRESET => self.reset(),
            SLPIN => self.sleeping = true,
            SLPOUT => self.sleeping = false,
            INVOFF => self.inverted = false,
            INVON => self.inverted = true,
            DISPOFF => self.display_on = false,
            DISPON => self.display_on = true,
            RAMWR => {
                self.x = self.window[0];
                self.y = self.window[2];
            }
            _ => {}
        }
        if shown != self.display_on() || matches!(command, INVOFF | INVON) {
            self.generation += 1;
        }
    }

    fn parameter(&mut self, byte: u8) {
        match self.command {
            RAMWR | RAMWRC => match self.high.take() {
                None => self.high = Some(byte),
                Some(high) => {
                    self.pixel(u16::from_be_bytes([high, byte]));
                    self.generation += 1;
                }
            },
            CASET | RASET => {
                self.params.push(byte);
                if self.params.len() == 4 {
                    let p = &self.params;
                    let (start, end) = (u16::from_be_bytes([p[0], p[1]]), u16::from_be_bytes([p[2], p[3]]));
                    let at = if self.command == CASET { 0 } else { 2 };
                    self.window[at] = start;
                    self.window[at + 1] = end.max(start);
                }
            }
            MADCTL => {
                self.madctl = byte;
                self.generation += 1;
            }
            COLMOD if byte & 0x07 != 0x05 => {
                eprintln!("st7789: COLMOD {byte:#04x}: only 16-bit pixels have a model");
            }
            _ => {}
        }
    }

    /// A word on SPI1.
    pub fn write(&mut self, byte: u8) {
        if !self.selected || self.in_reset {
            return;
        }
        if self.data {
            self.parameter(byte);
        } else {
            self.start(byte);
        }
    }

    /// What the panel shows: 0x00RRGGBB for each pixel; black when off.
    pub fn picture(&self) -> Vec<u32> {
        if !self.display_on() {
            return vec![0; WIDTH * HEIGHT];
        }
        // IPS: the inversion makes the colors right
        let invert = if self.inverted { 0 } else { 0xFFFF };
        self.ram
            .iter()
            .map(|&p| {
                let p = p ^ invert;
                let (r, g, b) = (u32::from(p >> 11), u32::from((p >> 5) & 0x3F), u32::from(p & 0x1F));
                ((r << 3 | r >> 2) << 16) | ((g << 2 | g >> 4) << 8) | (b << 3 | b >> 2)
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn command(lcd: &mut St7789, cmd: u8, params: &[u8]) {
        lcd.select(false);
        lcd.set_data(false);
        lcd.write(cmd);
        lcd.select(true);
        if !params.is_empty() {
            lcd.select(false);
            lcd.set_data(true);
            for &p in params {
                lcd.write(p);
            }
            lcd.select(true);
        }
    }

    fn set_up() -> St7789 {
        let mut lcd = St7789::new();
        lcd.set_reset(false);
        lcd.set_reset(true);
        command(&mut lcd, COLMOD, &[0x55]);
        command(&mut lcd, MADCTL, &[0x00]);
        command(&mut lcd, INVON, &[]);
        command(&mut lcd, SLPOUT, &[]);
        command(&mut lcd, DISPON, &[]);
        lcd
    }

    #[test]
    fn a_window_of_pixels() {
        let mut lcd = set_up();
        assert!(lcd.display_on());
        command(&mut lcd, CASET, &[0, 10, 0, 11]);
        command(&mut lcd, RASET, &[0, 20, 0, 20]);
        command(&mut lcd, RAMWR, &[0xF8, 0x00, 0x07, 0xE0]);
        let picture = lcd.picture();
        assert_eq!(picture[20 * WIDTH + 10], 0xFF0000);
        assert_eq!(picture[20 * WIDTH + 11], 0x00FF00);
        assert_eq!(picture[0], 0x000000);
    }

    #[test]
    fn the_window_wraps_to_its_next_row() {
        let mut lcd = set_up();
        command(&mut lcd, CASET, &[0, 0, 0, 1]);
        command(&mut lcd, RASET, &[0, 0, 0, 1]);
        command(&mut lcd, RAMWR, &[0, 1, 0, 2, 0, 3]);
        assert_eq!(lcd.ram[WIDTH], 3, "third pixel on the next row");
    }

    #[test]
    fn without_invon_an_ips_panel_shows_inverted_colors() {
        let mut lcd = set_up();
        command(&mut lcd, INVOFF, &[]);
        assert_eq!(lcd.picture()[0], 0xFFFFFF);
        command(&mut lcd, DISPOFF, &[]);
        assert_eq!(lcd.picture()[0], 0);
    }
}
