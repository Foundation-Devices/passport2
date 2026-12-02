// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The BQ27520-G4 fuel gauge (U27) of the color Passport, on I2C2 at 0x55:
//! its standard commands (16-bit values, little endian) and the Control
//! subcommands the firmware uses. Its SOC_INT output (PE10) gives a 1 ms pulse
//! at each change of the state of charge; the firmware measures the pulse
//! and then reads the gauge again.

use super::i2c::{I2cTarget, RegisterPointer};

pub const ADDRESS: u8 = 0x55;

const CNTL: u8 = 0x00;
const TEMP: u8 = 0x06;
const VOLT: u8 = 0x08;
const FLAGS: u8 = 0x0A;
const AI: u8 = 0x14;
const SOC: u8 = 0x20;

const CONTROL_STATUS: u16 = 0x0000;
const DEVICE_TYPE: u16 = 0x0001;
const FW_VERSION: u16 = 0x0002;
const SEALED: u16 = 0x0020;
const STATUS_SS: u16 = 1 << 13;
const FLAGS_BAT_DET: u16 = 1 << 3;
const FLAGS_DSG: u16 = 1 << 0;
const FLAGS_CHG: u16 = 1 << 8;

/// Picoseconds.
const SOC_INT_PULSE: u64 = 1_000_000_000;

pub struct Bq27520 {
    registers: [u8; 0x80],
    pointer: RegisterPointer,
    /// The last Control subcommand.
    subcommand: u16,
    sealed: bool,
    /// State of charge, %.
    pub soc: u8,
    pub millivolts: u16,
    pub charging: bool,
    /// SOC_INT is low until then, picoseconds.
    pulse_until: u64,
    /// A pulse waits for the time of the board.
    pulse_pending: bool,
}

impl Default for Bq27520 {
    fn default() -> Self {
        Self::new(80)
    }
}

impl Bq27520 {
    pub fn new(soc: u8) -> Self {
        let mut gauge = Self {
            registers: [0; 0x80],
            pointer: RegisterPointer::default(),
            subcommand: 0,
            sealed: true,
            soc: 0,
            millivolts: 0,
            charging: false,
            pulse_until: 0,
            pulse_pending: false,
        };
        gauge.set_soc(soc);
        gauge.pulse_pending = false;
        gauge
    }

    /// A new state of charge: the voltage follows it, SOC_INT pulses.
    pub fn set_soc(&mut self, soc: u8) {
        let soc = soc.min(100);
        if soc != self.soc {
            self.pulse_pending = true;
        }
        self.soc = soc;
        self.millivolts = 3400 + u16::from(soc) * 8;
    }

    pub fn set_charging(&mut self, charging: bool) {
        if charging != self.charging {
            self.pulse_pending = true;
        }
        self.charging = charging;
    }

    /// The level of SOC_INT at `now`, and starts a pending pulse.
    pub fn soc_int(&mut self, now: u64) -> bool {
        if std::mem::take(&mut self.pulse_pending) {
            self.pulse_until = now + SOC_INT_PULSE;
        }
        now >= self.pulse_until
    }

    pub fn next_event(&self, now: u64) -> Option<u64> {
        if self.pulse_pending { Some(now) } else { (now < self.pulse_until).then_some(self.pulse_until) }
    }

    fn value(&self, command: u8) -> u16 {
        match command & !1 {
            CNTL => match self.subcommand {
                CONTROL_STATUS => {
                    if self.sealed {
                        STATUS_SS
                    } else {
                        0
                    }
                }
                DEVICE_TYPE => 0x0520,
                FW_VERSION => 0x0329,
                _ => 0,
            },
            // 0.1 K: 25 °C
            TEMP => 2982,
            VOLT => self.millivolts,
            FLAGS => FLAGS_BAT_DET | if self.charging { FLAGS_CHG } else { FLAGS_DSG },
            AI => (if self.charging { 300i16 } else { -50 }) as u16,
            SOC => u16::from(self.soc),
            other => u16::from_le_bytes([self.registers[usize::from(other)], self.registers[usize::from(other) + 1]]),
        }
    }

    fn write_register(&mut self, register: u8, byte: u8) {
        if usize::from(register) >= self.registers.len() {
            return;
        }
        self.registers[usize::from(register)] = byte;
        if register == CNTL + 1 {
            self.subcommand = u16::from_le_bytes([self.registers[0], byte]);
            if self.subcommand == SEALED {
                self.sealed = true;
            }
        }
    }
}

impl I2cTarget for Bq27520 {
    fn start(&mut self, _: u8, read: bool) -> bool {
        self.pointer.start(read);
        true
    }

    fn write(&mut self, byte: u8) -> bool {
        match self.pointer.written() {
            None => self.pointer.address = byte,
            Some(register) => {
                self.write_register(register, byte);
                self.pointer.address = register.wrapping_add(1);
            }
        }
        true
    }

    fn read(&mut self) -> u8 {
        let a = self.pointer.address;
        let [low, high] = self.value(a & !1).to_le_bytes();
        self.pointer.address = a.wrapping_add(1);
        if a & 1 == 0 { low } else { high }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write(g: &mut Bq27520, register: u8, byte: u8) {
        g.start(ADDRESS, false);
        g.write(register);
        g.write(byte);
        g.stop();
    }

    fn read16(g: &mut Bq27520, register: u8) -> u16 {
        g.start(ADDRESS, false);
        g.write(register);
        g.start(ADDRESS, true);
        let v = u16::from_le_bytes([g.read(), g.read()]);
        g.stop();
        v
    }

    #[test]
    fn the_probe_of_bq27520_c() {
        let mut g = Bq27520::new(55);
        write(&mut g, 0x00, 0x01);
        write(&mut g, 0x01, 0x00);
        assert_eq!(read16(&mut g, 0x00), 0x0520);
        write(&mut g, 0x00, 0x00);
        write(&mut g, 0x01, 0x00);
        assert_eq!(read16(&mut g, 0x00) & STATUS_SS, STATUS_SS);
        assert_eq!(read16(&mut g, SOC), 55);
        assert_eq!(read16(&mut g, FLAGS) & FLAGS_BAT_DET, FLAGS_BAT_DET);
        assert!(read16(&mut g, VOLT) <= 6000);
    }

    #[test]
    fn a_change_of_charge_pulses_soc_int() {
        let mut g = Bq27520::new(55);
        assert!(g.soc_int(0));
        g.set_soc(54);
        assert_eq!(g.next_event(100), Some(100));
        assert!(!g.soc_int(100));
        assert!(g.soc_int(100 + SOC_INT_PULSE));
    }
}
