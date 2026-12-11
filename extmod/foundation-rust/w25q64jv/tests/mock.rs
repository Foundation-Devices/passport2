// Mock tests for Winbond W25Q64JV SPI flash.
//
// SPDX-FileCopyrightText: © 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

use embedded_hal_mock::eh1::spi;
use w25q64jv::{command, Status1, W25Q64JV};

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
    let mut flash = W25Q64JV::new(&mut spi);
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
    let mut flash = W25Q64JV::new(&mut spi);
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
