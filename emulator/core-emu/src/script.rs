// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The commands of a script (`--script`, `-c`) and of the control socket, one
//! per line; a line that starts with `#` is a comment:
//!
//! - `wait SECONDS`: run the machine for that virtual time.
//! - `key NAME down|up`: a key of the keypad (0-9, `*`, `#`, up, down, left,
//!   right, ok, back).
//! - `press NAME...`: press and release keys, 150 ms each.
//! - `until TEXT`: run until the console prints TEXT (5 minutes at most).
//! - `power down|up`: the power button.
//! - `battery PERCENT`: the state of charge.
//! - `sd FILE|off`: a microSD card (its image) in the slot, or none.
//! - `camera FILE|off`: the picture the camera sees (PNG), or grey.
//! - `flash cut COUNT program|erase|any [FRACTION]`: the power goes FRACTION (0.5) of the way
//!   through the COUNT-th next program or erase of the serial flash, which stays part done;
//!   `flash cut off` disarms it.
//! - `flash fault once|always|off`: the next read of the serial flash, or every one, gives its
//!   first byte wrong (each time another value).
//! - `screenshot FILE`: the screen to a PNG file.
//! - `get NAME`: `run-state`, `time`, `pc`, `registers`, `console` (what it printed),
//!   `stats` (instructions, virtual and host seconds, MIPS and ratio to real time since the start),
//!   `camera` (`on` or `off`: the firmware woke the sensor to scan, or put it to sleep; then the
//!   frames the DCMI took since core-emu started), `flash` (the serial flash's programs, erases
//!   and reads since core-emu started, its fastest SCK in MHz, and the commands faster than
//!   its data sheet allows).
//! - `peek ADDRESS`: a word of the memory (not of the peripherals: a read can change them).
//! - `string ADDRESS`: the C string at an address of the memory.

use std::io::Write;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use crate::board::key_names;
use crate::control::Frame;
use crate::devices::w25q64::{Cut, Fault, Kind};
use crate::machine::{Machine, PS_PER_MS, PS_PER_S};

const PRESS: u64 = 150 * PS_PER_MS;
const UNTIL_LIMIT: u64 = 300 * PS_PER_S;
/// The console text kept for `until` and `get console`.
const TRANSCRIPT: usize = 1 << 20;

/// A machine with its console.
pub struct Session {
    pub machine: Machine,
    /// What the console printed (the end of it).
    pub transcript: String,
    /// Where `until` looks from.
    until_from: usize,
    /// The console goes to the standard output too.
    pub echo: bool,
    /// The start of the session, for `get stats`.
    started: (std::time::Instant, u64, u64),
    /// Set by a signal (SIGINT, SIGTERM, SIGHUP): the run stops at its next slice.
    pub interrupted: Arc<AtomicBool>,
}

pub enum Answer {
    Done,
    Value(String),
}

impl Session {
    pub fn new(machine: Machine, echo: bool) -> Self {
        let started = (std::time::Instant::now(), machine.chip.instructions, machine.now());
        let interrupted = Arc::new(AtomicBool::new(false));
        Self { machine, transcript: String::new(), until_from: 0, echo, started, interrupted }
    }

    /// Takes what the console printed.
    pub fn drain_console(&mut self) {
        let bytes = self.machine.board().take_console();
        if bytes.is_empty() {
            return;
        }
        if self.echo {
            let mut out = std::io::stdout().lock();
            let _ = out.write_all(&bytes);
            let _ = out.flush();
        }
        self.transcript.push_str(&String::from_utf8_lossy(&bytes));
        if self.transcript.len() > TRANSCRIPT {
            let cut = self.transcript.len() - TRANSCRIPT / 2;
            let cut = (cut..self.transcript.len()).find(|&i| self.transcript.is_char_boundary(i)).unwrap_or(0);
            self.transcript.drain(..cut);
            self.until_from = self.until_from.saturating_sub(cut);
        }
    }

    /// Runs for `duration` picoseconds, the console drained.
    pub fn run(&mut self, duration: u64) -> Result<(), String> {
        let end = self.machine.now().saturating_add(duration);
        while self.machine.now() < end {
            let slice = (end - self.machine.now()).min(10 * PS_PER_MS);
            let result = self.machine.run_for(slice);
            self.drain_console();
            result.map_err(|stop| stop.to_string())?;
            self.machine.save_now_and_then();
            if self.interrupted.load(Ordering::Relaxed) {
                return Err("interrupted".into());
            }
        }
        Ok(())
    }

