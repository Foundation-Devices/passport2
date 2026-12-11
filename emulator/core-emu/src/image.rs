// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The images of the internal flash: the bootloader at the start of the
//! flash, and the firmware after it, its 2 KB header first (the file of a
//! release, as `cosign` writes it). An image is an ELF file (its loadable
//! segments) or a raw binary file.
//!
//! The layout is the one of `ports/stm32/boards/Passport/bootloader/constants.mk`:
//! the bootloader area ends with the 256 bytes of the ROM secrets (NVROM), and
//! the firmware header follows, at 0x08020000 (mono) or 0x08040000 (color).

use std::ops::Range;

use goblin::elf::{Elf, program_header::PT_LOAD};

pub const FLASH_BASE: u32 = 0x0800_0000;
pub const FLASH_SIZE: usize = 2 << 20;
/// The end of the firmware area (`FW_END` of fwheader.h).
pub const FW_END: u32 = 0x081E_0000;
/// The sector after the firmware, where the mono bootloader takes the supply-chain
/// key from at its first boot (`USER_SETTINGS_FLASH_ADDR` of passport-firmware).
pub const USER_SETTINGS: u32 = FW_END;
pub const FW_HEADER_SIZE: usize = 2048;
pub const NVROM_SIZE: usize = 0x100;
const MAGIC_MONO: u32 = 0x5041_5353;
const MAGIC_COLOR: u32 = 0x5353_4150;

/// The two hardware variants, each with its own bootloader and firmware.
#[derive(Clone, Copy, Debug, PartialEq, Eq, clap::ValueEnum)]
pub enum Screen {
    /// The Founders Edition: Sharp memory LCD, 230 x 303, black and white
    Mono,
    /// The second batch: ST7789 LCD, 240 x 320, 16-bit color
    Color,
}

impl Screen {
    /// The size of the bootloader area, the NVROM included.
    pub fn bootloader_area(self) -> u32 {
        match self {
            Screen::Mono => 0x2_0000,
            Screen::Color => 0x4_0000,
        }
    }

    pub fn nvrom_base(self) -> u32 {
        FLASH_BASE + self.bootloader_area() - NVROM_SIZE as u32
    }

    pub fn firmware_header_base(self) -> u32 {
        FLASH_BASE + self.bootloader_area()
    }

    pub fn name(self) -> &'static str {
        match self {
            Screen::Mono => "mono",
            Screen::Color => "color",
        }
    }
}

/// What the header of a firmware file says.
#[derive(Debug, Clone)]
pub struct FirmwareInfo {
    pub screen: Screen,
    pub timestamp: u32,
    pub date: String,
    pub version: String,
    /// The bytes after the header.
    pub length: u32,
}

fn c_string(bytes: &[u8]) -> String {
    let end = bytes.iter().position(|&b| b == 0).unwrap_or(bytes.len());
    String::from_utf8_lossy(&bytes[..end]).into_owned()
}

/// The header of a firmware file (`passport_firmware_header_t`), or why it
/// is not one.
pub fn firmware_info(file: &[u8]) -> Result<FirmwareInfo, String> {
    if file.len() < FW_HEADER_SIZE {
        return Err(format!("{} bytes: shorter than the firmware header", file.len()));
    }
    let word = |o: usize| u32::from_le_bytes(file[o..o + 4].try_into().unwrap());
    let screen = match word(0) {
        MAGIC_MONO => Screen::Mono,
        MAGIC_COLOR => Screen::Color,
        magic => return Err(format!("magic {magic:#010x}: not a Passport firmware header")),
    };
    Ok(FirmwareInfo {
        screen,
        timestamp: word(4),
        date: c_string(&file[8..22]),
        version: c_string(&file[22..30]),
        length: word(30),
    })
}

/// An image to put in the flash.
pub enum Image {
    /// The loadable segments of an ELF file, at their physical addresses.
    Elf(Vec<u8>),
    /// A raw binary file, at an address.
    Raw { address: u32, bytes: Vec<u8> },
}

impl Image {
    /// A file: an ELF file, else a raw binary file for `address`.
    pub fn from_file(bytes: Vec<u8>, address: u32) -> Self {
        if bytes.starts_with(b"\x7fELF") { Image::Elf(bytes) } else { Image::Raw { address, bytes } }
    }

