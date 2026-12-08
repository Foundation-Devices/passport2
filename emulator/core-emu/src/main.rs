// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! core-emu: the Passport Core, headless. The console of the Passport is the
//! standard output, the log of the emulator the standard error.

use std::os::fd::RawFd;
use std::path::PathBuf;
use std::process::exit;
use std::sync::atomic::Ordering;
use std::sync::mpsc::TryRecvError;
use std::time::{Duration, Instant};

use clap::Parser;

use core_emu::control::Client;
use core_emu::image::{self, Screen};
use core_emu::machine::{self, Machine, Options, PS_PER_MS, PS_PER_S, Stop};
use core_emu::script::{Answer, Session, write_png};

/// Emulate a Passport Core running its bootloader and firmware.
///
/// A new Passport (a new state directory) needs both images; it is then
/// provisioned by its bootloader at its first boot, as in the factory. A
/// Passport keeps its flash, its secure element and its settings in the
/// state directory between runs. A firmware file given again later is
/// installed in place of the one in the flash when it differs.
///
/// Test wallets only: every key of the emulated Passport comes from one 64-bit
/// seed in its state directory. Never send funds to it.
#[derive(Parser)]
#[command(name = "core-emu", version)]
struct Args {
    /// The firmware: the file of a release (its 2 KB header first)
    #[arg(long, env = "CORE_EMU_FIRMWARE", value_name = "FILE")]
    firmware: Option<PathBuf>,
    /// The bootloader: its ELF file, or its binary for the start of the flash
    #[arg(long, env = "CORE_EMU_BOOTLOADER", value_name = "FILE")]
    bootloader: Option<PathBuf>,
    /// The Passport: color (second batch) or mono (Founders Edition). Default: the one of
    /// the firmware, else color
    #[arg(long, env = "CORE_EMU_SCREEN", value_enum)]
    screen: Option<Screen>,
    /// Directory of the Passport [default: ~/.foundation/core-emu/SCREEN]
    #[arg(long, env = "CORE_EMU_STATE", value_name = "DIR")]
    state: Option<PathBuf>,
    /// Delete the Passport of the state directory first (its files only): a new Passport
    #[arg(long)]
    fresh: bool,
    /// The seed of a new Passport: its identity and every random number of the emulator.
    /// Default: from the clock
    #[arg(long, env = "CORE_EMU_SEED")]
    seed: Option<u64>,
    /// A developer's public key for a new Passport (the 88-byte `-pub.bin`, beta-pub.bin for
    /// the betas): its first boot runs firmware signed with that key
    #[arg(long, env = "CORE_EMU_USER_PUBKEY", value_name = "FILE")]
    user_pubkey: Option<PathBuf>,
    /// State of charge of the battery at the start, %
    #[arg(long, env = "CORE_EMU_BATTERY", default_value_t = 80)]
    battery: u8,
    /// A microSD card in the slot: a raw image file of the card (a FAT partition)
    #[arg(long, env = "CORE_EMU_SD", value_name = "IMAGE")]
    sd: Option<PathBuf>,
    /// The picture the camera sees: a PNG file (a QR code)
    #[arg(long, env = "CORE_EMU_CAMERA", value_name = "PNG")]
    camera: Option<PathBuf>,
    /// The descriptor of a connected socket for the control mode (core-launcher)
    #[arg(long, value_name = "FD")]
    control: Option<RawFd>,
    /// Commands to run, from a file (see `script.rs`)
    #[arg(long, value_name = "FILE")]
    script: Option<PathBuf>,
    /// A command to run, after the script
    #[arg(short = 'c', long = "command", value_name = "COMMAND")]
    commands: Vec<String>,
    /// Then run until the console prints TEXT
    #[arg(long, value_name = "TEXT")]
    until: Option<String>,
    /// Then run for this virtual time, seconds
    #[arg(long, value_name = "SECONDS")]
    seconds: Option<f64>,
    /// At the end, write the screen to a PNG file
    #[arg(long, value_name = "FILE")]
    screenshot: Option<PathBuf>,
    /// Run as fast as the host can, not at the pace of a real Passport (the default with
    /// no control socket)
    #[arg(long, env = "CORE_EMU_FAST")]
    fast: bool,
    /// Run every instruction through the reference interpreter: the same run, slower
    #[arg(long, env = "CORE_EMU_REFERENCE")]
    reference: bool,
    /// Print the accesses to the peripherals that have no model
    #[arg(long, env = "CORE_EMU_LOG")]
    log: bool,
    /// With --log, also print every access in this range of addresses: START-END, hexadecimal
    #[arg(long, env = "CORE_EMU_TRACE_RANGE", value_name = "START-END")]
    trace: Option<String>,
}

/// The longest sleep of the control mode, ahead of the host's time.
const PACE_SLEEP: Duration = Duration::from_millis(10);

fn home_state(screen: Screen) -> PathBuf {
    let home = std::env::var_os("HOME").map_or_else(|| PathBuf::from("."), PathBuf::from);
    home.join(".foundation").join("core-emu").join(screen.name())
}

fn fail(message: impl std::fmt::Display) -> ! {
    eprintln!("core-emu: {message}");
    exit(1)
}

