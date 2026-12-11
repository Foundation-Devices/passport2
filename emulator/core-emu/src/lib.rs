// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The Passport Core emulator: the STM32H753 of stm32h7-rax with the devices
//! of the board, running the unmodified bootloader and firmware.

pub mod board;
pub mod control;
pub mod devices;
pub mod file;
pub mod image;
pub mod machine;
pub mod script;
