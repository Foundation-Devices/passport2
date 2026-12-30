// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A microSD card (SDHC, version 2) in the slot J1, on SDMMC1: the state
//! machine of the card for the commands of the STM32H7 HAL (sd.c of the
//! bootloader, sdcard.c of MicroPython), its blocks in a raw image file of
//! the computer, written through.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::Path;

const BLOCK: usize = 512;
const RCA: u32 = 0x1234;

/// The response of a command.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Response {
    None,
    /// R1, R1b, R6, R7.
    Short(u32),
    /// R3: the OCR, with no valid CRC.
    Ocr(u32),
    /// R2: CID or CSD, the highest bits first.
    Long([u32; 4]),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Idle = 0,
    Ready = 1,
    Ident = 2,
    Standby = 3,
    Transfer = 4,
    Data = 5,
    Receive = 6,
}

/// What the data lines carry after a command.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Transfer {
    None,
    Read { block: u64, multiple: bool },
    Write { block: u64, multiple: bool },
    Scr,
    SdStatus,
    Switch,
}

pub struct SdCard {
    file: File,
    blocks: u64,
    serial: u32,
    state: State,
    app_command: bool,
    transfer: Transfer,
    wide: bool,
}

impl SdCard {
    /// The card with the blocks of the image `path` (its size a multiple of
    /// 512 bytes; at least 1 MB).
    pub fn open(path: &Path) -> Result<Self, String> {
        let file = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(path)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        let size = file.metadata().map_err(|e| format!("{}: {e}", path.display()))?.len();
        if size < 1 << 20 {
            return Err(format!("{}: {size} bytes, too small for a microSD card", path.display()));
        }
        Ok(Self {
            file,
            blocks: size / BLOCK as u64,
            serial: serial(path),
            state: State::Idle,
            app_command: false,
            transfer: Transfer::None,
            wide: false,
        })
    }

    /// The card status of R1.
    fn status(&self) -> u32 {
        let ready = if matches!(self.state, State::Transfer) { 1 << 8 } else { 0 };
        ((self.state as u32) << 9) | ready | if self.app_command { 1 << 5 } else { 0 }
    }

    fn cid(&self) -> [u32; 4] {
        // manufacturer 0x03, OEM "FD", product "CORE ", revision 1.0, serial, 2026-12
        let cid: u128 = (0x03u128 << 120)
            | (u128::from(u16::from_be_bytes(*b"FD")) << 104)
            | (u128::from(u64::from_be_bytes(*b"\0\0\0CORE ") & 0xFF_FFFF_FFFF) << 64)
            | (0x10u128 << 56)
            | (u128::from(self.serial) << 24)
            | (0x1AC << 8)
            | 1;
        split(cid)
    }

    fn csd(&self) -> [u32; 4] {
        let c_size = (self.blocks / 1024).saturating_sub(1) as u128;
        let csd: u128 = (1u128 << 126) // CSD version 2
            | (0x0Eu128 << 112) // TAAC
            | (0x32u128 << 96) // TRAN_SPEED: 25 MHz
            | (0x5B5u128 << 84) // CCC
            | (9u128 << 80) // READ_BL_LEN
            | ((c_size & 0x3F_FFFF) << 48)
            | (1u128 << 46) // ERASE_BLK_EN
            | (0x7Fu128 << 39) // SECTOR_SIZE
            | (2u128 << 26) // R2W_FACTOR
            | (9u128 << 22) // WRITE_BL_LEN
            | 1;
        split(csd)
    }

