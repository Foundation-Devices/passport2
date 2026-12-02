// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! core-launcher: the emulated Passport Core in a window. The emulator is
//! core-emu, in its own process: the launcher gives it one end of a socket
//! (`--control 3`), sends it the keys and gets the frames of the screen. The
//! console of the Passport is the terminal.

mod face;
mod graphics;
mod link;
mod window;

use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Command, exit};

use clap::Parser;
use command_fds::{CommandFdExt, FdMapping};

use face::Face;
use link::Link;
use window::Restart;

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
}

fn fail(message: impl std::fmt::Display) -> ! {
    eprintln!("core-launcher: {message}");
    exit(1)
}

fn file_name(path: &Option<PathBuf>) -> String {
    path.as_ref().and_then(|p| p.file_name()).map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()
}

fn main() {
    let mut args = Args::parse();
    let emu = args.emu.clone().unwrap_or_else(|| {
        std::env::current_exe().ok().and_then(|exe| exe.parent().map(|dir| dir.join("core-emu"))).unwrap_or_default()
    });
    // the nearest of the scales of the panel
    let mut scale = (0..face::SCALES.len())
        .min_by(|&a, &b| (face::SCALES[a] - args.scale).abs().total_cmp(&(face::SCALES[b] - args.scale).abs()))
        .unwrap_or(0);
    loop {
        let (ours, theirs) = UnixStream::pair().unwrap_or_else(|e| fail(e));
        // The command keeps `theirs` open while it lives: it ends right after the spawn, for
        // `ours` to see the end of core-emu.
        let mut child = {
            let mut command = Command::new(&emu);
            let files = [
                ("--firmware", &args.firmware),
                ("--bootloader", &args.bootloader),
                ("--state", &args.state),
                ("--sd", &args.sd),
                ("--camera", &args.camera),
            ];
            for (flag, value) in files {
                if let Some(value) = value {
                    command.arg(flag).arg(value);
                }
            }
            if let Some(screen) = &args.screen {
                command.arg("--screen").arg(screen);
            }
            if args.fresh {
                command.arg("--fresh");
            }
            if let Some(seed) = args.seed {
                command.arg("--seed").arg(seed.to_string());
            }
            command.arg("--battery").arg(args.battery.to_string()).arg("--control").arg("3");
            command.fd_mappings(vec![FdMapping { parent_fd: theirs.into(), child_fd: 3 }]).unwrap_or_else(|e| fail(e));
            command.spawn().unwrap_or_else(|e| fail(format!("{}: {e}", emu.display())))
        };
        let link = Link::new(ours).unwrap_or_else(|e| {
            let _ = child.wait();
            fail(format!("core-emu ended at its start: {e}"))
        });
        let mut face = Face::new(scale, (240, 320));
        face.battery = args.battery;
        face.firmware = file_name(&args.firmware);
        face.bootloader = file_name(&args.bootloader);
        face.sd = file_name(&args.sd);
        face.camera = file_name(&args.camera);
        let restart = window::run(face, link);
        // the end of the link ends core-emu, which saves the Passport
        let status = child.wait();
        match restart {
            Err(e) => fail(e),
            Ok(None) => {
                if let Ok(status) = status
                    && !status.success()
                {
                    exit(status.code().unwrap_or(1));
                }
                return;
            }
            Ok(Some(restart)) => {
                args.fresh = false;
                match restart {
                    Restart::Firmware(path) => args.firmware = Some(path),
                    Restart::Bootloader(path) => args.bootloader = Some(path),
                    Restart::NewPassport => args.fresh = true,
                }
                scale = scale.min(face::SCALES.len() - 1);
            }
        }
    }
}
