// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The serial NOR flash (U9) on SPI4, its chip select on PE11: the settings of the
//! firmware. A W25Q64JV of 8 MB, or on the Founders Edition an MX25V1635F of 2 MB.
//! Each ignores the address bits above its size: an address past the end wraps around.
//! Single-wire commands only; a program or an erase keeps BUSY set for a typical time
//! of the data sheet. Times and commands are the W25Q64JV's for both.
//!
//! A power cut while BUSY leaves the operation part done ([`W25q64::persisted`]):
//! the cells it changes, in the order it changes them, hold their new value up
//! to the share of its time gone by, their old value after. For tests, the
//! control can cut the power in the middle of a chosen operation ([`Cut`]),
//! after which the chip takes no command, and make reads come back wrong
//! ([`Fault`]).
//!
//! Each byte comes at the SCK of its SPI frame. A command faster than the data
//! sheet allows (50 MHz for Read Data, 03h; 133 MHz for the others) still works
//! here; it is counted, and logged once per opcode.

/// The fastest SCK of the data sheet, Hz: Read Data (03h), and every other command.
const READ_DATA_MAX_HZ: u64 = 50_000_000;
const MAX_HZ: u64 = 133_000_000;

/// Picoseconds.
const PAGE_PROGRAM: u64 = 400_000_000; // 0.4 ms
const SECTOR_ERASE: u64 = 45_000_000_000; // 45 ms
const BLOCK_ERASE: u64 = 150_000_000_000; // 150 ms
const CHIP_ERASE: u64 = 2_000_000_000_000; // 2 s (20 s typical: shortened)

/// What differs between the chips of the two Passports.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Part {
    pub size: usize,
    /// The answer of 9Fh: its first byte is the manufacturer, in the answer of 90h too.
    jedec_id: [u8; 3],
    /// The device ID of 90h and ABh.
    device_id: u8,
}

pub const W25Q64JV: Part = Part { size: 8 << 20, jedec_id: [0xEF, 0x40, 0x17], device_id: 0x16 };
pub const MX25V1635F: Part = Part { size: 2 << 20, jedec_id: [0xC2, 0x23, 0x15], device_id: 0x15 };

const PAGE: usize = 256;
const STATUS_BUSY: u8 = 0x01;
const STATUS_WEL: u8 = 0x02;

/// A program or an erase: the cells it changes, from `start` on and wrapping at the end of
/// its aligned `region`, what they held, when it began.
struct Operation {
    start: usize,
    region: usize,
    old: Vec<u8>,
    from: u64,
}

impl Operation {
    /// The `i`-th cell it changes.
    fn cell(&self, i: usize) -> usize {
        (self.start & !(self.region - 1)) | ((self.start + i) & (self.region - 1))
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Program,
    Erase,
    Any,
}

/// A power cut at the `count`-th next operation of `kind`, `fraction` of its busy time in.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Cut {
    pub kind: Kind,
    pub count: u64,
    pub fraction: f64,
}

/// Reads that come back wrong: the first byte of the next read only, or of every read (a
/// different value each time), as a flaky bus would give them.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Fault {
    #[default]
    Off,
    Once,
    Always,
}

pub struct W25q64 {
    part: Part,
    pub bytes: Vec<u8>,
    /// Goes up at each change of `bytes`, for the board to save them.
    pub generation: u64,
    selected: bool,
    /// The bytes of the command so far, its opcode first.
    command: Vec<u8>,
    /// The bytes of the answer of a read command, from its address on.
    address: u32,
    status: [u8; 3],
    busy_until: u64,
    now: u64,
    powered_down: bool,
    unique_id: [u8; 8],
    /// The last program or erase, for a power cut while it is BUSY.
    operation: Option<Operation>,
    pub programs: u64,
    pub erases: u64,
    pub reads: u64,
    cut: Option<Cut>,
    /// When the armed cut takes the power.
    cut_at: Option<u64>,
    pub fault: Fault,
    /// The value the first byte of the current read is XORed with.
    corrupt: u8,
    /// The SCK of the byte on the bus, Hz; 0 when unknown.
    sck_hz: u64,
    /// The fastest SCK of a byte the chip took, Hz.
    pub fastest_hz: u64,
    /// The commands with a byte faster than the data sheet allows them.
    pub too_fast: u64,
    /// This command is one of them.
    command_too_fast: bool,
    /// The opcodes logged as too fast.
    logged_too_fast: [bool; 256],
}

