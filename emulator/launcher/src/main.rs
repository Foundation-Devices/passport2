// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! core-launcher: the emulated Passport Core in a window. The emulator is
//! core-emu, in its own process: the launcher gives it one end of a socket
//! (`--control 3`), sends it the keys and gets the frames of the screen. The
//! console of the Passport is the terminal.

mod emu;
mod face;
mod graphics;
mod link;
mod listen;
mod window;

use std::cell::RefCell;
use std::path::PathBuf;
use std::process::exit;
use std::rc::Rc;

use clap::Parser;

use emu::{Emu, file_name};
use face::Face;

/// Start the emulated Passport Core in a window.
///
/// The keys of the computer are the keys of the Passport: the digits, * and #, the arrows,
/// Enter (OK) and Escape or Backspace (×). P is the power button and S writes the screen to
/// core-N.png. Every option is also an environment variable and a control of the window.
#[derive(Parser)]
#[command(name = "core-launcher", version)]
struct Args {
    /// The firmware: the file of a release
    #[arg(long, env = "CORE_EMU_FIRMWARE", value_name = "FILE")]
    firmware: Option<PathBuf>,
    /// The bootloader: its ELF file or its binary
    #[arg(long, env = "CORE_EMU_BOOTLOADER", value_name = "FILE")]
    bootloader: Option<PathBuf>,
    /// The Passport: color or mono. Default: the one of the firmware
    #[arg(long, env = "CORE_EMU_SCREEN", value_name = "SCREEN")]
    screen: Option<String>,
    /// Directory of the Passport [default: ~/.foundation/core-emu/SCREEN]
    #[arg(long, env = "CORE_EMU_STATE", value_name = "DIR")]
    state: Option<PathBuf>,
    /// Delete the Passport of the state directory first (its files only): a new Passport
    #[arg(long)]
    fresh: bool,
    /// The seed of a new Passport, for the same Passport each time. Default: from the clock
    #[arg(long, env = "CORE_EMU_SEED")]
    seed: Option<u64>,
    /// A developer's public key for a new Passport (`-pub.bin`): its first boot runs firmware
    /// signed with that key
    #[arg(long, env = "CORE_EMU_USER_PUBKEY", value_name = "FILE")]
    user_pubkey: Option<PathBuf>,
    /// State of charge of the battery at the start, %
    #[arg(long, env = "CORE_EMU_BATTERY", default_value_t = 80)]
    battery: u8,
    /// A microSD card in the slot: a raw image file of the card
    #[arg(long, env = "CORE_EMU_SD", value_name = "IMAGE")]
    sd: Option<PathBuf>,
    /// The picture the camera sees: a PNG file (a QR code)
    #[arg(long, env = "CORE_EMU_CAMERA", value_name = "PNG")]
    camera: Option<PathBuf>,
    /// The largest scale of the Passport: 1, 1.5 or 2 (it shrinks to fit a smaller window)
    #[arg(long, env = "CORE_EMU_SCALE", default_value_t = 1.0)]
    scale: f32,
    /// The emulator, core-emu [default: core-emu beside this program]
    #[arg(long, env = "CORE_EMU", value_name = "FILE")]
    emu: Option<PathBuf>,
    /// A Unix socket for a client: its command lines go to core-emu as the ones of the window
    #[arg(long, env = "CORE_EMU_LISTEN", value_name = "SOCKET")]
    listen: Option<PathBuf>,
}

fn fail(message: impl std::fmt::Display) -> ! {
    eprintln!("core-launcher: {message}");
    exit(1)
}

fn main() {
    let args = Args::parse();
    let program = args.emu.clone().unwrap_or_else(|| {
        std::env::current_exe().ok().and_then(|exe| exe.parent().map(|dir| dir.join("core-emu"))).unwrap_or_default()
    });
    // the nearest of the scales of the panel
    let scale = (0..face::SCALES.len())
        .min_by(|&a, &b| (face::SCALES[a] - args.scale).abs().total_cmp(&(face::SCALES[b] - args.scale).abs()))
        .unwrap_or(0);
    let mut emu = Emu {
        program,
        firmware: args.firmware,
        bootloader: args.bootloader,
        screen: args.screen,
        state: args.state,
        fresh: args.fresh,
        seed: args.seed,
        user_pubkey: args.user_pubkey,
        battery: args.battery,
        sd: args.sd,
        camera: args.camera,
    };
    let listener = args.listen.as_deref().map(listen::bind).transpose().unwrap_or_else(|e| fail(e));
    let (child, link) = emu.start().unwrap_or_else(|e| fail(e));
    let mut face = Face::new(scale, (240, 320));
    face.battery = emu.battery;
    face.firmware = file_name(&emu.firmware);
    face.bootloader = file_name(&emu.bootloader);
    face.sd = file_name(&emu.sd);
    face.camera = file_name(&emu.camera);
    let child = Rc::new(RefCell::new(child));
    let shown = window::run(face, emu, child.clone(), link, listener);
    if let Some(path) = &args.listen {
        std::fs::remove_file(path).ok();
    }
    // the end of the link ends core-emu, which saves the Passport
    let status = child.borrow_mut().wait();
    if let Err(e) = shown {
        fail(e);
    }
    if let Ok(status) = status
        && !status.success()
    {
        exit(status.code().unwrap_or(1));
    }
}
