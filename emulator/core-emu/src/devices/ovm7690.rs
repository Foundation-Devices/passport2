// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The OVM7690 camera (U29): its registers on SCCB (I2C1 at 0x21), which the
//! firmware sets up and reads back, and its frames on the DCMI. The firmware
//! takes snapshots of 396 x 330 pixels, RGB565 with the high byte first
//! (camera-ovm7690.c); the picture is a PNG file of the computer, scaled to
//! cover the frame, or a grey frame without one.

use std::path::Path;

use super::i2c::{I2cTarget, RegisterPointer};

pub const ADDRESS: u8 = 0x21;
pub const WIDTH: usize = 396;
pub const HEIGHT: usize = 330;
const REG0E: u8 = 0x0E;
const SLEEP: u8 = 1 << 3;

pub struct Ovm7690 {
    registers: [u8; 256],
    pointer: RegisterPointer,
    /// The picture: RGB, `WIDTH` x `HEIGHT`.
    picture: Option<Vec<[u8; 3]>>,
    /// REG0E resets awake, but the firmware wakes the sensor only when it opens the scanner (camera_on).
    pub on: bool,
    pub frames: u64,
}

impl Default for Ovm7690 {
    fn default() -> Self {
        Self::new()
    }
}

impl Ovm7690 {
    pub fn new() -> Self {
        let mut registers = [0; 256];
        // product ID (PIDH, PIDL) and manufacturer ID (MIDH, MIDL)
        registers[0x0A] = 0x76;
        registers[0x0B] = 0x91;
        registers[0x1C] = 0x7F;
        registers[0x1D] = 0xA2;
        Self { registers, pointer: RegisterPointer::default(), picture: None, on: false, frames: 0 }
    }

    /// The picture of the camera: a PNG file, or none for a grey frame.
    pub fn set_picture(&mut self, path: Option<&Path>) -> Result<(), String> {
        self.picture = match path {
            None => None,
            Some(path) => Some(load_png(path)?),
        };
        Ok(())
    }

    /// The level of PWDN, active high: powered down, the sensor sleeps until the firmware wakes it.
    pub fn set_power_down(&mut self, level: bool) {
        if level {
            self.on = false;
        }
    }

    /// A frame as the DCMI gets it: RGB565, the high byte first.
    pub fn frame(&mut self) -> Vec<u8> {
        self.frames += 1;
        let mut bytes = Vec::with_capacity(WIDTH * HEIGHT * 2);
        for i in 0..WIDTH * HEIGHT {
            let [r, g, b] = self.picture.as_ref().map_or([0x80; 3], |p| p[i]);
            let pixel = (u16::from(r >> 3) << 11) | (u16::from(g >> 2) << 5) | u16::from(b >> 3);
            bytes.extend_from_slice(&pixel.to_be_bytes());
        }
        bytes
    }
}

/// A PNG file scaled to cover `WIDTH` x `HEIGHT`, centred.
fn load_png(path: &Path) -> Result<Vec<[u8; 3]>, String> {
    let fail = |e: &dyn std::fmt::Display| format!("{}: {e}", path.display());
    let file = std::fs::File::open(path).map_err(|e| fail(&e))?;
    let mut decoder = png::Decoder::new(std::io::BufReader::new(file));
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder.read_info().map_err(|e| fail(&e))?;
    let mut buffer = vec![0; reader.output_buffer_size().ok_or_else(|| fail(&"too large"))?];
    let info = reader.next_frame(&mut buffer).map_err(|e| fail(&e))?;
    let (width, height) = (info.width as usize, info.height as usize);
    let channels = info.color_type.samples();
    let pixel = |x: usize, y: usize| -> [u8; 3] {
        let at = (y * width + x) * channels;
        match channels {
            1 | 2 => [buffer[at]; 3],
            _ => [buffer[at], buffer[at + 1], buffer[at + 2]],
        }
    };
    let scale = (width as f64 / WIDTH as f64).min(height as f64 / HEIGHT as f64);
    let (left, top) = ((width as f64 - WIDTH as f64 * scale) / 2.0, (height as f64 - HEIGHT as f64 * scale) / 2.0);
    let mut out = Vec::with_capacity(WIDTH * HEIGHT);
    for y in 0..HEIGHT {
        for x in 0..WIDTH {
            let sx = ((left + (x as f64 + 0.5) * scale) as usize).min(width - 1);
            let sy = ((top + (y as f64 + 0.5) * scale) as usize).min(height - 1);
            out.push(pixel(sx, sy));
        }
    }
    Ok(out)
}

impl I2cTarget for Ovm7690 {
    fn start(&mut self, _: u8, read: bool) -> bool {
        self.pointer.start(read);
        true
    }

    fn write(&mut self, byte: u8) -> bool {
        match self.pointer.written() {
            None => self.pointer.address = byte,
            Some(register) => {
                self.registers[usize::from(register)] = byte;
                if register == REG0E {
                    self.on = byte & SLEEP == 0;
                }
            }
        }
        true
    }

    fn read(&mut self) -> u8 {
        self.registers[usize::from(self.pointer.address)]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sccb_registers_and_a_grey_frame() {
        let mut camera = Ovm7690::new();
        camera.start(ADDRESS, false);
        camera.write(0x0A);
        camera.start(ADDRESS, true);
        assert_eq!(camera.read(), 0x76);
        camera.start(ADDRESS, false);
        camera.write(0x6F);
        camera.write(0x9F);
        camera.start(ADDRESS, false);
        camera.write(0x6F);
        camera.start(ADDRESS, true);
        assert_eq!(camera.read(), 0x9F);
        let frame = camera.frame();
        assert_eq!(frame.len(), WIDTH * HEIGHT * 2);
        assert_eq!(&frame[..2], &0x8410u16.to_be_bytes());
    }

    #[test]
    fn on_from_camera_on_to_camera_off() {
        let mut camera = Ovm7690::new();
        assert!(!camera.on, "REG0E is 0 at reset, but the scanner is closed");
        for (value, on) in [(0x00, true), (SLEEP, false)] {
            camera.start(ADDRESS, false);
            camera.write(REG0E);
            camera.write(value);
            assert_eq!(camera.on, on);
        }
        camera.frame();
        assert_eq!(camera.frames, 1);
    }
}
