// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! An I2C bus of the board: the targets on it by their 7-bit address. The
//! controller of the chip gives the bus its transfers; the bus gives each one
//! to the target it addresses, and a missing target does not acknowledge.

use std::sync::{Arc, Mutex};

/// A device on an I2C bus.
pub trait I2cTarget: Send {
    /// A start (or a repeated start) for this target, `read` for a transfer
    /// from it. Whether it acknowledges its address.
    fn start(&mut self, address: u8, read: bool) -> bool {
        let _ = (address, read);
        true
    }
    /// A byte from the controller; whether the target acknowledges it.
    fn write(&mut self, byte: u8) -> bool;
    /// A byte for the controller.
    fn read(&mut self) -> u8;
    /// The stop condition.
    fn stop(&mut self) {}
}

pub type Shared<T> = Arc<Mutex<T>>;

pub fn shared<T>(device: T) -> Shared<T> {
    Arc::new(Mutex::new(device))
}

#[derive(Default)]
pub struct I2cBus {
    targets: Vec<(u8, Shared<dyn I2cTarget>)>,
    /// The target of the transfer in progress.
    current: Option<usize>,
}

impl I2cBus {
    /// Puts `target` on the bus at the 7-bit `address`.
    pub fn attach(&mut self, address: u8, target: Shared<dyn I2cTarget>) {
        self.targets.push((address, target));
    }

    fn with<R>(&self, index: usize, f: impl FnOnce(&mut dyn I2cTarget) -> R) -> R {
        let mut target = self.targets[index].1.lock().unwrap_or_else(|e| e.into_inner());
        f(&mut *target)
    }

    pub fn start(&mut self, address: u8, read: bool) -> bool {
        if let Some(previous) = self.current.take() {
            // a repeated start for another target: the first one sees its end
            if self.targets[previous].0 != address {
                self.with(previous, |t| t.stop());
            }
        }
        self.current = self.targets.iter().position(|(a, _)| *a == address);
        match self.current {
            Some(index) => self.with(index, |t| t.start(address, read)),
            None => false,
        }
    }

    pub fn write(&mut self, byte: u8) -> bool {
        self.current.is_some_and(|index| self.with(index, |t| t.write(byte)))
    }

    pub fn read(&mut self) -> u8 {
        self.current.map_or(0xFF, |index| self.with(index, |t| t.read()))
    }

    pub fn stop(&mut self) {
        if let Some(index) = self.current.take() {
            self.with(index, |t| t.stop());
        }
    }
}

/// The register pointer of a device with byte registers: the first byte
/// written after a start for a write sets it.
#[derive(Default)]
pub struct RegisterPointer {
    pub address: u8,
    /// The next byte written is the register address.
    expecting: bool,
}

impl RegisterPointer {
    pub fn start(&mut self, read: bool) {
        self.expecting = !read;
    }

    /// A byte written: `None` when it was the register address, else the
    /// register to write it to.
    pub fn written(&mut self) -> Option<u8> {
        if std::mem::take(&mut self.expecting) { None } else { Some(self.address) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Default)]
    struct Echo {
        last: u8,
        stops: u32,
    }

    impl I2cTarget for Echo {
        fn write(&mut self, byte: u8) -> bool {
            self.last = byte;
            true
        }
        fn read(&mut self) -> u8 {
            self.last
        }
        fn stop(&mut self) {
            self.stops += 1;
        }
    }

    #[test]
    fn a_transfer_goes_to_the_addressed_target() {
        let echo = shared(Echo::default());
        let mut bus = I2cBus::default();
        bus.attach(0x34, echo.clone());
        assert!(!bus.start(0x30, false), "no target there");
        assert!(!bus.write(1));
        assert!(bus.start(0x34, false));
        assert!(bus.write(0x42));
        bus.stop();
        assert!(bus.start(0x34, true));
        assert_eq!(bus.read(), 0x42);
        bus.stop();
        assert_eq!(echo.lock().unwrap().stops, 2);
    }
}
