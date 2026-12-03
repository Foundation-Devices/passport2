// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The W25Q64JV serial NOR flash (U9, 8 MB) on SPI4, its chip select on PE11:
//! the settings of the firmware. Single-wire commands only; a program or an
//! erase keeps BUSY set for a typical time of the data sheet.

/// Picoseconds.
const PAGE_PROGRAM: u64 = 400_000_000; // 0.4 ms
const SECTOR_ERASE: u64 = 45_000_000_000; // 45 ms
const BLOCK_ERASE: u64 = 150_000_000_000; // 150 ms
const CHIP_ERASE: u64 = 2_000_000_000_000; // 2 s (20 s typical: shortened)

pub const SIZE: usize = 8 << 20;
const JEDEC_ID: [u8; 3] = [0xEF, 0x40, 0x17];
const STATUS_BUSY: u8 = 0x01;
const STATUS_WEL: u8 = 0x02;

pub struct W25q64 {
    pub bytes: Vec<u8>,
    /// Goes up at each change of `bytes`, for the board to save them.
    pub generation: u64,
    selected: bool,
    /// The bytes of the command so far, its opcode first.
    command: Vec<u8>,
    /// The bytes of the answer of a read command, from its address on.
    address: u32,
    status: [u8; 3],
    busy_until: u64,
    now: u64,
    powered_down: bool,
    unique_id: [u8; 8],
}

impl W25q64 {
    /// `bytes`: the content, 0xFF for an erased chip.
    pub fn new(mut bytes: Vec<u8>, unique_id: [u8; 8]) -> Self {
        bytes.resize(SIZE, 0xFF);
        Self {
            bytes,
            generation: 0,
            selected: false,
            command: Vec::new(),
            address: 0,
            status: [0, 0x02, 0x60],
            busy_until: 0,
            now: 0,
            powered_down: false,
            unique_id,
        }
    }

    pub fn set_now(&mut self, now: u64) {
        self.now = now;
    }

    fn busy(&self) -> bool {
        self.now < self.busy_until
    }

    /// The chip select, active low.
    pub fn select(&mut self, level: bool) {
        let selected = !level;
        if selected == self.selected {
            return;
        }
        self.selected = selected;
        if selected {
            self.command.clear();
        } else {
            self.end_of_command();
        }
    }

    fn address_of(&self) -> u32 {
        u32::from_be_bytes([0, self.command[1], self.command[2], self.command[3]]) & (SIZE as u32 - 1)
    }

    fn write_enabled(&self) -> bool {
        self.status[0] & STATUS_WEL != 0
    }

    fn end_of_command(&mut self) {
        let Some(&opcode) = self.command.first() else { return };
        if self.busy() && opcode != 0x05 {
            return;
        }
        match opcode {
            0x06 => self.status[0] |= STATUS_WEL,
            0x04 => self.status[0] &= !STATUS_WEL,
            0xB9 => self.powered_down = true,
            0xAB => self.powered_down = false,
            0x02 if self.command.len() > 4 && self.write_enabled() => {
                let start = self.address_of();
                let page = start & !0xFF;
                for (i, &b) in self.command[4..].iter().take(256).enumerate() {
                    let at = (page | ((start + i as u32) & 0xFF)) as usize;
                    self.bytes[at] &= b;
                }
                self.done(PAGE_PROGRAM);
            }
            0x20 | 0x52 | 0xD8 if self.command.len() >= 4 && self.write_enabled() => {
                let (size, time) = match opcode {
                    0x20 => (4 << 10, SECTOR_ERASE),
                    0x52 => (32 << 10, BLOCK_ERASE),
                    _ => (64 << 10, BLOCK_ERASE),
                };
                let start = self.address_of() as usize & !(size - 1);
                self.bytes[start..start + size].fill(0xFF);
                self.done(time);
            }
            0xC7 | 0x60 if self.write_enabled() => {
                self.bytes.fill(0xFF);
                self.done(CHIP_ERASE);
            }
            0x01 if self.command.len() >= 2 && self.write_enabled() => {
                self.status[0] = (self.status[0] & 0x03) | (self.command[1] & 0xFC);
                if let Some(&s2) = self.command.get(2) {
                    self.status[1] = s2;
                }
                self.status[0] &= !STATUS_WEL;
            }
            _ => {}
        }
    }