    /// Runs until the console prints `text`, within `limit` picoseconds.
    pub fn until(&mut self, text: &str, limit: u64) -> Result<(), String> {
        let end = self.machine.now().saturating_add(limit);
        loop {
            if let Some(at) = self.transcript[self.until_from..].find(text) {
                self.until_from += at + text.len();
                return Ok(());
            }
            if self.machine.now() >= end {
                return Err(format!("the console did not print {text:?} in {} s", limit / PS_PER_S));
            }
            self.run(10 * PS_PER_MS)?;
        }
    }

    fn key(&mut self, name: &str, down: bool) -> Result<(), String> {
        if self.machine.board().key(name, down) {
            Ok(())
        } else {
            Err(format!("no key {name:?}: the keys are {}", key_names().join(" ")))
        }
    }

    /// One command line.
    pub fn command(&mut self, line: &str) -> Result<Answer, String> {
        let line = line.trim();
        // a comment: `#` is also a key, and can be in a text or a path
        let line = if line.starts_with('#') { "" } else { line };
        let words: Vec<&str> = line.split_whitespace().collect();
        let rest = |n: usize| line.splitn(n + 1, char::is_whitespace).nth(n).unwrap_or("").trim();
        match words.as_slice() {
            [] => {}
            ["wait", seconds] => {
                let seconds: f64 = seconds.parse().map_err(|_| format!("wait {seconds}: not a number"))?;
                self.run((seconds * PS_PER_S as f64) as u64)?;
            }
            ["key", name, state @ ("down" | "up")] => self.key(name, *state == "down")?,
            ["press", names @ ..] if !names.is_empty() => {
                for name in names {
                    self.key(name, true)?;
                    self.run(PRESS)?;
                    self.key(name, false)?;
                    self.run(PRESS)?;
                }
            }
            ["until", ..] if !rest(1).is_empty() => {
                let text = rest(1).to_string();
                self.until(&text, UNTIL_LIMIT)?;
            }
            ["power", state @ ("down" | "up")] => self.machine.board().power_button = *state == "down",
            ["battery", percent] => {
                let percent: u8 = percent.parse().ok().filter(|p| *p <= 100).ok_or("battery: 0 to 100")?;
                self.machine.board().set_battery(percent);
            }
            ["sd", "off"] => self.machine.board().insert_sd(None)?,
            ["sd", ..] if !rest(1).is_empty() => {
                let path = std::path::PathBuf::from(rest(1));
                self.machine.board().insert_sd(Some(&path))?;
            }
            ["flash", "cut", "off"] => self.machine.board().flash.arm_cut(None),
            ["flash", "cut", count, kind, fraction @ ..] if fraction.len() <= 1 => {
                let count: u64 = count.parse().ok().filter(|&n| n > 0).ok_or("flash cut: a count from 1")?;
                let kind = match *kind {
                    "program" => Kind::Program,
                    "erase" => Kind::Erase,
                    "any" => Kind::Any,
                    _ => return Err("flash cut: program, erase or any".into()),
                };
                let fraction = match fraction.first() {
                    Some(f) => f
                        .parse()
                        .ok()
                        .filter(|f: &f64| (0.0..=1.0).contains(f))
                        .ok_or("flash cut: a fraction 0 to 1")?,
                    None => 0.5,
                };
                self.machine.board().flash.arm_cut(Some(Cut { kind, count, fraction }));
            }
            ["flash", "fault", mode @ ("once" | "always" | "off")] => {
                self.machine.board().flash.fault = match *mode {
                    "once" => Fault::Once,
                    "always" => Fault::Always,
                    _ => Fault::Off,
                };
            }
            ["camera", "off"] => crate::board::lock(&self.machine.board().camera).set_picture(None)?,
            ["camera", ..] if !rest(1).is_empty() => {
                let path = std::path::PathBuf::from(rest(1));
                let camera = self.machine.board().camera.clone();
                crate::board::lock(&camera).set_picture(Some(&path))?;
            }
            ["screenshot", ..] if !rest(1).is_empty() => {
                write_png(Path::new(rest(1)), &self.machine.frame())?;
            }
            ["get", "run-state"] => {
                let state = match &self.machine.stopped {
                    None => "running".to_string(),
                    Some(stop) => format!("off: {stop}"),
                };
                return Ok(Answer::Value(state));
            }
            ["get", "time"] => return Ok(Answer::Value(format!("{:.6}", self.machine.now() as f64 / PS_PER_S as f64))),
            ["get", "stats"] => {
                let host = self.started.0.elapsed().as_secs_f64();
                let instructions = self.machine.chip.instructions - self.started.1;
                let virtual_s = (self.machine.now() - self.started.2) as f64 / PS_PER_S as f64;
                return Ok(Answer::Value(format!(
                    "{instructions} instructions, {virtual_s:.3} s virtual in {host:.3} s: {:.1} MIPS, {:.3}x real time",
                    instructions as f64 / host / 1e6,
                    virtual_s / host
                )));
            }
            ["get", "camera"] => {
                let camera = self.machine.board().camera.clone();
                let camera = crate::board::lock(&camera);
                return Ok(Answer::Value(format!("{} {}", if camera.on { "on" } else { "off" }, camera.frames)));
            }
            ["get", "flash"] => {
                let board = self.machine.board();
                let f = &board.flash;
                return Ok(Answer::Value(format!(
                    "programs {} erases {} reads {} fastest-mhz {} too-fast {}",
                    f.programs,
                    f.erases,
                    f.reads,
                    f.fastest_hz as f64 / 1e6,
                    f.too_fast
                )));
            }
            ["get", "pc"] => return Ok(Answer::Value(format!("{:#010x}", self.machine.chip.pc()))),
            ["get", "console"] => return Ok(Answer::Value(self.transcript.clone())),
            ["get", "registers"] => {
                let names =
                    ["r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r9", "r10", "r11", "r12", "sp", "lr", "pc"];
                let registers = self.machine.chip.registers();
                let text: Vec<String> = names.iter().zip(registers).map(|(n, v)| format!("{n}={v:#010x}")).collect();
                return Ok(Answer::Value(text.join(" ")));
            }
            ["string", address] => {
                let address = memory_address(address, 256)?;
                let bytes =
                    self.machine.chip.read_bytes(address, 256).ok_or_else(|| format!("{address:#010x}: no memory"))?;
                let end = bytes.iter().position(|&b| b == 0).unwrap_or(bytes.len());
                return Ok(Answer::Value(String::from_utf8_lossy(&bytes[..end]).into_owned()));
            }
            ["peek", address] => {
                let address = memory_address(address, 4)?;
                let word = self.machine.chip.read_u32(address).ok_or_else(|| format!("{address:#010x}: no memory"))?;
                return Ok(Answer::Value(format!("{word:#010x}")));
            }
            _ => return Err(format!("not a command: {line}")),
        }
        Ok(Answer::Done)
    }
}

