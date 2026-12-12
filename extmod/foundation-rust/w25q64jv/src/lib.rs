// Driver for Winbond W25Q64JV SPI flash.
//
// SPDX-FileCopyrightText: © 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Winbond W25Q64JV SPI flash driver.
//!
//! This crate provides a minimal driver over a
//! [`embedded_hal::spi::SpiDevice`] for the W25Q64JV SPI NOR flash.

#![no_std]

use bitflags::bitflags;
use core::fmt::Debug;
use embedded_hal::spi::{Operation, SpiDevice};
use embedded_storage::nor_flash::{
    check_erase, check_read, check_write, ErrorType, NorFlash, NorFlashError,
    NorFlashErrorKind, ReadNorFlash,
};

pub mod command {
    pub const PAGE_PROGRAM: u8 = 0x02;
    pub const READ_STATUS_REGISTER_1: u8 = 0x05;
    pub const FAST_READ: u8 = 0x0B;
    pub const WRITE_ENABLE: u8 = 0x06;
    pub const SECTOR_ERASE: u8 = 0x20;
    pub const BLOCK_ERASE_64KIB: u8 = 0xD8;
}

bitflags! {
    // Status 1 register bits.
    #[derive(Debug, PartialEq, Eq)]
    pub struct Status1: u8 {
        /// Write in progress.
        const BUSY = 1 << 0;
        /// Write enable latch.
        const WEL = 1 << 1;
        const BP0 = 1 << 2;
        const BP1 = 1 << 3;
        const BP2 = 1 << 4;
        const TB = 1 << 5;
        const SEC = 1 << 6;
        const SRP = 1 << 7;
    }
}

/// How long a program or erase may keep the chip busy, in milliseconds:
/// twice the datasheet's maximum.
pub mod timeout_ms {
    pub const PAGE_PROGRAM: u32 = 2 * 3;
    pub const SECTOR_ERASE: u32 = 2 * 400;
    pub const BLOCK_ERASE_64KIB: u32 = 2 * 2000;
}

/// Driver for Winbond W25Q64JV SPI flash.
#[derive(Debug)]
pub struct W25Q64JV<D> {
    device: D,
    now_ms: fn() -> u32,
    /// The program or erase that may still be running: when it started and
    /// its timeout, in milliseconds. Set before its command is sent, as a
    /// transfer that fails part-way may still have started it.
    busy: Option<(u32, u32)>,
}

impl<D> W25Q64JV<D> {
    /// `now_ms` gives the time in milliseconds for the timeouts, and may
    /// wrap.
    pub fn new(device: D, now_ms: fn() -> u32) -> Self {
        // An erase started before a reset can still be running.
        let busy = Some((now_ms(), timeout_ms::BLOCK_ERASE_64KIB));
        Self {
            device,
            now_ms,
            busy,
        }
    }

    fn start(&mut self, timeout: u32) {
        self.busy = Some(((self.now_ms)(), timeout));
    }
}

impl<D: SpiDevice> W25Q64JV<D> {
    pub fn fast_read(
        &mut self,
        offset: u32,
        buf: &mut [u8],
    ) -> Result<(), Error<D::Error>> {
        self.flush()?;

        let offset = offset_to_bytes(offset);
        self.device.transaction(&mut [
            Operation::Write(&[
                command::FAST_READ,
                offset[0],
                offset[1],
                offset[2],
                // This byte is necessary as the chip needs 8 dummy clocks
                // (a byte essentially) to allow the device to set the
                // offset internally.
                //
                // Fast read is needed when running at max. frequency.
                0,
            ]),
            Operation::Read(buf),
        ])?;

        Ok(())
    }

    pub fn page_program(
        &mut self,
        offset: u32,
        buf: &[u8],
    ) -> Result<(), Error<D::Error>> {
        // Flush before assertions is intentional.
        self.flush()?;

        // These are assertions to avoid logic errors, there should never be a
        // case where code using this driver doesn't perform the page program
        // in chunks or where the page offset is not aligned.
        assert!(!buf.is_empty() && buf.len() <= 256);

        let offset = offset_to_bytes(offset);
        self.device.write(&[command::WRITE_ENABLE])?;
        self.start(timeout_ms::PAGE_PROGRAM);
        self.device.transaction(&mut [
            Operation::Write(&[
                command::PAGE_PROGRAM,
                offset[0],
                offset[1],
                offset[2],
            ]),
            Operation::Write(buf),
        ])?;

        Ok(())
    }

    /// Read status register 1.
    pub fn read_status_1(&mut self) -> Result<Status1, Error<D::Error>> {
        let mut result = [0];
        self.device
            .transaction(&mut [
                Operation::Write(&[command::READ_STATUS_REGISTER_1]),
                Operation::Read(&mut result),
            ])
            .map(|_| {
                Status1::from_bits(result[0]).expect("bits should all be known")
            })
            .map_err(Error::from)
    }

    /// Erase a sector.
    pub fn sector_erase(&mut self, offset: u32) -> Result<(), Error<D::Error>> {
        self.flush()?;

        let offset = offset_to_bytes(offset);
        self.device.write(&[command::WRITE_ENABLE])?;
        self.start(timeout_ms::SECTOR_ERASE);
        self.device.write(&[
            command::SECTOR_ERASE,
            offset[0],
            offset[1],
            offset[2],
        ])?;

        Ok(())
    }

