// Mock tests for Winbond W25Q64JV SPI flash.
//
// SPDX-FileCopyrightText: © 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

use core::cell::Cell;
use embedded_hal_mock::eh1::spi;
use embedded_storage::nor_flash::{NorFlash, ReadNorFlash};
use w25q64jv::{command, Error, Status1, W25Q64JV};

thread_local! {
    static NOW_MS: Cell<u32> = const { Cell::new(0) };
    static STEP_MS: Cell<u32> = const { Cell::new(0) };
}

/// Each call moves the time on by `STEP_MS`.
fn clock() -> u32 {
    let now = NOW_MS.get();
    NOW_MS.set(now.wrapping_add(STEP_MS.get()));
    now
}

#[test]
fn test_read_status_1() {
    let status1 = Status1::all();
    let expectations = [
        spi::Transaction::transaction_start(),
        spi::Transaction::write(command::READ_STATUS_REGISTER_1),
        spi::Transaction::read(status1.bits()),
        spi::Transaction::transaction_end(),
    ];

    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);
    assert_eq!(flash.read_status_1().unwrap(), status1);

    spi.done();
}

fn transaction(
    operations: Vec<spi::Transaction<u8>>,
) -> Vec<spi::Transaction<u8>> {
    let mut all = vec![spi::Transaction::transaction_start()];
    all.extend(operations);
    all.push(spi::Transaction::transaction_end());
    all
}

fn status(status1: Status1) -> Vec<spi::Transaction<u8>> {
    transaction(vec![
        spi::Transaction::write(command::READ_STATUS_REGISTER_1),
        spi::Transaction::read(status1.bits()),
    ])
}

fn fast_read(data: &[u8]) -> Vec<spi::Transaction<u8>> {
    transaction(vec![
        spi::Transaction::write_vec(vec![command::FAST_READ, 0, 1, 0, 0]),
        spi::Transaction::read_vec(data.to_vec()),
    ])
}

#[test]
fn status_is_read_only_while_a_program_or_erase_may_run() {
    let expectations = [
        // An erase from before a reset may still be running.
        status(Status1::empty()),
        fast_read(&[1, 2]),
        fast_read(&[1, 2]),
        transaction(vec![spi::Transaction::write(command::WRITE_ENABLE)]),
        transaction(vec![
            spi::Transaction::write_vec(vec![command::PAGE_PROGRAM, 0, 1, 0]),
            spi::Transaction::write_vec(vec![3, 4]),
        ]),
        status(Status1::BUSY | Status1::WEL),
        status(Status1::empty()),
        fast_read(&[3, 4]),
        fast_read(&[3, 4]),
    ]
    .concat();

    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);
    let mut buf = [0; 2];
    flash.fast_read(0x100, &mut buf).unwrap();
    flash.fast_read(0x100, &mut buf).unwrap();
    assert!(!flash.is_busy().unwrap());
    flash.page_program(0x100, &[3, 4]).unwrap();
    flash.fast_read(0x100, &mut buf).unwrap();
    assert_eq!(buf, [3, 4]);
    flash.fast_read(0x100, &mut buf).unwrap();

    spi.done();
}

#[test]
fn a_stuck_erase_times_out() {
    // The tick wraps during the erase.
    NOW_MS.set(u32::MAX - 400);
    STEP_MS.set(300);

    let expectations = [
        status(Status1::empty()),
        transaction(vec![spi::Transaction::write(command::WRITE_ENABLE)]),
        transaction(vec![spi::Transaction::write_vec(vec![
            command::SECTOR_ERASE,
            0,
            0x10,
            0,
        ])]),
        status(Status1::BUSY | Status1::WEL),
        status(Status1::BUSY | Status1::WEL),
        status(Status1::BUSY | Status1::WEL),
        status(Status1::empty()),
    ]
    .concat();

    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);
    flash.sector_erase(0x1000).unwrap();
    assert!(matches!(flash.flush(), Err(Error::Timeout)));
    assert!(!flash.is_busy().unwrap());

    spi.done();
}

fn write_enable() -> Vec<spi::Transaction<u8>> {
    transaction(vec![spi::Transaction::write(command::WRITE_ENABLE)])
}

fn at(command: u8, offset: u32) -> spi::Transaction<u8> {
    let [_, a, b, c] = offset.to_be_bytes();
    spi::Transaction::write_vec(vec![command, a, b, c])
}

#[test]
fn erase_uses_blocks_where_they_fit_and_sectors_elsewhere() {
    let expectations = [
        status(Status1::empty()),
        write_enable(),
        transaction(vec![at(command::SECTOR_ERASE, 0xF000)]),
        status(Status1::empty()),
        write_enable(),
        transaction(vec![at(command::BLOCK_ERASE_64KIB, 0x1_0000)]),
        status(Status1::empty()),
        write_enable(),
        transaction(vec![at(command::SECTOR_ERASE, 0x2_0000)]),
    ]
    .concat();

    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);
    flash.erase(0xF000, 0x2_1000).unwrap();

    spi.done();
}

#[test]
fn writes_are_split_at_the_end_of_a_page() {
    let data: Vec<u8> = (0..32).collect();
    let expectations = [
        status(Status1::empty()),
        write_enable(),
        transaction(vec![
            at(command::PAGE_PROGRAM, 0x1F0),
            spi::Transaction::write_vec(data[..16].to_vec()),
        ]),
        status(Status1::empty()),
        write_enable(),
        transaction(vec![
            at(command::PAGE_PROGRAM, 0x200),
            spi::Transaction::write_vec(data[16..].to_vec()),
        ]),
    ]
    .concat();

    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);
    flash.write(0x1F0, &data).unwrap();

    spi.done();
}

#[test]
fn unaligned_and_out_of_range_requests_are_refused() {
    let expectations: [spi::Transaction<u8>; 0] = [];
    let mut spi = spi::Mock::new(&expectations);
    let mut flash = W25Q64JV::new(&mut spi, clock);

    assert!(matches!(
        flash.erase(0x1001, 0x2000),
        Err(Error::NotAligned)
    ));
    assert!(matches!(
        flash.erase(0x2000, 0x1000),
        Err(Error::OutOfBounds)
    ));
    assert!(matches!(flash.erase(0, 0x80_1000), Err(Error::OutOfBounds)));
    assert!(matches!(
        flash.write(0x7F_FFFF, &[0, 0]),
        Err(Error::OutOfBounds)
    ));
    assert!(matches!(
        flash.read(0x80_0000, &mut [0]),
        Err(Error::OutOfBounds)
    ));

    spi.done();
}
