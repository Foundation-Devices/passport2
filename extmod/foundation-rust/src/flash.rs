// SPDX-FileCopyrightText: 2024 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

use core::{
    cell::{RefCell, RefMut},
    mem::MaybeUninit,
    ptr::{addr_of, addr_of_mut},
    slice,
};
use embedded_storage::nor_flash::{NorFlash, ReadNorFlash};
use embedded_storage_redundant::RedundantRead;

#[cfg(all(target_os = "none", target_arch = "arm"))]
type Flash =
    RedundantRead<w25q64jv::W25Q64JV<stm32h7xx_hal_driver::SpiDevice>, 1024, 3>;

// Technically RedundantRead is not needed in the simulator, but to test this
// piece of code that is used on device is kept here.
#[cfg(not(target_arch = "arm"))]
type Flash = RedundantRead<embedded_storage_fs::File<1, 1, 4096>, 1024, 3>;

// The flash storage device.
//
// This assumes the code is single threaded and this is not used during
// interrupts.
//
// If we reach that point in the future, I'd recommend a Mutex.
//
// Left uninitialised so that it is in .bss, not copied from the firmware image.
/// cbindgen:ignore
static mut FLASH: MaybeUninit<RefCell<Flash>> = MaybeUninit::uninit();
static mut FLASH_OPEN: bool = false;

fn flash() -> RefMut<'static, Flash> {
    unsafe {
        if !FLASH_OPEN {
            (*addr_of_mut!(FLASH)).write(RefCell::new(open()));
            FLASH_OPEN = true;
        }

        (*addr_of!(FLASH)).assume_init_ref().borrow_mut()
    }
}

#[cfg(all(target_os = "none", target_arch = "arm"))]
fn open() -> Flash {
    use cmsis_device_h7_sys::{GPIOE, SPI4};
    use stm32h7xx_hal_driver::{gpio, rcc, sys, Spi, SpiDevice};
    use w25q64jv::W25Q64JV;

    unsafe {
        rcc::gpioe_clk_enable();
        rcc::spi4_clk_enable();
    }

    let cs = unsafe { gpio::OutputPin::new(GPIOE, sys::GPIO_PIN_11) };

    unsafe {
        let mut init = sys::GPIO_InitTypeDef {
            Pin: u32::from(
                sys::GPIO_PIN_12 | sys::GPIO_PIN_13 | sys::GPIO_PIN_14,
            ),
            Mode: sys::GPIO_MODE_AF_PP,
            Pull: sys::GPIO_PULLDOWN,
            Speed: sys::GPIO_SPEED_FREQ_HIGH,
            Alternate: u32::from(sys::GPIO_AF5_SPI4),
        };

        sys::HAL_GPIO_Init(GPIOE, (&mut init) as *mut sys::GPIO_InitTypeDef)
    }

    let init = sys::SPI_InitTypeDef {
        Mode: sys::SPI_MODE_MASTER,
        Direction: sys::SPI_DIRECTION_2LINES,
        DataSize: sys::SPI_DATASIZE_8BIT,
        CLKPolarity: sys::SPI_POLARITY_LOW,
        CLKPhase: sys::SPI_PHASE_1EDGE,
        NSS: sys::SPI_NSS_SOFT,
        // NOTE: See ports/stm32/boards/Passport/frequency.c for the clock
        // value of SPI4-5, it uses the PCLK2 clock, and it currently is
        // 120 MHz, so divided by 16 provides a clock of 7.5 MHz.
        BaudRatePrescaler: sys::SPI_BAUDRATEPRESCALER_16,
        FirstBit: sys::SPI_FIRSTBIT_MSB,
        TIMode: sys::SPI_TIMODE_DISABLE,
        CRCCalculation: sys::SPI_CRCCALCULATION_DISABLE,
        CRCPolynomial: 0,
        CRCLength: 0,
        NSSPMode: 0,
        NSSPolarity: 0,
        FifoThreshold: 0,
        TxCRCInitializationPattern: 0,
        RxCRCInitializationPattern: 0,
        MasterSSIdleness: 0,
        MasterInterDataIdleness: 0,
        MasterReceiverAutoSusp: 0,
        MasterKeepIOState: 0,
        IOSwap: 0,
    };

    // SAFETY:
    //
    // The stm32h7xx_hal_driver crate does not guarantee that any other
    // place in the entire codebase won't initialize the same peripheral
    // twice, so it is up to us to keep that in mind.
    //
    // NOTE:
    //
    // We panic here since this shouldn't fail, if it fails it is a
    // logic error. There's no way to recover from this anyway as the
    // flash is required.
    let spi4 = unsafe {
        Spi::new(SPI4, init)
            .unwrap_or_else(|_| panic!("failed SPI4 (flash) initialization"))
    };

    let spi_device = SpiDevice::new(spi4, cs);
    RedundantRead::new(
        W25Q64JV::new(spi_device, stm32h7xx_hal_driver::get_tick),
        9,
    )
}