    /// Erase a 64 KiB block.
    pub fn block_erase_64kib(
        &mut self,
        offset: u32,
    ) -> Result<(), Error<D::Error>> {
        self.flush()?;

        let offset = offset_to_bytes(offset);
        self.device.write(&[command::WRITE_ENABLE])?;
        self.start(timeout_ms::BLOCK_ERASE_64KIB);
        self.device.write(&[
            command::BLOCK_ERASE_64KIB,
            offset[0],
            offset[1],
            offset[2],
        ])?;

        Ok(())
    }

    /// Whether a program or erase is still running, or an error once it has
    /// run past its timeout.
    ///
    /// The status is read only while one may be.
    pub fn is_busy(&mut self) -> Result<bool, Error<D::Error>> {
        let Some((start, timeout)) = self.busy else {
            return Ok(false);
        };

        if !self.read_status_1()?.contains(Status1::BUSY) {
            self.busy = None;
            Ok(false)
        } else if (self.now_ms)().wrapping_sub(start) > timeout {
            Err(Error::Timeout)
        } else {
            Ok(true)
        }
    }

    /// Flush the contents of the SPI flash.
    ///
    /// After a read or erase operation on the memory will be busy writing
    /// or erasing the data, this method waits for the memory to finish the
    /// internal operations.
    pub fn flush(&mut self) -> Result<(), Error<D::Error>> {
        while self.is_busy()? {}

        Ok(())
    }
}

/// Errors that can happend when using the flash.
#[derive(Debug)]
pub enum Error<E> {
    /// The underlying SPI driver returned an error.
    SpiDevice(E),
    /// A program or erase ran past its timeout.
    Timeout,
    /// The offset or length isn't a multiple of the operation's unit.
    NotAligned,
    /// The range runs past the end of the flash.
    OutOfBounds,
}

impl<E> Error<E> {
    fn check(result: Result<(), NorFlashErrorKind>) -> Result<(), Self> {
        result.map_err(|kind| match kind {
            NorFlashErrorKind::NotAligned => Error::NotAligned,
            _ => Error::OutOfBounds,
        })
    }
}

impl<E> From<E> for Error<E> {
    fn from(e: E) -> Self {
        Error::SpiDevice(e)
    }
}

impl<E: Debug> NorFlashError for Error<E> {
    fn kind(&self) -> NorFlashErrorKind {
        match self {
            Error::SpiDevice(_) | Error::Timeout => NorFlashErrorKind::Other,
            Error::NotAligned => NorFlashErrorKind::NotAligned,
            Error::OutOfBounds => NorFlashErrorKind::OutOfBounds,
        }
    }
}

impl<D: SpiDevice> ErrorType for W25Q64JV<D> {
    type Error = Error<D::Error>;
}

impl<D: SpiDevice> ReadNorFlash for W25Q64JV<D> {
    const READ_SIZE: usize = 1;

    fn read(
        &mut self,
        offset: u32,
        bytes: &mut [u8],
    ) -> Result<(), Self::Error> {
        Error::check(check_read(self, offset, bytes.len()))?;
        self.fast_read(offset, bytes)
    }

    fn capacity(&self) -> usize {
        8 * 1024 * 1024
    }
}

impl<D: SpiDevice> NorFlash for W25Q64JV<D> {
    // From Winbond datasheet, they allow from 1 to 256 bytes to be written.
    //
    // (At previously erased locations)
    const WRITE_SIZE: usize = 1;
    const ERASE_SIZE: usize = 4096;

    /// Erases with 64 KiB blocks where they fit, and sectors elsewhere.
    fn erase(&mut self, from: u32, to: u32) -> Result<(), Self::Error> {
        Error::check(check_erase(self, from, to))?;

        let mut offset = from;
        while offset < to {
            if offset % BLOCK_SIZE == 0 && to - offset >= BLOCK_SIZE {
                self.block_erase_64kib(offset)?;
                offset += BLOCK_SIZE;
            } else {
                self.sector_erase(offset)?;
                offset += Self::ERASE_SIZE as u32;
            }
        }

        Ok(())
    }

    /// Programs a page at a time, as a page program wraps at the end of its
    /// page.
    fn write(
        &mut self,
        mut offset: u32,
        mut bytes: &[u8],
    ) -> Result<(), Self::Error> {
        Error::check(check_write(self, offset, bytes.len()))?;

        while !bytes.is_empty() {
            let page_left = (PAGE_SIZE - offset % PAGE_SIZE) as usize;
            let (page, rest) = bytes.split_at(page_left.min(bytes.len()));
            self.page_program(offset, page)?;
            offset += page.len() as u32;
            bytes = rest;
        }

        Ok(())
    }
}

const PAGE_SIZE: u32 = 256;
const BLOCK_SIZE: u32 = 64 * 1024;

fn offset_to_bytes(offset: u32) -> [u8; 3] {
    assert!(offset < 1 << 24);

    [
        ((offset >> 16) & 0xFF) as u8,
        ((offset >> 8) & 0xFF) as u8,
        (offset & 0xFF) as u8,
    ]
}