    pub fn command(&mut self, index: u8, argument: u32) -> Response {
        let app = std::mem::take(&mut self.app_command);
        // Not initialised yet: only the commands that start the initialisation get an answer.
        if self.state == State::Idle && !matches!((app, index), (_, 0 | 8 | 55) | (true, 41)) {
            return Response::None;
        }
        if app {
            match index {
                // SET_BUS_WIDTH
                6 => {
                    self.wide = argument & 3 == 2;
                    return Response::Short(self.status());
                }
                // SD_STATUS
                13 => {
                    self.transfer = Transfer::SdStatus;
                    return Response::Short(self.status());
                }
                // SD_SEND_OP_COND: ready, high capacity, 2.7-3.6 V
                41 => {
                    if self.state == State::Idle {
                        self.state = State::Ready;
                    }
                    return Response::Ocr(0xC0FF_8000);
                }
                // SEND_SCR
                51 => {
                    self.transfer = Transfer::Scr;
                    return Response::Short(self.status());
                }
                _ => {}
            }
        }
        match index {
            0 => {
                self.state = State::Idle;
                self.transfer = Transfer::None;
                Response::None
            }
            2 => {
                self.state = State::Ident;
                Response::Long(self.cid())
            }
            3 => {
                self.state = State::Standby;
                Response::Short(RCA << 16 | ((self.state as u32) << 9) | 1 << 8)
            }
            // SWITCH_FUNC: its status block
            6 => {
                self.transfer = Transfer::Switch;
                Response::Short(self.status())
            }
            7 => {
                let status = self.status();
                self.state = if argument >> 16 == RCA { State::Transfer } else { State::Standby };
                Response::Short(status)
            }
            // SEND_IF_COND: the voltage and the check pattern back
            8 => Response::Short(argument & 0xFFF),
            9 => Response::Long(self.csd()),
            10 => Response::Long(self.cid()),
            12 => {
                let status = self.status();
                self.transfer = Transfer::None;
                self.state = State::Transfer;
                Response::Short(status)
            }
            13 => Response::Short(self.status()),
            16 | 23 | 32 | 33 | 38 => Response::Short(self.status()),
            17 | 18 => {
                let status = self.status();
                self.transfer = Transfer::Read { block: u64::from(argument), multiple: index == 18 };
                self.state = State::Data;
                Response::Short(status)
            }
            24 | 25 => {
                let status = self.status();
                self.transfer = Transfer::Write { block: u64::from(argument), multiple: index == 25 };
                self.state = State::Receive;
                Response::Short(status)
            }
            55 => {
                self.app_command = true;
                Response::Short(self.status())
            }
            _ => Response::None,
        }
    }

    pub fn read_block(&mut self, buf: &mut [u8]) -> bool {
        buf.fill(0);
        match self.transfer {
            Transfer::Read { block, multiple } => {
                if block >= self.blocks {
                    return false;
                }
                let n = BLOCK.min(buf.len());
                let ok = self.file.seek(SeekFrom::Start(block * BLOCK as u64)).is_ok()
                    && self.file.read_exact(&mut buf[..n]).is_ok();
                self.transfer = if multiple { Transfer::Read { block: block + 1, multiple } } else { Transfer::None };
                if !multiple {
                    self.state = State::Transfer;
                }
                ok
            }
            Transfer::Scr => {
                // SCR version 1.0, SD 3.0, SDHC security, 1-bit and 4-bit buses
                let scr = [0x02, 0x35, 0x80, 0x00, 0x00, 0x00, 0x00, 0x00];
                let n = buf.len().min(8);
                buf[..n].copy_from_slice(&scr[..n]);
                self.transfer = Transfer::None;
                true
            }
            Transfer::SdStatus => {
                buf[0] = if self.wide { 0x80 } else { 0x00 };
                self.transfer = Transfer::None;
                true
            }
            Transfer::Switch => {
                // 200 mA, function groups supporting their default function
                if buf.len() >= 14 {
                    buf[1] = 200;
                    buf[13] = 0x03;
                }
                self.transfer = Transfer::None;
                true
            }
            Transfer::None | Transfer::Write { .. } => false,
        }
    }

    pub fn write_block(&mut self, data: &[u8]) -> bool {
        let Transfer::Write { block, multiple } = self.transfer else { return false };
        if block >= self.blocks || data.len() < BLOCK {
            return false;
        }
        let ok = self.file.seek(SeekFrom::Start(block * BLOCK as u64)).is_ok()
            && self.file.write_all(&data[..BLOCK]).is_ok();
        self.transfer = if multiple { Transfer::Write { block: block + 1, multiple } } else { Transfer::None };
        if !multiple {
            self.state = State::Transfer;
        }
        ok
    }
}