/// The address of `length` bytes for `peek` and `string`: in the memory, not in the
/// peripherals (0x40000000 to 0x5FFFFFFF) or the registers of the core (from 0xE0000000), where
/// a read can change the state of a device (a FIFO pops).
fn memory_address(text: &str, length: u32) -> Result<u32, String> {
    let address = u32::from_str_radix(text.trim_start_matches("0x"), 16)
        .map_err(|_| format!("{text}: not a hexadecimal address"))?;
    let end = address.checked_add(length).ok_or_else(|| format!("{address:#010x}: no memory"))?;
    if end > 0x4000_0000 && address < 0x6000_0000 || end > 0xE000_0000 {
        return Err(format!("{address:#010x}: a peripheral, not memory"));
    }
    Ok(address)
}

/// Writes `frame` to a PNG file.
pub fn write_png(path: &Path, frame: &Frame) -> Result<(), String> {
    let file = std::fs::File::create(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut encoder = png::Encoder::new(std::io::BufWriter::new(file), frame.width as u32, frame.height as u32);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    let mut writer = encoder.write_header().map_err(|e| format!("{}: {e}", path.display()))?;
    let data: Vec<u8> = frame.pixels.iter().flat_map(|p| p.to_be_bytes()[1..].to_vec()).collect();
    writer.write_image_data(&data).map_err(|e| format!("{}: {e}", path.display()))
}
