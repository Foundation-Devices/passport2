// SPDX-FileCopyrightText: 2023 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

#![cfg_attr(target_arch = "arm", no_std)]
#![allow(non_camel_case_types)]

#[cfg(target_arch = "arm")]
use cortex_m as _;

pub mod firmware;
pub mod flash;
pub mod secp256k1;
pub mod ur;

/// cbindgen:ignore
#[cfg(all(target_os = "none", target_arch = "arm"))]
mod rand;
/// cbindgen:ignore
#[cfg(target_os = "none")]
mod stdout;

#[cfg(target_os = "none")]
extern "C" {
    /// Set by `pyb.fault_debug()`. Fault and fatal paths write to the console only while
    /// it's on.
    static pyb_hard_fault_debug: core::ffi::c_int;
}

#[cfg(target_os = "none")]
#[panic_handler]
fn panic_handler(info: &core::panic::PanicInfo) -> ! {
    use core::fmt::Write;

    // Writing to the console can block for good, so only when debugging.
    // SAFETY: a plain int, which only pyb.fault_debug() writes.
    if unsafe { pyb_hard_fault_debug } != 0 {
        let mut stdout = stdout::Stdout;
        writeln!(stdout, "{}", info).ok();
    }

    // Looping here would freeze Passport until the battery is pulled.
    cortex_m::peripheral::SCB::sys_reset()
}