impl W25q64 {
    /// `bytes`: the content, 0xFF for an erased chip.
    pub fn new(part: Part, mut bytes: Vec<u8>, unique_id: [u8; 8]) -> Self {
        bytes.resize(part.size, 0xFF);
        Self {
            part,
            bytes,
            generation: 0,
            selected: false,
            command: Vec::new(),
            address: 0,
            status: [0, 0x02, 0x60],
            busy_until: 0,
            now: 0,
            powered_down: false,
            unique_id,
            operation: None,
            programs: 0,
            erases: 0,
            reads: 0,
            cut: None,
            cut_at: None,
            fault: Fault::Off,
            corrupt: 0,
            sck_hz: 0,
            fastest_hz: 0,
            too_fast: 0,
            command_too_fast: false,
            logged_too_fast: [false; 256],
        }
    }

    /// The SCK of the next bytes, Hz (0: unknown).
    pub fn set_clock(&mut self, sck_hz: u64) {
        self.sck_hz = sck_hz;
    }

    /// Arms a power cut (`None`: disarms it).
    pub fn arm_cut(&mut self, cut: Option<Cut>) {
        self.cut = cut.filter(|c| c.count > 0);
        self.cut_at = None;
    }

    /// The armed cut is due at `now`.
    pub fn cut_due(&self, now: u64) -> bool {
        self.cut_at.is_some_and(|at| now >= at)
    }

