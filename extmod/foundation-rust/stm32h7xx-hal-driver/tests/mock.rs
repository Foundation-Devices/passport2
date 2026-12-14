// Mock tests for the SPI driver. The HAL functions it calls are defined here,
// and log the chip select and the size of each transfer.
//
// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

use cmsis_device_h7_sys::GPIO_TypeDef;
use core::{cell::RefCell, ptr};
use embedded_hal::spi::{Operation, SpiDevice as _};
use stm32h7xx_hal_driver::{gpio::OutputPin, sys, Error, Spi, SpiDevice};
use sys::{
    GPIO_InitTypeDef, GPIO_PinState, HAL_StatusTypeDef, SPI_HandleTypeDef,
};

#[derive(Debug, PartialEq)]
enum Call {
    CsLow,
    CsHigh,
    Transmit(u16),
    Receive(u16),
}

use Call::*;

thread_local! {
    static CALLS: RefCell<Vec<Call>> = const { RefCell::new(Vec::new()) };
    static RECEIVED: RefCell<usize> = const { RefCell::new(0) };
}

fn log(call: Call) {
    CALLS.with(|calls| calls.borrow_mut().push(call));
}

fn calls() -> Vec<Call> {
    CALLS.with(|calls| calls.take())
}

/// The byte the mock receives at `index` of a read.
fn pattern(index: usize) -> u8 {
    (index % 251) as u8
}

#[no_mangle]
extern "C" fn HAL_GetTick() -> u32 {
    0
}

#[no_mangle]
extern "C" fn HAL_GPIO_Init(_: *mut GPIO_TypeDef, _: *mut GPIO_InitTypeDef) {}

#[no_mangle]
extern "C" fn HAL_GPIO_WritePin(
    _: *mut GPIO_TypeDef,
    _: u16,
    state: GPIO_PinState::Type,
) {
    log(if state == GPIO_PinState::GPIO_PIN_RESET {
        CsLow
    } else {
        CsHigh
    });
}

#[no_mangle]
extern "C" fn HAL_SPI_Init(
    _: *mut SPI_HandleTypeDef,
) -> HAL_StatusTypeDef::Type {
    HAL_StatusTypeDef::HAL_OK
}

#[no_mangle]
extern "C" fn HAL_SPI_Transmit(
    _: *mut SPI_HandleTypeDef,
    _: *mut u8,
    size: u16,
    _: u32,
) -> HAL_StatusTypeDef::Type {
    log(Transmit(size));
    HAL_StatusTypeDef::HAL_OK
}

#[no_mangle]
unsafe extern "C" fn HAL_SPI_Receive(
    _: *mut SPI_HandleTypeDef,
    data: *mut u8,
    size: u16,
    _: u32,
) -> HAL_StatusTypeDef::Type {
    log(Receive(size));
    let start = RECEIVED
        .with(|received| received.replace_with(|r| *r + usize::from(size)));
    for i in 0..usize::from(size) {
        *data.add(i) = pattern(start + i);
    }
    HAL_StatusTypeDef::HAL_OK
}

fn device() -> SpiDevice {
    // SAFETY: The mocks above never touch the peripherals.
    let (spi, cs) = unsafe {
        (
            Spi::new(ptr::null_mut(), core::mem::zeroed()).unwrap(),
            OutputPin::new(ptr::null_mut(), sys::GPIO_PIN_11),
        )
    };
    calls();
    RECEIVED.with(|received| received.replace(0));
    SpiDevice::new(spi, cs)
}

#[test]
fn long_reads_are_split_under_one_chip_select() {
    for (len, receives) in [
        (65_535, vec![65_535]),
        (65_536, vec![65_535, 1]),
        (140_000, vec![65_535, 65_535, 8_930]),
    ] {
        let mut device = device();
        let mut buf = vec![0; len];
        device
            .transaction(&mut [
                Operation::Write(&[0x0B, 0, 0, 0, 0]),
                Operation::Read(&mut buf),
            ])
            .unwrap();

        let mut expected = vec![CsLow, Transmit(5)];
        expected.extend(receives.into_iter().map(Receive));
        expected.push(CsHigh);
        assert_eq!(calls(), expected);
        assert!(buf.iter().enumerate().all(|(i, &b)| b == pattern(i)));
    }
}

#[test]
fn long_writes_are_split_under_one_chip_select() {
    let mut device = device();
    device
        .transaction(&mut [Operation::Write(&vec![0; 65_536])])
        .unwrap();

    assert_eq!(calls(), [CsLow, Transmit(65_535), Transmit(1), CsHigh]);
}

#[test]
fn transfers_are_refused() {
    let mut device = device();
    let mut read = [0; 4];
    let mut words = [1, 2, 3, 4];
    assert!(matches!(
        device
            .transaction(&mut [Operation::Transfer(&mut read, &[5, 6, 7, 8])]),
        Err(Error::Unsupported)
    ));
    assert!(matches!(
        device.transaction(&mut [Operation::TransferInPlace(&mut words)]),
        Err(Error::Unsupported)
    ));

    assert_eq!(read, [0; 4]);
    assert_eq!(words, [1, 2, 3, 4]);
    assert_eq!(calls(), [CsLow, CsHigh, CsLow, CsHigh]);
}