#[cfg(not(target_arch = "arm"))]
fn open() -> Flash {
    use embedded_storage_fs::File;

    // Unit tests get a flash of their own, which their fixture deletes.
    let path = if std::env::args().any(|arg| arg == "--unit-test") {
        "test_spi_flash.bin"
    } else {
        "spi_flash.bin"
    };

    // NOTE: It is fine to panic here as this code is for the simulator.
    //
    // The capacity is 8 MiB as in the hardware.
    let file = File::open(path, 8 * 1024 * 1024)
        .expect("Could not open SPI flash file");
    RedundantRead::new(file, 3)
}

const CAPACITY: u32 = 8 * 1024 * 1024;
const PAGE_SIZE: u32 = 256;
const SECTOR_SIZE: u32 = 4 * 1024;
const BLOCK_SIZE: u32 = 64 * 1024;

fn on_chip(offset: u32, len: usize) -> bool {
    u32::try_from(len)
        .ok()
        .and_then(|len| offset.checked_add(len))
        .is_some_and(|end| end <= CAPACITY)
}

/// Read from the flash storage.
///
/// # Safety
///
/// `data` must point to `len` bytes that can be written.
#[export_name = "foundation_flash_read"]
pub unsafe extern "C" fn read(offset: u32, data: *mut u8, len: usize) -> bool {
    if !on_chip(offset, len) {
        return false;
    }

    let mut flash = flash();
    let buf = unsafe { slice::from_raw_parts_mut(data, len) };

    flash.read(offset, buf).is_ok()
}

/// Write to the flash storage.
///
/// # Safety
///
/// `data` must point to `len` bytes that can be read.
#[export_name = "foundation_flash_write"]
pub unsafe extern "C" fn write(
    offset: u32,
    data: *const u8,
    len: usize,
) -> bool {
    // A page program that runs past the end of its page wraps to its start.
    let page_left = (PAGE_SIZE - offset % PAGE_SIZE) as usize;
    if len == 0 || len > page_left || !on_chip(offset, len) {
        return false;
    }

    let mut flash = flash();
    let buf = unsafe { slice::from_raw_parts(data, len) };

    flash.write(offset, buf).is_ok()
}

/// Erase a sector of the flash storage.
#[export_name = "foundation_flash_sector_erase"]
pub extern "C" fn sector_erase(offset: u32) -> bool {
    if offset % SECTOR_SIZE != 0 || offset >= CAPACITY {
        return false;
    }

    let mut flash = flash();

    #[cfg(target_arch = "arm")]
    {
        if flash.as_mut_inner().sector_erase(offset).is_err() {
            return false;
        }
    }

    #[cfg(not(target_arch = "arm"))]
    {
        if flash
            .as_mut_inner()
            .erase(offset, offset + SECTOR_SIZE)
            .is_err()
        {
            return false;
        }
    }

    true
}