    /// The (address, bytes) pieces of the image.
    pub fn segments(&self) -> Result<Vec<(u32, &[u8])>, String> {
        match self {
            Image::Raw { address, bytes } => Ok(vec![(*address, bytes.as_slice())]),
            Image::Elf(file) => {
                let elf = Elf::parse(file).map_err(|e| format!("ELF: {e}"))?;
                let mut segments = Vec::new();
                for ph in elf.program_headers.iter().filter(|ph| ph.p_type == PT_LOAD && ph.p_filesz > 0) {
                    let bytes = usize::try_from(ph.p_offset)
                        .ok()
                        .zip(usize::try_from(ph.p_filesz).ok())
                        .and_then(|(start, size)| file.get(start..start.checked_add(size)?))
                        .ok_or("ELF: a segment beyond the end of the file")?;
                    let address = u32::try_from(ph.p_paddr)
                        .map_err(|_| format!("ELF: a segment at {:#x}, beyond 32 bits", ph.p_paddr))?;
                    segments.push((address, bytes));
                }
                Ok(segments)
            }
        }
    }
}

/// Writes the pieces of `image` into `flash` (the internal flash, from
/// [`FLASH_BASE`]). Each piece must fall in `area` (offsets in the flash): a
/// bootloader must not write over the ROM secrets that follow it, a firmware
/// over the settings.
pub fn place(flash: &mut [u8], area: Range<usize>, image: &Image) -> Result<(), String> {
    let area = area.start..area.end.min(flash.len());
    for (address, bytes) in image.segments()? {
        let range = address
            .checked_sub(FLASH_BASE)
            .and_then(|offset| usize::try_from(offset).ok())
            .and_then(|offset| Some(offset..offset.checked_add(bytes.len())?))
            .filter(|range| area.start <= range.start && range.end <= area.end)
            .ok_or_else(|| {
                format!(
                    "{} bytes at {address:#010x}: outside {:#010x}..{:#010x}",
                    bytes.len(),
                    FLASH_BASE as usize + area.start,
                    FLASH_BASE as usize + area.end
                )
            })?;
        flash[range].copy_from_slice(bytes);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn header(magic: u32, version: &str) -> Vec<u8> {
        let mut h = vec![0u8; FW_HEADER_SIZE + 16];
        h[0..4].copy_from_slice(&magic.to_le_bytes());
        h[4..8].copy_from_slice(&1_700_000_000u32.to_le_bytes());
        h[8..8 + 13].copy_from_slice(b"Jan. 01, 2026");
        h[22..22 + version.len()].copy_from_slice(version.as_bytes());
        h[30..34].copy_from_slice(&16u32.to_le_bytes());
        h
    }

    #[test]
    fn the_magic_gives_the_screen() {
        let info = firmware_info(&header(MAGIC_COLOR, "2.4.0")).unwrap();
        assert_eq!(info.screen, Screen::Color);
        assert_eq!(info.version, "2.4.0");
        assert_eq!(info.date, "Jan. 01, 2026");
        assert_eq!(info.length, 16);
        assert_eq!(firmware_info(&header(MAGIC_MONO, "2.4.0")).unwrap().screen, Screen::Mono);
        assert!(firmware_info(&header(0x1234, "x")).is_err());
    }

    #[test]
    fn the_layout_follows_constants_mk() {
        assert_eq!(Screen::Mono.nvrom_base(), 0x0801_FF00);
        assert_eq!(Screen::Mono.firmware_header_base(), 0x0802_0000);
        assert_eq!(Screen::Color.nvrom_base(), 0x0803_FF00);
        assert_eq!(Screen::Color.firmware_header_base(), 0x0804_0000);
    }

    #[test]
    fn a_raw_image_lands_at_its_address() {
        let mut flash = vec![0xFF; FLASH_SIZE];
        let firmware = 0x4_0000..0x1E_0000;
        place(&mut flash, firmware.clone(), &Image::from_file(vec![1, 2, 3], 0x0804_0000)).unwrap();
        assert_eq!(&flash[0x4_0000..0x4_0003], &[1, 2, 3]);
        assert!(place(&mut flash, firmware.clone(), &Image::from_file(vec![1], 0x2000_0000)).is_err());
        // a firmware too long for its area does not reach the settings
        assert!(place(&mut flash, firmware, &Image::from_file(vec![0; 0x1A_0001], 0x0804_0000)).is_err());
        assert_eq!(flash[0x1E_0000], 0xFF);
        // a bootloader with its ROM secrets added
        let bootloader = 0..0x3_FF00;
        assert!(place(&mut flash, bootloader, &Image::from_file(vec![0; 0x4_0000], FLASH_BASE)).is_err());
    }
}