    fn done(&mut self, time: u64) {
        self.status[0] &= !STATUS_WEL;
        self.busy_until = self.now + time;
        self.generation += 1;
    }

    /// A byte on the bus: the byte the device drives back.
    pub fn transfer(&mut self, byte: u8) -> u8 {
        if !self.selected {
            return 0xFF;
        }
        self.command.push(byte);
        let n = self.command.len();
        let opcode = self.command[0];
        if self.powered_down && opcode != 0xAB {
            return 0xFF;
        }
        match opcode {
            0x05 => self.status[0] | (u8::from(self.busy()) * STATUS_BUSY),
            0x35 => self.status[1],
            0x15 => self.status[2],
            0x9F if n >= 2 => JEDEC_ID.get(n - 2).copied().unwrap_or(0xFF),
            // manufacturer and device ID, after 3 address bytes
            0x90 if n >= 5 => [0xEF, 0x16][(n - 5) % 2],
            // the old device ID, after 3 dummy bytes
            0xAB if n >= 5 => 0x16,
            // unique ID, after 4 dummy bytes
            0x4B if n >= 6 => self.unique_id.get(n - 6).copied().unwrap_or(0xFF),
            0x03 if n == 4 => {
                self.address = self.address_of();
                0xFF
            }
            0x0B if n == 5 => {
                self.address = self.address_of();
                0xFF
            }
            0x03 | 0x0B if n > 4 && !self.busy() => {
                let skip = if opcode == 0x0B { 5 } else { 4 };
                if n <= skip {
                    return 0xFF;
                }
                let b = self.bytes[self.address as usize];
                self.address = (self.address + 1) & (SIZE as u32 - 1);
                b
            }
            _ => 0xFF,
        }
    }

    /// When BUSY falls after `now`, picoseconds: nothing for the chip to
    /// wait for (the board reports it, the firmware polls the status).
    pub fn next_event(&self, now: u64) -> Option<u64> {
        (now < self.busy_until).then_some(self.busy_until)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn command(f: &mut W25q64, bytes: &[u8]) -> Vec<u8> {
        f.select(false);
        let out = bytes.iter().map(|&b| f.transfer(b)).collect();
        f.select(true);
        out
    }

    #[test]
    fn id_program_read_erase() {
        let mut f = W25q64::new(Vec::new(), [1; 8]);
        assert_eq!(command(&mut f, &[0x9F, 0, 0, 0]), [0xFF, 0xEF, 0x40, 0x17]);
        command(&mut f, &[0x02, 0, 0x10, 0x00, 0x12, 0x34]);
        assert_eq!(f.bytes[0x1000], 0xFF, "no write enable: no program");
        command(&mut f, &[0x06]);
        command(&mut f, &[0x02, 0, 0x10, 0x00, 0x12, 0x34]);
        assert_eq!(command(&mut f, &[0x05, 0])[1] & STATUS_BUSY, STATUS_BUSY);
        f.set_now(PAGE_PROGRAM);
        assert_eq!(command(&mut f, &[0x05, 0])[1], 0);
        assert_eq!(command(&mut f, &[0x03, 0, 0x10, 0x00, 0, 0])[4..], [0x12, 0x34]);
        assert_eq!(command(&mut f, &[0x0B, 0, 0x10, 0x01, 0, 0])[5..], [0x34]);
        command(&mut f, &[0x06]);
        command(&mut f, &[0x20, 0, 0x10, 0x80]);
        assert_eq!(f.bytes[0x1000], 0xFF);
        assert_eq!(f.generation, 2);
    }
}