/// Erase a block of the flash storage.
#[export_name = "foundation_flash_block_erase"]
pub extern "C" fn block_erase(offset: u32) -> bool {
    if offset % BLOCK_SIZE != 0 || offset >= CAPACITY {
        return false;
    }

    let mut flash = flash();

    #[cfg(target_arch = "arm")]
    {
        if flash.as_mut_inner().block_erase_64kib(offset).is_err() {
            return false;
        }
    }

    #[cfg(not(target_arch = "arm"))]
    {
        if flash
            .as_mut_inner()
            .erase(offset, offset + BLOCK_SIZE)
            .is_err()
        {
            return false;
        }
    }

    true
}

/// Sets result to `true` if the flash is busy with a write or erase
/// operation.
#[export_name = "foundation_flash_is_busy"]
pub extern "C" fn is_busy(result: &mut bool) -> bool {
    *result = false;

    #[cfg(target_arch = "arm")]
    {
        let mut flash = flash();

        match flash.as_mut_inner().is_busy() {
            Ok(busy) => *result = busy,
            Err(_) => return false,
        }
    }

    true
}

/// Wait until flash storage is not busy.
#[export_name = "foundation_flash_wait_done"]
pub extern "C" fn wait_done() -> bool {
    #[cfg(target_arch = "arm")]
    {
        let mut flash = flash();

        if flash.as_mut_inner().flush().is_err() {
            return false;
        }
    }

    true
}

/// Read from the flash storage once, without the redundant reads.
///
/// # Safety
///
/// `data` must point to `len` bytes that can be written.
#[export_name = "foundation_flash_read_raw"]
pub unsafe extern "C" fn read_raw(
    offset: u32,
    data: *mut u8,
    len: usize,
) -> bool {
    if !on_chip(offset, len) {
        return false;
    }

    let mut flash = flash();
    let buf = unsafe { slice::from_raw_parts_mut(data, len) };

    flash.as_mut_inner().read(offset, buf).is_ok()
}

/// Run the flash's SPI clock at the SPI4 kernel clock divided by
/// `prescaler`: 2, 4, 8 or 16.
#[export_name = "foundation_flash_set_prescaler"]
pub extern "C" fn set_prescaler(prescaler: u32) -> bool {
    #[cfg(target_arch = "arm")]
    use stm32h7xx_hal_driver::sys::{
        SPI_BAUDRATEPRESCALER_16, SPI_BAUDRATEPRESCALER_2,
        SPI_BAUDRATEPRESCALER_4, SPI_BAUDRATEPRESCALER_8,
    };
    #[cfg(not(target_arch = "arm"))]
    const SPI_BAUDRATEPRESCALER_2: u32 = 0;
    #[cfg(not(target_arch = "arm"))]
    const SPI_BAUDRATEPRESCALER_4: u32 = 0;
    #[cfg(not(target_arch = "arm"))]
    const SPI_BAUDRATEPRESCALER_8: u32 = 0;
    #[cfg(not(target_arch = "arm"))]
    const SPI_BAUDRATEPRESCALER_16: u32 = 0;

    let mbr = match prescaler {
        2 => SPI_BAUDRATEPRESCALER_2,
        4 => SPI_BAUDRATEPRESCALER_4,
        8 => SPI_BAUDRATEPRESCALER_8,
        16 => SPI_BAUDRATEPRESCALER_16,
        _ => return false,
    };

    // Opening the flash sets up SPI4, which would undo the change below.
    let _flash = flash();

    // CFG1 may change while SPE is clear, and the HAL clears it after
    // every transfer.
    #[cfg(target_arch = "arm")]
    unsafe {
        const MBR_MASK: u32 = 0x7 << 28;
        let cfg1 = addr_of_mut!((*cmsis_device_h7_sys::SPI4).CFG1);
        cfg1.write_volatile((cfg1.read_volatile() & !MBR_MASK) | mbr);
    }
    #[cfg(not(target_arch = "arm"))]
    let _ = mbr;

    true
}