    /// The cells as a power cut at `now`, or at the armed cut if it came first, leaves them:
    /// an operation still BUSY is part done.
    pub fn persisted(&self, now: u64) -> std::borrow::Cow<'_, [u8]> {
        let now = self.cut_at.map_or(now, |at| now.min(at));
        let Some(op) = self.operation.as_ref().filter(|_| now < self.busy_until) else {
            return std::borrow::Cow::Borrowed(&self.bytes);
        };
        let span = (self.busy_until - op.from).max(1);
        let done = (u128::from(now.saturating_sub(op.from)) * op.old.len() as u128 / u128::from(span)) as usize;
        let mut bytes = self.bytes.clone();
        for (i, &old) in op.old.iter().enumerate().skip(done) {
            bytes[op.cell(i)] = old;
        }
        std::borrow::Cow::Owned(bytes)
    }

    pub fn set_now(&mut self, now: u64) {
        self.now = now;
    }

    fn busy(&self) -> bool {
        self.now < self.busy_until
    }

    /// The chip select, active low.
    pub fn select(&mut self, level: bool) {
        let selected = !level;
        if selected == self.selected || self.cut_due(self.now) {
            return;
        }
        self.selected = selected;
        if selected {
            self.command.clear();
            self.command_too_fast = false;
        } else {
            self.end_of_command();
        }
    }

    /// An address on the chip, which ignores the bits above its size.
    fn wrap(&self, address: u32) -> u32 {
        address & (self.part.size as u32 - 1)
    }

    fn address_of(&self) -> u32 {
        self.wrap(u32::from_be_bytes([0, self.command[1], self.command[2], self.command[3]]))
    }

    fn write_enabled(&self) -> bool {
        self.status[0] & STATUS_WEL != 0
    }

    fn end_of_command(&mut self) {
        let Some(&opcode) = self.command.first() else { return };
        if self.busy() && opcode != 0x05 {
            return;
        }
        match opcode {
            0x06 => self.status[0] |= STATUS_WEL,
            0x04 => self.status[0] &= !STATUS_WEL,
            0xB9 => self.powered_down = true,
            0xAB => self.powered_down = false,
            0x02 if self.command.len() > 4 && self.write_enabled() => {
                let mut op =
                    Operation { start: self.address_of() as usize, region: PAGE, old: Vec::new(), from: self.now };
                for (i, &b) in self.command[4..].iter().take(PAGE).enumerate() {
                    let at = op.cell(i);
                    op.old.push(self.bytes[at]);
                    self.bytes[at] &= b;
                }
                self.done(PAGE_PROGRAM, Some((Kind::Program, op)));
            }
            0x20 | 0x52 | 0xD8 if self.command.len() >= 4 && self.write_enabled() => {
                let (size, time) = match opcode {
                    0x20 => (4 << 10, SECTOR_ERASE),
                    0x52 => (32 << 10, BLOCK_ERASE),
                    _ => (64 << 10, BLOCK_ERASE),
                };
                let start = self.address_of() as usize & !(size - 1);
                let old = self.bytes[start..start + size].to_vec();
                self.bytes[start..start + size].fill(0xFF);
                self.done(time, Some((Kind::Erase, Operation { start, region: size, old, from: self.now })));
            }
            0xC7 | 0x60 if self.write_enabled() => {
                self.bytes.fill(0xFF);
                self.done(CHIP_ERASE, None);
            }
            0x01 if self.command.len() >= 2 && self.write_enabled() => {
                self.status[0] = (self.status[0] & 0x03) | (self.command[1] & 0xFC);
                if let Some(&s2) = self.command.get(2) {
                    self.status[1] = s2;
                }
                self.status[0] &= !STATUS_WEL;
            }
            _ => {}
        }
    }

    /// A program or an erase began: BUSY for `time`. `what`: its kind and its operation
    /// (none for a chip erase, which a cut leaves whole).
    fn done(&mut self, time: u64, what: Option<(Kind, Operation)>) {
        self.status[0] &= !STATUS_WEL;
        self.busy_until = self.now + time;
        self.generation += 1;
        let Some((kind, op)) = what else {
            self.erases += 1;
            self.operation = None;
            return;
        };
        match kind {
            Kind::Program => self.programs += 1,
            _ => self.erases += 1,
        }
        self.operation = Some(op);
        if let Some(cut) = &mut self.cut
            && (cut.kind == Kind::Any || cut.kind == kind)
        {
            cut.count -= 1;
            if cut.count == 0 {
                self.cut_at = Some(self.now + (time as f64 * cut.fraction.clamp(0.0, 1.0)) as u64);
                self.cut = None;
            }
        }
    }

    /// The address of a read is in: its first byte comes back wrong if a fault says so.
    fn start_read(&mut self) {
        self.address = self.address_of();
        self.reads += 1;
        self.corrupt = match self.fault {
            Fault::Off => 0,
            Fault::Once => {
                self.fault = Fault::Off;
                0x01
            }
            Fault::Always => (self.reads as u8).wrapping_mul(0x1D) | 0x01,
        };
    }

    /// A byte on the bus: the byte the device drives back.
    pub fn transfer(&mut self, byte: u8) -> u8 {
        if !self.selected || self.cut_due(self.now) {
            return 0xFF;
        }
        self.command.push(byte);
        let n = self.command.len();
        let opcode = self.command[0];
        self.check_clock(opcode);
        if self.powered_down && opcode != 0xAB {
            return 0xFF;
        }
        match opcode {
            0x05 => self.status[0] | (u8::from(self.busy()) * STATUS_BUSY),
            0x35 => self.status[1],
            0x15 => self.status[2],
            0x9F if n >= 2 => self.part.jedec_id.get(n - 2).copied().unwrap_or(0xFF),
            // manufacturer and device ID, after 3 address bytes
            0x90 if n >= 5 => [self.part.jedec_id[0], self.part.device_id][(n - 5) % 2],
            // the old device ID, after 3 dummy bytes
            0xAB if n >= 5 => self.part.device_id,
            // unique ID, after 4 dummy bytes
            0x4B if n >= 6 => self.unique_id.get(n - 6).copied().unwrap_or(0xFF),
            0x03 if n == 4 => {
                self.start_read();
                0xFF
            }
            0x0B if n == 5 => {
                self.start_read();
                0xFF
            }
            0x03 | 0x0B if n > 4 && !self.busy() => {
                let skip = if opcode == 0x0B { 5 } else { 4 };
                if n <= skip {
                    return 0xFF;
                }
                let b = self.bytes[self.address as usize] ^ std::mem::take(&mut self.corrupt);
                self.address = self.wrap(self.address + 1);
                b
            }
            _ => 0xFF,
        }
    }

    /// Counts the command, once, if this byte comes faster than the data sheet allows it.
    fn check_clock(&mut self, opcode: u8) {
        self.fastest_hz = self.fastest_hz.max(self.sck_hz);
        let limit = if opcode == 0x03 { READ_DATA_MAX_HZ } else { MAX_HZ };
        if self.sck_hz <= limit || self.command_too_fast {
            return;
        }
        self.command_too_fast = true;
        self.too_fast += 1;
        if !std::mem::replace(&mut self.logged_too_fast[usize::from(opcode)], true) {
            eprintln!(
                "spi flash: command {opcode:02X}h at {:.1} MHz, above the {} MHz of the data sheet",
                self.sck_hz as f64 / 1e6,
                limit / 1_000_000
            );
        }
    }

    /// When BUSY falls after `now`, picoseconds: nothing for the chip to
    /// wait for (the board reports it, the firmware polls the status).
    pub fn next_event(&self, now: u64) -> Option<u64> {
        let busy = (now < self.busy_until).then_some(self.busy_until);
        let cut = self.cut_at.filter(|&at| at > now);
        busy.into_iter().chain(cut).min()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn command(f: &mut W25q64, bytes: &[u8]) -> Vec<u8> {
        f.select(false);
        let out = bytes.iter().map(|&b| f.transfer(b)).collect();
        f.select(true);
        out
    }

    #[test]
    fn id_program_read_erase() {
        let mut f = W25q64::new(W25Q64JV, Vec::new(), [1; 8]);
        assert_eq!(command(&mut f, &[0x9F, 0, 0, 0]), [0xFF, 0xEF, 0x40, 0x17]);
        command(&mut f, &[0x02, 0, 0x10, 0x00, 0x12, 0x34]);
        assert_eq!(f.bytes[0x1000], 0xFF, "no write enable: no program");
        command(&mut f, &[0x06]);
        command(&mut f, &[0x02, 0, 0x10, 0x00, 0x12, 0x34]);
        assert_eq!(command(&mut f, &[0x05, 0])[1] & STATUS_BUSY, STATUS_BUSY);
        f.set_now(PAGE_PROGRAM);
        assert_eq!(command(&mut f, &[0x05, 0])[1], 0);
        assert_eq!(command(&mut f, &[0x03, 0, 0x10, 0x00, 0, 0])[4..], [0x12, 0x34]);
        assert_eq!(command(&mut f, &[0x0B, 0, 0x10, 0x01, 0, 0])[5..], [0x34]);
        command(&mut f, &[0x06]);
        command(&mut f, &[0x20, 0, 0x10, 0x80]);
        assert_eq!(f.bytes[0x1000], 0xFF);
        assert_eq!(f.generation, 2);
    }

    #[test]
    fn an_address_past_the_end_wraps_around() {
        let mut f = W25q64::new(MX25V1635F, Vec::new(), [1; 8]);
        assert_eq!(f.bytes.len(), 2 << 20);
        assert_eq!(command(&mut f, &[0x9F, 0, 0, 0]), [0xFF, 0xC2, 0x23, 0x15]);
        assert_eq!(command(&mut f, &[0x90, 0, 0, 0, 0, 0])[4..], [0xC2, 0x15]);
        // where the firmware has the user settings: 8,064K, 1,920K on this chip
        command(&mut f, &[0x06]);
        command(&mut f, &[0x02, 0x7E, 0, 0, 0x12, 0x34]);
        f.set_now(PAGE_PROGRAM);
        assert_eq!(f.bytes[0x1E_0000..0x1E_0002], [0x12, 0x34]);
        assert_eq!(command(&mut f, &[0x03, 0x1E, 0, 0, 0, 0])[4..], [0x12, 0x34]);
        // an erase at 3,968K is at 1,920K too
        command(&mut f, &[0x06]);
        command(&mut f, &[0xD8, 0x3E, 0, 0]);
        assert_eq!(f.bytes[0x1E_0000..0x1E_0002], [0xFF; 2]);

        let mut f = W25q64::new(W25Q64JV, Vec::new(), [1; 8]);
        command(&mut f, &[0x06]);
        command(&mut f, &[0x02, 0x7E, 0, 0, 0x12]);
        assert_eq!((f.bytes[0x7E_0000], f.bytes[0x1E_0000]), (0x12, 0xFF), "an address of its own on 8 MB");
    }

    #[test]
    fn a_cut_while_busy_leaves_the_operation_part_done() {
        let mut f = W25q64::new(W25Q64JV, Vec::new(), [1; 8]);
        command(&mut f, &[0x06]);
        let mut program = vec![0x02, 0, 0x10, 0x00];
        program.extend([0x00; 256]);
        command(&mut f, &program);
        assert_eq!(f.persisted(PAGE_PROGRAM)[0x1000..0x1100], [0x00; 256], "done: all of it");
        let half = f.persisted(PAGE_PROGRAM / 2);
        assert_eq!(half[0x1000..0x1080], [0x00; 128]);
        assert_eq!(half[0x1080..0x1100], [0xFF; 128], "the rest as before");
        assert_eq!(f.persisted(0)[0x1000], 0xFF, "a cut at its start: none of it");

        f.set_now(PAGE_PROGRAM);
        command(&mut f, &[0x06]);
        command(&mut f, &[0x20, 0, 0x10, 0x00]);
        let quarter = f.persisted(PAGE_PROGRAM + SECTOR_ERASE / 4);
        assert_eq!(quarter[0x1000..0x1400], [0xFF; 0x400], "erased so far");
        assert_eq!(quarter[0x1400], 0xFF, "past the page: erased before too");
        assert_eq!(quarter[0x10FF], 0xFF);
        assert_eq!(f.persisted(PAGE_PROGRAM + SECTOR_ERASE / 64)[0x1080], 0x00, "not reached yet: still programmed");
    }

    #[test]
    fn an_armed_cut_falls_in_the_chosen_operation() {
        let mut f = W25q64::new(W25Q64JV, Vec::new(), [1; 8]);
        f.arm_cut(Some(Cut { kind: Kind::Erase, count: 2, fraction: 0.5 }));
        for (i, address) in [0x10u8, 0x20, 0x30].into_iter().enumerate() {
            f.set_now(i as u64 * SECTOR_ERASE * 2);
            command(&mut f, &[0x06]);
            command(&mut f, &[0x02, 0, address, 0, 0]);
            f.set_now(i as u64 * SECTOR_ERASE * 2 + PAGE_PROGRAM);
            command(&mut f, &[0x06]);
            command(&mut f, &[0x20, 0, address, 0]);
        }
        let second = 2 * SECTOR_ERASE + PAGE_PROGRAM;
        assert!(!f.cut_due(second + SECTOR_ERASE / 2 - 1));
        assert!(f.cut_due(second + SECTOR_ERASE / 2));
        assert_eq!((f.programs, f.erases), (2, 2), "the third came after the cut");
    }

    #[test]
    fn a_cut_halfway_through_a_short_program_keeps_the_bytes_sent_first() {
        for (offset, first, rest) in [(64, 0x1040, 0x1048), (192, 0x10C0, 0x10C8), (248, 0x10F8, 0x1000)] {
            let mut f = W25q64::new(W25Q64JV, Vec::new(), [1; 8]);
            command(&mut f, &[0x06]);
            let mut program = vec![0x02, 0, 0x10, offset];
            program.extend([0x00; 16]);
            command(&mut f, &program);
            let half = f.persisted(PAGE_PROGRAM / 2);
            assert_eq!(half[first..first + 8], [0x00; 8], "at {offset}");
            assert_eq!(half[rest..rest + 8], [0xFF; 8], "at {offset}");
        }
    }

    #[test]
    fn a_fault_spoils_one_read_or_all() {
        let mut f = W25q64::new(W25Q64JV, vec![0x5A; 16], [1; 8]);
        f.fault = Fault::Once;
        assert_eq!(command(&mut f, &[0x03, 0, 0, 0, 0, 0])[4..], [0x5B, 0x5A], "the first byte, once");
        assert_eq!(command(&mut f, &[0x03, 0, 0, 0, 0, 0])[4..], [0x5A, 0x5A]);
        f.fault = Fault::Always;
        let a = command(&mut f, &[0x0B, 0, 0, 0, 0, 0])[5];
        let b = command(&mut f, &[0x0B, 0, 0, 0, 0, 0])[5];
        assert!(a != 0x5A && b != 0x5A && a != b, "every read wrong, and not the same way");
        assert_eq!(f.reads, 4);
    }

    #[test]
    fn a_command_faster_than_the_data_sheet_allows_is_counted_once() {
        let mut f = W25q64::new(W25Q64JV, vec![0x5A; 2], [0; 8]);
        f.set_clock(60_000_000);
        assert_eq!(command(&mut f, &[0x0B, 0, 0, 0, 0, 0])[5], 0x5A, "Fast Read: 133 MHz");
        assert_eq!(f.too_fast, 0);
        assert_eq!(command(&mut f, &[0x03, 0, 0, 0, 0, 0])[4..], [0x5A, 0x5A], "Read Data still works");
        assert_eq!(f.too_fast, 1, "Read Data: 50 MHz, once for the command");
        f.set_clock(7_500_000);
        command(&mut f, &[0x03, 0, 0, 0, 0]);
        f.set_clock(150_000_000);
        command(&mut f, &[0x05, 0]);
        assert_eq!((f.too_fast, f.fastest_hz), (2, 150_000_000));
    }
}