fn main() {
    let args = Args::parse();
    let screen = args.screen.unwrap_or_else(|| {
        args.firmware
            .as_ref()
            .and_then(|path| std::fs::read(path).ok())
            .and_then(|bytes| image::firmware_info(&bytes).ok())
            .map_or(Screen::Color, |info| info.screen)
    });
    let state = args.state.clone().unwrap_or_else(|| home_state(screen));
    if args.fresh {
        machine::forget(&state).unwrap_or_else(|e| fail(e));
    }
    eprintln!(
        "core-emu: an emulated Passport, for tests: its keys come from the seed in {}, not from a \
         hardware RNG. Never send funds to its wallets.",
        state.join("seed").display()
    );
    let machine = Machine::new(Options {
        screen,
        state,
        bootloader: args.bootloader.clone(),
        firmware: args.firmware.clone(),
        battery: args.battery,
        reference: args.reference,
        sd: args.sd.clone(),
        camera: args.camera.clone(),
        seed: args.seed,
        user_pubkey: args.user_pubkey.clone(),
    })
    .unwrap_or_else(|e| fail(e));
    let mut session = Session::new(machine, true);
    // a signal ends the run, and the Passport is saved as at any end
    for signal in [signal_hook::consts::SIGINT, signal_hook::consts::SIGTERM, signal_hook::consts::SIGHUP] {
        signal_hook::flag::register(signal, session.interrupted.clone()).unwrap_or_else(|e| fail(e));
    }
    if let Some(range) = &args.trace {
        let parse = |t: &str| u32::from_str_radix(t.trim().trim_start_matches("0x"), 16).ok();
        let (start, end) = range
            .split_once('-')
            .and_then(|(a, b)| Some((parse(a)?, parse(b)?)))
            .unwrap_or_else(|| fail(format!("--trace {range}: START-END, hexadecimal")));
        session.machine.chip.periph().trace = Some((start, end));
    }

    let result = match args.control {
        Some(fd) => control(&mut session, fd, args.log, args.fast),
        None => headless(&mut session, &args),
    };
    if let Err(e) = session.machine.save() {
        eprintln!("core-emu: {e}");
    }
    if let Err(e) = result {
        fail(e);
    }
}

fn print_log(session: &mut Session, log: bool) {
    let lines = session.machine.take_log();
    if log {
        for line in lines {
            eprintln!("core-emu: {line}");
        }
    }
}

fn headless(session: &mut Session, args: &Args) -> Result<(), String> {
    let mut lines = Vec::new();
    if let Some(path) = &args.script {
        let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        lines.extend(text.lines().map(str::to_string));
    }
    lines.extend(args.commands.iter().cloned());
    for line in &lines {
        let answer = session.command(line);
        print_log(session, args.log);
        session.machine.save()?;
        match answer {
            Ok(Answer::Done) => {}
            Ok(Answer::Value(value)) => println!("{value}"),
            Err(e) => return Err(format!("{line}: {e}")),
        }
    }
    if let Some(text) = &args.until {
        session.until(text, 300 * PS_PER_S)?;
    }
    if let Some(seconds) = args.seconds {
        session.run((seconds * PS_PER_S as f64) as u64)?;
    }
    if lines.is_empty() && args.until.is_none() && args.seconds.is_none() {
        // run until the Passport turns itself off: the end of a normal run
        loop {
            let result = session.run(100 * PS_PER_MS);
            print_log(session, args.log);
            if session.machine.stopped == Some(Stop::PoweredOff) {
                break;
            }
            result?;
        }
    }
    print_log(session, args.log);
    if let Some(path) = &args.screenshot {
        write_png(path, &session.machine.frame())?;
    }
    Ok(())
}

/// The control mode: the lines of the client, the frames for it; the machine
/// at the pace of a real Passport.
fn control(session: &mut Session, fd: RawFd, log: bool, fast: bool) -> Result<(), String> {
    let mut client = Client::new(fd)?;
    // virtual time from this host time on: a command (wait, until) runs at the speed of the
    // host, and the pace starts again after it
    let mut pace = (Instant::now(), session.machine.now());
    // the speed over the last second: host time, instructions, virtual time
    let mut measured = (Instant::now(), session.machine.chip.instructions, session.machine.now());
    loop {
        if session.interrupted.load(Ordering::Relaxed) {
            return Err("interrupted".into());
        }
        loop {
            match client.lines.try_recv() {
                Ok(line) if line.trim() == "quit" => return Ok(()),
                Ok(line) if line.trim() == "frames" => client.subscribe(),
                Ok(line) => {
                    match session.command(&line) {
                        Ok(Answer::Done) => client.done(),
                        Ok(Answer::Value(value)) => client.value(&value),
                        Err(e) => client.refuse(&e),
                    }
                    pace = (Instant::now(), session.machine.now());
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => return Ok(()),
            }
        }
        if client.is_gone() {
            return Ok(());
        }
        if session.machine.stopped.is_some() {
            std::thread::sleep(Duration::from_millis(20));
        } else {
            // virtual time does not run ahead of the host's
            let host = u64::try_from(pace.0.elapsed().as_nanos()).unwrap_or(u64::MAX).saturating_mul(1000);
            let ahead = (session.machine.now() - pace.1).saturating_sub(host);
            if !fast && ahead > 5 * PS_PER_MS {
                // a short sleep: the lines of the client are read between two
                std::thread::sleep(Duration::from_nanos(ahead / 1000).min(PACE_SLEEP));
            } else {
                if let Err(e) = session.run(5 * PS_PER_MS) {
                    eprintln!("core-emu: {e}");
                }
                print_log(session, log);
            }
        }
        if client.wants_frame() {
            client.offer(session.machine.frame());
        }
        let host = measured.0.elapsed().as_secs_f64();
        if host >= 1.0 {
            let (instructions, now) = (session.machine.chip.instructions, session.machine.now());
            let mips = (instructions - measured.1) as f64 / host / 1e6;
            let ratio = (now - measured.2) as f64 / PS_PER_S as f64 / host;
            client.stats(mips, ratio);
            measured = (Instant::now(), instructions, now);
        }
    }
}
