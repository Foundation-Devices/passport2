// SPDX-FileCopyrightText: © 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Embedded storage redundant reader.
//!
//! This crate provides a layer to a [`embedded-storage`] NOR flash device to
//! perform multiple redundant reads to the storage device while comparing
//! the contents of each read for consistency.  If the contents don't match
//! then it is retried a certain amount of times before giving up with
//! [`Error::InconsistentBuffers`].
//!
//! The [`RedundantRead`] structure accepts parameter for the buffer size,
//! number of redundant copies it keeps besides the caller's buffer.
//!
//! The higher the buffer size and more copies the higher the time to
//! compare the buffers.

#![no_std]

use embedded_storage::nor_flash::{
    ErrorType, NorFlash, NorFlashError, NorFlashErrorKind, ReadNorFlash,
};

/// Redundant reads layer.
///
/// - `N` is the length of each redundant copy.
/// - `COPIES` the number of redundant copies kept besides the caller's
///   buffer, so `COPIES + 1` reads are compared.
#[derive(Debug)]
pub struct RedundantRead<S, const N: usize, const COPIES: usize> {
    storage: S,
    buffers: [[u8; N]; COPIES],
    max_read_attempts: usize,
}

impl<S, const N: usize, const COPIES: usize> RedundantRead<S, N, COPIES> {
    /// A read is given up after `max_read_attempts` reads of the storage,
    /// or `COPIES + 1` if that is more.
    pub fn new(storage: S, max_read_attempts: usize) -> Self {
        Self {
            storage,
            buffers: [[0; N]; COPIES],
            max_read_attempts,
        }
    }

    /// Return the inner storage as a reference.
    pub fn as_inner(&self) -> &S {
        &self.storage
    }

    /// Return the inner storage as a mutable reference.
    pub fn as_mut_inner(&mut self) -> &mut S {
        &mut self.storage
    }
}

/// Errors that can happen while using [`RedundantRead`].
#[derive(Debug)]
pub enum Error<E> {
    /// None of the redundant reads performed matched.
    ///
    /// Data consistency cannot be guaranteed.
    InconsistentBuffers,
    /// A device error.
    Device(E),
}

impl<E> From<E> for Error<E> {
    fn from(error: E) -> Self {
        Self::Device(error)
    }
}

impl<E: NorFlashError> NorFlashError for Error<E> {
    fn kind(&self) -> NorFlashErrorKind {
        match self {
            Error::InconsistentBuffers => NorFlashErrorKind::Other,
            Error::Device(e) => e.kind(),
        }
    }
}

impl<S: ErrorType, const N: usize, const COPIES: usize> ErrorType
    for RedundantRead<S, N, COPIES>
{
    type Error = Error<S::Error>;
}

impl<S: ReadNorFlash, const N: usize, const COPIES: usize> ReadNorFlash
    for RedundantRead<S, N, COPIES>
{
    const READ_SIZE: usize = S::READ_SIZE;

    fn read(
        &mut self,
        offset: u32,
        bytes: &mut [u8],
    ) -> Result<(), Self::Error> {
        // Read is larger than what we support, just do it without redundancy.
        if bytes.len() > N {
            return self.storage.read(offset, bytes).map_err(Error::from);
        }

        let len = bytes.len();
        let mut num_reads = 0;

        // Each read replaces the oldest copy, the caller's buffer being one.
        loop {
            let copy = num_reads % (COPIES + 1);
            let buffer = match copy {
                0 => &mut *bytes,
                _ => &mut self.buffers[copy - 1][..len],
            };
            self.storage.read(offset, buffer)?;
            num_reads += 1;

            if num_reads > COPIES {
                if self.buffers.iter().all(|copy| copy[..len] == *bytes) {
                    return Ok(());
                }

                if num_reads >= self.max_read_attempts {
                    return Err(Error::InconsistentBuffers);
                }
            }
        }
    }

    fn capacity(&self) -> usize {
        self.storage.capacity()
    }
}

impl<S: NorFlash, const N: usize, const COPIES: usize> NorFlash
    for RedundantRead<S, N, COPIES>
{
    const WRITE_SIZE: usize = S::WRITE_SIZE;
    const ERASE_SIZE: usize = S::ERASE_SIZE;

    fn erase(&mut self, from: u32, to: u32) -> Result<(), Self::Error> {
        self.storage.erase(from, to).map_err(Error::from)
    }

    fn write(&mut self, offset: u32, bytes: &[u8]) -> Result<(), Self::Error> {
        self.storage.write(offset, bytes).map_err(Error::from)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Counting {
        reads: usize,
        /// The byte that fills the n-th read, from 1.
        fill: fn(usize) -> u8,
    }

    impl ErrorType for Counting {
        type Error = NorFlashErrorKind;
    }

    impl ReadNorFlash for Counting {
        const READ_SIZE: usize = 1;

        fn read(
            &mut self,
            _offset: u32,
            bytes: &mut [u8],
        ) -> Result<(), Self::Error> {
            self.reads += 1;
            bytes.fill((self.fill)(self.reads));
            Ok(())
        }

        fn capacity(&self) -> usize {
            8 * 1024 * 1024
        }
    }

    fn read(len: usize, fill: fn(usize) -> u8) -> (usize, Option<u8>) {
        let storage = Counting { reads: 0, fill };
        let mut flash = RedundantRead::<_, 1024, 2>::new(storage, 9);
        let mut buf = [0; 1025];
        let result = flash.read(0, &mut buf[..len]).ok().map(|()| {
            assert!(buf[..len].iter().all(|&b| b == buf[0]));
            buf[0]
        });
        (flash.as_inner().reads, result)
    }

    #[test]
    fn reads_up_to_n_bytes_are_compared() {
        assert_eq!(read(1, |_| 0xA5), (3, Some(0xA5)));
        assert_eq!(read(1024, |_| 0xA5), (3, Some(0xA5)));
        assert_eq!(read(1025, |_| 0xA5), (1, Some(0xA5)));
    }

    #[test]
    fn a_read_that_disagrees_is_replaced() {
        assert_eq!(
            read(32, |n| if n == 1 { 0 } else { 0xA5 }),
            (4, Some(0xA5))
        );
        assert_eq!(
            read(32, |n| if n == 2 { 0 } else { 0xA5 }),
            (5, Some(0xA5))
        );
    }

    #[test]
    fn reads_that_never_agree_fail() {
        assert_eq!(read(32, |n| n as u8), (9, None));
    }
}
