// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The ADP5587 keypad controller (U4), on I2C2. Each key of the Passport is
//! on one of its 18 lines (R0-R7, C0-C9), which the firmware sets as general
//! purpose inputs in event mode (GPI_EM_REG1-3): a press or a release of a
//! key is an event in its FIFO, code 97 + line, bit 7 set for a press. The
//! INT line (KBD_INT#, low when active) tells the chip that events wait; the
//! firmware enables no interrupt of the device (CFG) and polls the FIFO.

use super::i2c::{I2cTarget, RegisterPointer};

pub const ADDRESS_REV_A: u8 = 0x34;
pub const ADDRESS_REV_B: u8 = 0x30;

const DEV_ID: u8 = 0x00;
const CFG: u8 = 0x01;
const INT_STAT: u8 = 0x02;
const KEY_LCK_EC_STAT: u8 = 0x03;
const KEY_EVENTA: u8 = 0x04;
const KEY_EVENTJ: u8 = 0x0D;
const GPI_EM_REG1: usize = 0x20;
const REGISTERS: usize = 0x2F;

const CFG_AUTO_INC: u8 = 0x80;
const CFG_OVR_FLOW_IEN: u8 = 0x08;
const CFG_GPI_IEN: u8 = 0x02;
const CFG_KE_IEN: u8 = 0x01;
const K_INT: u8 = 0x01;
const GPI_INT: u8 = 0x02;
const OVR_FLOW_INT: u8 = 0x08;

const FIFO: usize = 10;
/// The first event code of the general purpose inputs (R0).
pub const GPI_BASE: u8 = 97;
pub const LINES: u8 = 18;
const PRESS: u8 = 0x80;
/// The value of DEV_ID: manufacturer 0b0000, revision 8.
const DEVICE_ID: u8 = 0x08;

pub struct Adp5587 {
    registers: [u8; REGISTERS],
    fifo: Vec<u8>,
    pointer: RegisterPointer,
    /// The lines held low by a key.
    held: u32,
    /// The reset line is low: the device does not answer.
    in_reset: bool,
}

impl Default for Adp5587 {
    fn default() -> Self {
        Self::new()
    }
}

impl Adp5587 {
    pub fn new() -> Self {
        let mut registers = [0; REGISTERS];
        registers[usize::from(DEV_ID)] = DEVICE_ID;
        Self { registers, fifo: Vec::new(), pointer: RegisterPointer::default(), held: 0, in_reset: false }
    }

    /// The level of KBD_RST#: low resets the device and keeps it reset.
    pub fn set_reset(&mut self, level: bool) {
        if !level {
            *self = Self { in_reset: true, held: self.held, ..Self::new() };
        } else {
            self.in_reset = false;
        }
    }

    fn reg(&self, address: u8) -> u8 {
        self.registers.get(usize::from(address)).copied().unwrap_or(0)
    }

    /// Whether `line` is a general purpose input that makes events.
    fn in_event_mode(&self, line: u8) -> bool {
        let reg = self.registers[GPI_EM_REG1 + usize::from(line / 8)];
        reg & (1 << (line % 8)) != 0
    }

    /// A key on `line` (0 = R0 .. 17 = C9) goes down or up.
    pub fn key(&mut self, line: u8, down: bool) {
        if line >= LINES {
            return;
        }
        let was = self.held & (1 << line) != 0;
        if was == down {
            return;
        }
        self.held ^= 1 << line;
        if self.in_reset || !self.in_event_mode(line) {
            return;
        }
        self.push((GPI_BASE + line) | if down { PRESS } else { 0 });
    }

    fn push(&mut self, event: u8) {
        if self.fifo.len() == FIFO {
            self.registers[usize::from(INT_STAT)] |= OVR_FLOW_INT;
            return;
        }
        self.fifo.push(event);
        self.registers[usize::from(INT_STAT)] |= K_INT;
    }

    fn enabled_status(&self) -> u8 {
        let cfg = self.reg(CFG);
        let mut mask = 0;
        if cfg & CFG_KE_IEN != 0 {
            mask |= K_INT;
        }
        if cfg & CFG_GPI_IEN != 0 {
            mask |= GPI_INT;
        }
        if cfg & CFG_OVR_FLOW_IEN != 0 {
            mask |= OVR_FLOW_INT;
        }
        self.reg(INT_STAT) & mask
    }

    /// The level of KBD_INT#: low while an enabled interrupt is set.
    pub fn int_level(&self) -> bool {
        self.in_reset || self.enabled_status() == 0
    }

    fn event_count(&self) -> u8 {
        self.fifo.len() as u8
    }

