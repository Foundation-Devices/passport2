// SPDX-FileCopyrightText: © 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! # `embedded-storage-fs`
//!
//! A `std::fs::File' backed embedded-storage for `std' targets.

use embedded_storage::nor_flash::{
    check_erase, check_read, check_write, ErrorType, NorFlash, NorFlashError,
    NorFlashErrorKind, ReadNorFlash,
};
use std::{
    fs, io,
    io::{Read, Seek, SeekFrom, Write},
    path::Path,
};

#[derive(Debug)]
pub struct File<
    const READ_SIZE: usize,
    const WRITE_SIZE: usize,
    const ERASE_SIZE: usize,
> {
    file: fs::File,
    storage: Vec<u8>,
}

#[derive(Debug)]
pub enum Error {
    Io(io::Error),
    InvalidRead(NorFlashErrorKind),
    InvalidErase(NorFlashErrorKind),
    InvalidWrite(NorFlashErrorKind),
}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Self::Io(e)
    }
}

impl NorFlashError for Error {
    fn kind(&self) -> NorFlashErrorKind {
        match self {
            Error::Io(_) => NorFlashErrorKind::Other,
            Error::InvalidRead(kind) => *kind,
            Error::InvalidErase(kind) => *kind,
            Error::InvalidWrite(kind) => *kind,
        }
    }
}

impl<
        const READ_SIZE: usize,
        const WRITE_SIZE: usize,
        const ERASE_SIZE: usize,
    > File<READ_SIZE, WRITE_SIZE, ERASE_SIZE>
{
    pub fn open<P>(path: P, capacity: usize) -> io::Result<Self>
    where
        P: AsRef<Path>,
    {
        let mut file = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(path)?;
        let mut storage = Vec::new();
        file.read_to_end(&mut storage)?;

        // If the file doesn't match the capacity just resize it, it can
        // silently truncate the file or extend it and fill it with blank
        // bytes.
        let len = storage.len();
        storage.resize(capacity, 0xFF);

        let mut flash = Self { file, storage };
        if len != capacity {
            flash.persist(0, capacity)?;
            flash.file.set_len(
                u64::try_from(capacity).expect("usize bigger than u64"),
            )?;
        }
        Ok(flash)
    }

    // Write back only the bytes an operation changed. Rewriting the whole
    // file each time made every page program in the simulator take seconds.
    fn persist(&mut self, from: usize, to: usize) -> io::Result<()> {
        let from_u64 = u64::try_from(from).expect("usize bigger than u64");
        self.file.seek(SeekFrom::Start(from_u64))?;
        self.file.write_all(&self.storage[from..to])
    }
}

impl<
        const READ_SIZE: usize,
        const WRITE_SIZE: usize,
        const ERASE_SIZE: usize,
    > ErrorType for File<READ_SIZE, WRITE_SIZE, ERASE_SIZE>
{
    type Error = Error;
}

impl<
        const READ_SIZE: usize,
        const WRITE_SIZE: usize,
        const ERASE_SIZE: usize,
    > ReadNorFlash for File<READ_SIZE, WRITE_SIZE, ERASE_SIZE>
{
    const READ_SIZE: usize = READ_SIZE;

    fn read(
        &mut self,
        offset: u32,
        bytes: &mut [u8],
    ) -> Result<(), Self::Error> {
        check_read(&self, offset, bytes.len()).map_err(Error::InvalidRead)?;

        let offset = usize::try_from(offset).expect("u32 bigger than usize");
        bytes.copy_from_slice(&self.storage[offset..offset + bytes.len()]);
        Ok(())
    }

    fn capacity(&self) -> usize {
        self.storage.len()
    }
}