/// The serial number in the CID: each image file is a card of its own (FNV-1a of
/// its path), so that the firmware can tell a swapped card.
fn serial(path: &Path) -> u32 {
    let path = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    path.to_string_lossy().bytes().fold(0x811C_9DC5, |hash, byte| (hash ^ u32::from(byte)).wrapping_mul(0x0100_0193))
}

fn split(value: u128) -> [u32; 4] {
    [(value >> 96) as u32, (value >> 64) as u32, (value >> 32) as u32, value as u32]
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;

    fn card(blocks: usize) -> (SdCard, PathBuf) {
        let path = std::env::temp_dir().join(format!("core-emu-sd-{}-{blocks}.img", std::process::id()));
        let mut image = vec![0u8; blocks * BLOCK];
        image[BLOCK] = 0xAB;
        std::fs::write(&path, image).unwrap();
        (SdCard::open(&path).unwrap(), path)
    }

    fn initialise(sd: &mut SdCard) {
        for (index, argument) in [(55, 0), (41, 0x5130_0000), (2, 0), (3, 0), (7, RCA << 16)] {
            assert_ne!(sd.command(index, argument), Response::None, "CMD{index}");
        }
    }

    #[test]
    fn a_card_just_put_in_takes_no_data() {
        let (mut sd, path) = card(2051);
        for index in [2, 3, 7, 10, 12, 13, 17, 18, 24, 25, 41] {
            assert_eq!(sd.command(index, 1), Response::None, "CMD{index}");
            assert!(!sd.read_block(&mut [0u8; BLOCK]) && !sd.write_block(&[7u8; BLOCK]), "CMD{index}");
        }
        initialise(&mut sd);
        sd.command(17, 1);
        let mut buf = [0u8; BLOCK];
        assert!(sd.read_block(&mut buf));
        assert_eq!(buf[0], 0xAB, "the block is as before");
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn the_initialisation_of_the_hal() {
        let (mut sd, path) = card(4096);
        assert_eq!(sd.command(0, 0), Response::None);
        assert_eq!(sd.command(8, 0x1AA), Response::Short(0x1AA));
        assert!(matches!(sd.command(55, 0), Response::Short(s) if s & 1 << 5 != 0));
        assert_eq!(sd.command(41, 0x5130_0000), Response::Ocr(0xC0FF_8000));
        assert!(matches!(sd.command(2, 0), Response::Long(_)));
        assert!(matches!(sd.command(3, 0), Response::Short(r) if r >> 16 == RCA));
        let Response::Long(csd) = sd.command(9, RCA << 16) else { panic!() };
        assert_eq!(csd[0] >> 30, 1, "CSD version 2");
        let c_size = ((csd[1] & 0x3F) << 16) | (csd[2] >> 16);
        assert_eq!(c_size, 4096 / 1024 - 1);
        sd.command(7, RCA << 16);
        assert!(matches!(sd.command(13, RCA << 16), Response::Short(s) if (s >> 9) & 0xF == 4), "transfer state");
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn each_image_is_a_card_of_its_own() {
        let ((mut one, path_one), (mut two, path_two)) = (card(2049), card(2050));
        initialise(&mut one);
        initialise(&mut two);
        assert_ne!(one.command(10, RCA << 16), two.command(10, RCA << 16));
        let mut again = SdCard::open(&path_one).unwrap();
        initialise(&mut again);
        assert_eq!(one.command(10, RCA << 16), again.command(10, RCA << 16));
        let _ = std::fs::remove_file(path_one);
        let _ = std::fs::remove_file(path_two);
    }

    #[test]
    fn blocks_read_and_written() {
        let (mut sd, path) = card(2048);
        initialise(&mut sd);
        sd.command(18, 0);
        let mut buf = [0u8; BLOCK];
        assert!(sd.read_block(&mut buf));
        assert!(sd.read_block(&mut buf));
        assert_eq!(buf[0], 0xAB);
        sd.command(12, 0);
        sd.command(24, 5);
        assert!(sd.write_block(&[7u8; BLOCK]));
        sd.command(17, 5);
        assert!(sd.read_block(&mut buf));
        assert_eq!(buf[0], 7);
        assert!(!sd.read_block(&mut buf), "a single block only");
        let _ = std::fs::remove_file(path);
    }
}