    fn read_register(&mut self, address: u8) -> u8 {
        match address {
            KEY_LCK_EC_STAT => (self.reg(KEY_LCK_EC_STAT) & 0xF0) | self.event_count(),
            KEY_EVENTA => {
                if self.fifo.is_empty() {
                    0
                } else {
                    self.fifo.remove(0)
                }
            }
            a @ KEY_EVENTA..=KEY_EVENTJ => self.fifo.get(usize::from(a - KEY_EVENTA)).copied().unwrap_or(0),
            0x14..=0x16 => {
                // GPIO_DAT_STAT: the levels of the lines, low when held
                let shift = 8 * u32::from(address - 0x14);
                !((self.held >> shift) as u8)
            }
            a => self.reg(a),
        }
    }

    fn write_register(&mut self, address: u8, value: u8) {
        match address {
            DEV_ID | KEY_LCK_EC_STAT | KEY_EVENTA..=KEY_EVENTJ => {}
            INT_STAT => {
                self.registers[usize::from(INT_STAT)] &= !value;
                // events left in the FIFO set K_INT again
                if !self.fifo.is_empty() {
                    self.registers[usize::from(INT_STAT)] |= K_INT;
                }
            }
            a if usize::from(a) < REGISTERS => self.registers[usize::from(a)] = value,
            _ => {}
        }
    }

    fn advance_pointer(&mut self) {
        let a = self.pointer.address;
        // the event registers are read at the same address: the FIFO moves
        if self.reg(CFG) & CFG_AUTO_INC != 0 && a != KEY_EVENTA {
            self.pointer.address = a.wrapping_add(1);
        }
    }
}

impl I2cTarget for Adp5587 {
    fn start(&mut self, _: u8, read: bool) -> bool {
        if self.in_reset {
            return false;
        }
        self.pointer.start(read);
        true
    }

    fn write(&mut self, byte: u8) -> bool {
        match self.pointer.written() {
            None => self.pointer.address = byte,
            Some(register) => {
                self.write_register(register, byte);
                self.advance_pointer();
            }
        }
        true
    }

    fn read(&mut self) -> u8 {
        let value = self.read_register(self.pointer.address);
        self.advance_pointer();
        value
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(d: &mut Adp5587, reg: u8, value: u8) {
        assert!(d.start(ADDRESS_REV_A, false));
        d.write(reg);
        d.write(value);
        d.stop();
    }

    fn read(d: &mut Adp5587, reg: u8) -> u8 {
        assert!(d.start(ADDRESS_REV_A, false));
        d.write(reg);
        d.stop();
        assert!(d.start(ADDRESS_REV_A, true));
        let value = d.read();
        d.stop();
        value
    }

    /// The setup of keypad-adp-5587.c, and the key event interrupt.
    fn configured() -> Adp5587 {
        let mut d = Adp5587::new();
        write(&mut d, 0x20, 0xFF);
        write(&mut d, 0x21, 0xFF);
        write(&mut d, 0x22, 0x03);
        write(&mut d, CFG, CFG_KE_IEN);
        d
    }

    #[test]
    fn a_key_is_a_press_then_a_release_event() {
        let mut d = configured();
        assert!(d.int_level());
        d.key(9, true);
        d.key(9, false);
        assert!(!d.int_level(), "INT low with events");
        assert_eq!(read(&mut d, KEY_LCK_EC_STAT), 2);
        assert_eq!(read(&mut d, KEY_EVENTA), PRESS | 106);
        assert_eq!(read(&mut d, KEY_EVENTA), 106);
        assert_eq!(read(&mut d, KEY_LCK_EC_STAT), 0);
        write(&mut d, INT_STAT, 0xFF);
        assert!(d.int_level());
    }

    #[test]
    fn clearing_with_events_left_keeps_int() {
        let mut d = configured();
        d.key(0, true);
        d.key(1, true);
        assert_eq!(read(&mut d, KEY_EVENTA), PRESS | 97);
        write(&mut d, INT_STAT, 0xFF);
        assert!(!d.int_level(), "an event is left");
    }

    #[test]
    fn lines_not_in_event_mode_make_no_event() {
        let mut d = Adp5587::new();
        d.key(3, true);
        assert_eq!(read(&mut d, KEY_LCK_EC_STAT), 0);
        assert_eq!(read(&mut d, 0x14), !0x08, "but the level is seen");
    }

    #[test]
    fn a_device_in_reset_does_not_answer() {
        let mut d = configured();
        d.set_reset(false);
        assert!(!d.start(ADDRESS_REV_A, false));
        d.set_reset(true);
        assert_eq!(read(&mut d, 0x20), 0, "the reset cleared the setup");
    }
}