impl<
        const READ_SIZE: usize,
        const WRITE_SIZE: usize,
        const ERASE_SIZE: usize,
    > NorFlash for File<READ_SIZE, WRITE_SIZE, ERASE_SIZE>
{
    const WRITE_SIZE: usize = WRITE_SIZE;
    const ERASE_SIZE: usize = ERASE_SIZE;

    fn erase(&mut self, from: u32, to: u32) -> Result<(), Self::Error> {
        check_erase(&self, from, to).map_err(Error::InvalidErase)?;

        let from = usize::try_from(from).expect("u32 bigger than usize");
        let to = usize::try_from(to).expect("u32 bigger than usize");
        self.storage[from..to].fill(0xFF);
        self.persist(from, to)?;
        Ok(())
    }

    fn write(&mut self, offset: u32, bytes: &[u8]) -> Result<(), Self::Error> {
        check_write(&self, offset, bytes.len()).map_err(Error::InvalidWrite)?;

        let offset = usize::try_from(offset).expect("u32 bigger than usize");
        // Programming NOR flash can only clear bits.
        for (cell, byte) in self.storage[offset..offset + bytes.len()]
            .iter_mut()
            .zip(bytes)
        {
            *cell &= byte;
        }
        self.persist(offset, offset + bytes.len())?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    type Flash = File<1, 1, 4096>;

    const CAPACITY: usize = 3 * 4096;

    fn temp_path(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "embedded-storage-fs-{}-{}.bin",
            std::process::id(),
            name
        ));
        let _ = fs::remove_file(&path);
        path
    }

    #[test]
    fn a_new_file_is_blank_flash_of_the_full_capacity() {
        let path = temp_path("new");
        let mut flash = Flash::open(&path, CAPACITY).unwrap();

        let mut buf = vec![0; CAPACITY];
        flash.read(0, &mut buf).unwrap();
        assert_eq!(buf, vec![0xFF; CAPACITY]);
        assert_eq!(fs::read(&path).unwrap(), vec![0xFF; CAPACITY]);

        fs::remove_file(&path).unwrap();
    }

    #[test]
    fn a_file_of_another_size_is_resized_to_the_capacity() {
        let path = temp_path("resize");

        fs::write(&path, [0x00; 100]).unwrap();
        Flash::open(&path, CAPACITY).unwrap();
        let mut expected = vec![0xFF; CAPACITY];
        expected[..100].fill(0x00);
        assert_eq!(fs::read(&path).unwrap(), expected);

        fs::write(&path, vec![0x00; 2 * CAPACITY]).unwrap();
        Flash::open(&path, CAPACITY).unwrap();
        assert_eq!(fs::read(&path).unwrap(), vec![0x00; CAPACITY]);

        fs::remove_file(&path).unwrap();
    }

    #[test]
    fn writes_and_erases_survive_reopening() {
        let path = temp_path("reopen");
        let mut flash = Flash::open(&path, CAPACITY).unwrap();

        // Programming only clears bits.
        flash.write(4096 + 10, &[0x0F, 0xF3]).unwrap();
        flash.write(4096 + 10, &[0xF0, 0xF3]).unwrap();
        flash.write(2 * 4096, &[0x12]).unwrap();
        flash.erase(2 * 4096, 3 * 4096).unwrap();
        drop(flash);

        let mut expected = vec![0xFF; CAPACITY];
        expected[4096 + 10] = 0x00;
        expected[4096 + 11] = 0xF3;
        assert_eq!(fs::read(&path).unwrap(), expected);

        let mut flash = Flash::open(&path, CAPACITY).unwrap();
        let mut buf = vec![0; CAPACITY];
        flash.read(0, &mut buf).unwrap();
        assert_eq!(buf, expected);

        fs::remove_file(&path).unwrap();
    }

    #[test]
    fn an_operation_writes_only_the_bytes_it_changed() {
        let path = temp_path("only-changed");
        let mut flash = Flash::open(&path, CAPACITY).unwrap();

        // Change the file behind the model's back. Writing back the whole
        // storage would put 0xFF here again.
        let mut other = fs::OpenOptions::new().write(true).open(&path).unwrap();
        other.write_all(&[0x55]).unwrap();
        drop(other);

        flash.write(4096, &[0x00]).unwrap();
        flash.erase(2 * 4096, 3 * 4096).unwrap();

        let file = fs::read(&path).unwrap();
        assert_eq!(file[0], 0x55);
        assert_eq!(file[4096], 0x00);

        fs::remove_file(&path).unwrap();
    }
}
