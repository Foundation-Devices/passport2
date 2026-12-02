// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The CAT24C04 EEPROM (U3, 512 bytes) on I2C2: two blocks of 256 bytes at
//! 0x50 and 0x51 (the ninth address bit), written by pages of 16 bytes.

use super::i2c::I2cTarget;

pub const ADDRESS: u8 = 0x50;
pub const SIZE: usize = 512;
const PAGE: usize = 16;

pub struct Cat24c04 {
    pub bytes: Vec<u8>,
    pub generation: u64,
    /// The address of the next byte.
    address: usize,
    /// The block (0 or 1) of the transfer.
    block: usize,
    /// The next byte written is the word address.
    expecting_address: bool,
    /// Bytes written in this transfer, for the page write at the stop.
    pending: Vec<(usize, u8)>,
}

impl Cat24c04 {
    pub fn new(mut bytes: Vec<u8>) -> Self {
        bytes.resize(SIZE, 0xFF);
        Self { bytes, generation: 0, address: 0, block: 0, expecting_address: false, pending: Vec::new() }
    }
}

impl I2cTarget for Cat24c04 {
    fn start(&mut self, address: u8, read: bool) -> bool {
        self.block = usize::from(address & 1);
        self.expecting_address = !read;
        if read {
            self.address = (self.address & 0xFF) | (self.block << 8);
        }
        true
    }

    fn write(&mut self, byte: u8) -> bool {
        if std::mem::take(&mut self.expecting_address) {
            self.address = (self.block << 8) | usize::from(byte);
            return true;
        }
        self.pending.push((self.address, byte));
        // the address rolls over within its page
        let page = self.address & !(PAGE - 1);
        self.address = page | ((self.address + 1) & (PAGE - 1));
        true
    }

    fn read(&mut self) -> u8 {
        let b = self.bytes[self.address];
        self.address = (self.address + 1) % SIZE;
        b
    }

    fn stop(&mut self) {
        if !self.pending.is_empty() {
            for (at, b) in self.pending.drain(..) {
                self.bytes[at] = b;
            }
            self.generation += 1;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn page_write_then_random_read() {
        let mut e = Cat24c04::new(Vec::new());
        e.start(0x51, false);
        e.write(0x0E);
        for b in [1, 2, 3] {
            e.write(b);
        }
        e.stop();
        assert_eq!(&e.bytes[0x10E..0x110], &[1, 2]);
        assert_eq!(e.bytes[0x100], 3, "rolled over in the page");
        e.start(0x51, false);
        e.write(0x0E);
        e.start(0x51, true);
        assert_eq!([e.read(), e.read()], [1, 2]);
        e.stop();
    }
}
