// SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Microchip ATECC608A secure element (U10/U5) on its single-wire interface,
//! without fault injection. Taken from the model of prime-rax
//! (`src/atecc608.rs`), for the Passport Core:
//!
//! - The host is UART4 in half-duplex on PA0: one UART character (7 bits) is
//!   one bit of the single-wire protocol, 0x7F for a 1 and 0x7D for a 0, and
//!   a 0x00 at 115200 baud or less is the wake pulse.
//! - The flags are those of the data sheet: 0x77 command, 0x88 transmit,
//!   0xBB idle, 0xCC sleep. After idle or sleep the device ignores everything
//!   until a wake; a wake from idle keeps TempKey and the authorization, a
//!   wake from sleep has cleared them. The firmware sends idle then sleep: the
//!   sleep is ignored, as on the real device, and its Nonce, GenDig and MAC
//!   sequences depend on it.
//! - The device starts as it leaves the factory: configuration and data zones
//!   unlocked. The bootloader writes the configuration, the slots and locks
//!   them at the first boot (`se_setup_config`).
//!
//! With a state file, the nonvolatile memory is in the file: the device starts
//! from the file and writes it after each change.

use std::path::{Path, PathBuf};

use sha2::{Digest, Sha256};

use super::rng::Rng;

const SWI_BIT_ONE: u8 = 0x7f;
const SWI_BIT_ZERO: u8 = 0x7d;
const SWI_FLAG_CMD: u8 = 0x77;
const SWI_FLAG_TX: u8 = 0x88;
const SWI_FLAG_IDLE: u8 = 0xbb;
const SWI_FLAG_SLEEP: u8 = 0xcc;
const SWI_WAKE_MAX_BAUD: u32 = 150_000;

/// `CORE_EMU_TRACE=se`: the commands and answers on the standard error.
fn trace() -> bool {
    static TRACE: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *TRACE.get_or_init(|| std::env::var("CORE_EMU_TRACE").is_ok_and(|t| t.split(',').any(|t| t == "se")))
}

const STATUS_SUCCESS: u8 = 0x00;
const STATUS_MISCOMPARE: u8 = 0x01;
const STATUS_PARSE_ERROR: u8 = 0x03;
const STATUS_EXECUTION: u8 = 0x0f;
const STATUS_WAKE: u8 = 0x11;
const STATUS_CRC_ERROR: u8 = 0xff;

const OPCODE_READ: u8 = 0x02;
const OPCODE_MAC: u8 = 0x08;
const OPCODE_WRITE: u8 = 0x12;
const OPCODE_GENDIG: u8 = 0x15;
const OPCODE_NONCE: u8 = 0x16;
const OPCODE_LOCK: u8 = 0x17;
const OPCODE_COUNTER: u8 = 0x24;
const OPCODE_CHECKMAC: u8 = 0x28;
const OPCODE_INFO: u8 = 0x30;
const OPCODE_SHA: u8 = 0x47;

const ZONE_MASK: u8 = 0x03;
const ZONE_CONFIG: u8 = 0x00;
const ZONE_DATA: u8 = 0x02;
const ZONE_ENCRYPTED: u8 = 0x40;
const ZONE_32_BYTES: u8 = 0x80;

const CONFIG_COUNT_MATCH: usize = 18;
const CONFIG_SLOT_CONFIG: usize = 20;
const CONFIG_LOCK_VALUE: usize = 86;
const CONFIG_LOCK_CONFIG: usize = 87;
const CONFIG_SLOT_LOCKED: usize = 88;
const CONFIG_KEY_CONFIG: usize = 96;
const LOCKED: u8 = 0x00;
const UNLOCKED: u8 = 0x55;

const SLOT_CONFIG_READ_KEY: u16 = 0x000f;
const SLOT_CONFIG_LIMITED_USE: u16 = 0x0020;
const SLOT_CONFIG_ENCRYPT_READ: u16 = 0x0040;
const SLOT_CONFIG_IS_SECRET: u16 = 0x0080;
const SLOT_CONFIG_WRITE_KEY_SHIFT: u16 = 8;
const SLOT_CONFIG_WRITE_ENCRYPT: u16 = 0x4000;
const SLOT_CONFIG_WRITE_CONFIG: u16 = 0xf000;

const KEY_CONFIG_PRIVATE: u16 = 0x0001;
const KEY_CONFIG_LOCKABLE: u16 = 0x0020;
const KEY_CONFIG_REQ_RANDOM: u16 = 0x0040;
const KEY_CONFIG_REQ_AUTH: u16 = 0x0080;
const KEY_CONFIG_AUTH_KEY_SHIFT: u16 = 8;

const LOCK_ZONE_MASK: u8 = 0x03;
const LOCK_ZONE_CONFIG: u8 = 0x00;
const LOCK_ZONE_DATA: u8 = 0x01;
const LOCK_ZONE_SLOT: u8 = 0x02;
const LOCK_NO_CRC: u8 = 0x80;

const NONCE_MODE_MASK: u8 = 0x03;
const NONCE_MODE_PASSTHROUGH: u8 = 0x03;
const NONCE_TARGET_MASK: u8 = 0xc0;
const NONCE_TARGET_TEMPKEY: u8 = 0x00;

const GENDIG_ZONE_DATA: u8 = 0x02;
const GENDIG_ZONE_COUNTER: u8 = 0x04;

const MAC_MODE_TEMPKEY: u8 = 0x01;
const MAC_MODE_SERIAL: u8 = 0x40;
const CHECKMAC_MODE: u8 = 0x01;

const COUNTER_INCREMENT: u8 = 0x01;
const COUNTER_MAX: u32 = 2_097_151;
const COUNT_MATCH_ENABLE: u8 = 0x01;
const COUNT_MATCH_IGNORED_BITS: u32 = 31;

const SHA_MODE_MASK: u8 = 0x07;
const SHA_START: u8 = 0x00;
const SHA_UPDATE: u8 = 0x01;
const SHA_END: u8 = 0x02;
const SHA_HMAC_START: u8 = 0x04;

const CONFIG_SIZE: usize = 128;
const NUM_SLOTS: usize = 16;
const MAX_SLOT_SIZE: usize = 416;
const NUM_COUNTERS: usize = 2;
const MAX_PACKET: usize = 160;
const SHA_BUFFER: usize = 128;

const STATE_FILE_MAGIC: &[u8; 8] = b"CORESE01";
const STATE_FILE_SIZE: usize = 8 + CONFIG_SIZE + NUM_SLOTS * MAX_SLOT_SIZE + NUM_COUNTERS * 4;

/// The revision of an ATECC608A (Info mode 0).
const REVISION: [u8; 4] = [0x00, 0x00, 0x60, 0x02];
/// The bytes of the configuration zone that Write does not change: the
/// serial number and the revision, then UserExtra, UserExtraAdd and the locks.
const WRITE_PROTECTED: [std::ops::Range<usize>; 2] = [0..16, 84..88];
const INFO_GPIO: u8 = 0x03;
const INFO_GPIO_SET: u16 = 0x0002;

fn crc(data: &[u8]) -> u16 {
    let mut crc = 0u16;
    for byte in data {
        for bit in 0..8 {
            let data_bit = byte >> bit & 1 != 0;
            let crc_bit = crc >> 15 != 0;
            crc <<= 1;
            if data_bit != crc_bit {
                crc ^= 0x8005;
            }
        }
    }
    crc
}

fn sha256(parts: &[&[u8]]) -> [u8; 32] {
    let mut hash = Sha256::new();
    for part in parts {
        hash.update(part);
    }
    hash.finalize().into()
}

fn hmac_sha256(key: &[u8; 32], message: &[u8]) -> [u8; 32] {
    let pad = |value: u8| {
        let mut block = [value; 64];
        for (byte, key) in block.iter_mut().zip(key) {
            *byte ^= key;
        }
        block
    };
    let inner = sha256(&[&pad(0x36), message]);
    sha256(&[&pad(0x5c), &inner])
}

fn slot_size(slot: usize) -> usize {
    match slot {
        0..8 => 36,
        8 => 416,
        _ => 72,
    }
}

/// A SHA or HMAC computation that a Start opened.
#[cfg_attr(test, derive(Debug))]
struct Sha {
    /// The slot of the key of an HMAC: the Start was authorized and counted.
    hmac_slot: Option<usize>,
    message: Vec<u8>,
}

#[cfg_attr(test, derive(Debug))]
pub struct Atecc608 {
    /// The count of the changes of the nonvolatile memory: the machine saves it with the other
    /// memories, as of one instant.
    pub generation: u64,
    /// A slot and its data for the data lock (see [`Atecc608::preset`]).
    preset: Option<(usize, Vec<u8>)>,
    // Nonvolatile memory.
    config: [u8; CONFIG_SIZE],
    slots: Box<[[u8; MAX_SLOT_SIZE]; NUM_SLOTS]>,
    counters: [u32; NUM_COUNTERS],
    // Volatile state, which the sleep flag clears.
    tempkey: [u8; 32],
    tempkey_valid: bool,
    tempkey_from_input: bool,
    tempkey_from_gendig: bool,
    tempkey_gendig_slot: u8,
    auth_valid: bool,
    auth_slot: u8,
    /// The SHA command between its Start and its End.
    sha: Option<Sha>,
    gpio: bool,
    // Single-wire interface.
    awake: bool,
    bits: u8,
    num_bits: u8,
    /// A command from the host, without the flag byte.
    command: Vec<u8>,
    in_command: bool,
    response: Vec<u8>,
}

impl Atecc608 {
    /// A device as it leaves the factory, with the serial number 01 23
    /// `serial[0..2]` .. `serial[2..6]` EE (the firmware checks the first two
    /// bytes and the last one), or the device of `state_file` if it exists.
    pub fn new(serial: [u8; 6], state_file: Option<PathBuf>) -> Result<Self, String> {
        let mut config = [0; CONFIG_SIZE];
        config[..4].copy_from_slice(&[0x01, 0x23, serial[0], serial[1]]);
        config[4..8].copy_from_slice(&REVISION);
        config[8..12].copy_from_slice(&serial[2..6]);
        config[12] = 0xee;
        // the I2C address and the reserved byte of a new device
        config[16] = 0xc0;
        config[CONFIG_LOCK_VALUE] = UNLOCKED;
        config[CONFIG_LOCK_CONFIG] = UNLOCKED;
        config[CONFIG_SLOT_LOCKED..CONFIG_SLOT_LOCKED + 2].copy_from_slice(&[0xff, 0xff]);

        let mut device = Atecc608 {
            generation: 0,
            preset: None,
            config,
            slots: Box::new([[0xff; MAX_SLOT_SIZE]; NUM_SLOTS]),
            counters: [0; NUM_COUNTERS],
            tempkey: [0; 32],
            tempkey_valid: false,
            tempkey_from_input: false,
            tempkey_from_gendig: false,
            tempkey_gendig_slot: 0,
            auth_valid: false,
            auth_slot: 0,
            sha: None,
            gpio: false,
            awake: false,
            bits: 0,
            num_bits: 0,
            command: Vec::new(),
            in_command: false,
            response: Vec::new(),
        };
        if let Some(path) = state_file.filter(|path| path.exists()) {
            device.load(&path)?;
        }
        Ok(device)
    }

    /// The level the device drives on its GPIO pin (Info mode 3).
    pub fn gpio(&self) -> bool {
        self.gpio
    }

    /// Whether the bootloader configured the device: both zones locked.
    pub fn provisioned(&self) -> bool {
        self.config[CONFIG_LOCK_CONFIG] != UNLOCKED && self.data_locked()
    }

    /// `data` over the start of `slot`: written at the data lock, as by the host right after
    /// it, and read before the lock too, which the real device refuses. For a key the host
    /// checks before it provisions the device.
    pub fn preset(&mut self, slot: usize, data: &[u8]) {
        self.preset = Some((slot, data.to_vec()));
    }

    /// The data of `slot`, whatever its configuration.
    pub fn slot(&self, slot: usize) -> &[u8] {
        &self.slots[slot][..slot_size(slot)]
    }

    fn changed(&mut self) {
        self.generation += 1;
    }

    /// The nonvolatile memory, for the state file.
    pub fn state(&self) -> Vec<u8> {
        let mut state = Vec::with_capacity(STATE_FILE_SIZE);
        state.extend_from_slice(STATE_FILE_MAGIC);
        state.extend_from_slice(&self.config);
        state.extend_from_slice(self.slots.as_flattened());
        for counter in self.counters {
            state.extend_from_slice(&counter.to_le_bytes());
        }
        state
    }

    fn load(&mut self, path: &Path) -> Result<(), String> {
        let state = std::fs::read(path).unwrap_or_default();
        // A new state in place of a damaged file would replace the keys of the guest in silence.
        if state.len() != STATE_FILE_SIZE || !state.starts_with(STATE_FILE_MAGIC) {
            return Err(format!("'{}' is not a state file of the ATECC608 model", path.display()));
        }
        let (config, state) = state[8..].split_at(CONFIG_SIZE);
        let (slots, counters) = state.split_at(NUM_SLOTS * MAX_SLOT_SIZE);
        self.config.copy_from_slice(config);
        self.slots.as_flattened_mut().copy_from_slice(slots);
        for (counter, bytes) in self.counters.iter_mut().zip(counters.chunks_exact(4)) {
            *counter = u32::from_le_bytes(bytes.try_into().unwrap());
        }
        Ok(())
    }

    fn respond(&mut self, data: &[u8]) {
        if trace() {
            eprintln!("se: answer {:02x?}", &data[..data.len().min(8)]);
        }
        self.response.clear();
        self.response.push(data.len() as u8 + 3);
        self.response.extend_from_slice(data);
        let crc = crc(&self.response);
        self.response.extend_from_slice(&crc.to_le_bytes());
    }

    fn respond_status(&mut self, status: u8) {
        self.respond(&[status]);
    }

    fn config_u16(&self, offset: usize) -> u16 {
        u16::from_le_bytes([self.config[offset], self.config[offset + 1]])
    }

    fn slot_config(&self, slot: usize) -> u16 {
        self.config_u16(CONFIG_SLOT_CONFIG + slot * 2)
    }

    fn key_config(&self, slot: usize) -> u16 {
        self.config_u16(CONFIG_KEY_CONFIG + slot * 2)
    }

    fn data_locked(&self) -> bool {
        self.config[CONFIG_LOCK_VALUE] != UNLOCKED
    }

    fn slot_locked(&self, slot: usize) -> bool {
        self.config_u16(CONFIG_SLOT_LOCKED) & 1 << slot == 0
    }

    // The serial number bytes that the hash messages use.
    fn sn8(&self) -> [u8; 1] {
        [self.config[12]]
    }

    fn sn01(&self) -> [u8; 2] {
        [self.config[0], self.config[1]]
    }

    fn sn23(&self) -> [u8; 2] {
        [self.config[2], self.config[3]]
    }

    fn sn47(&self) -> [u8; 4] {
        self.config[8..12].try_into().unwrap()
    }

    // A cryptographic command needs a CheckMac with the AuthKey of a slot with
    // ReqAuth, and ends the authorization. The data sheet does not give this
    // rule to Read and Write.
    fn take_authorization(&mut self, slot: usize) -> bool {
        let key_config = self.key_config(slot);
        if key_config & KEY_CONFIG_REQ_AUTH == 0 {
            return true;
        }
        let authorized = self.auth_valid && u16::from(self.auth_slot) == key_config >> KEY_CONFIG_AUTH_KEY_SHIFT & 0xf;
        self.auth_valid = false;
        authorized
    }

    /// A key with ReqRandom needs a TempKey that the Nonce command made with the RNG.
    fn nonce_accepted(&self, slot: usize) -> bool {
        self.key_config(slot) & KEY_CONFIG_REQ_RANDOM == 0 || !self.tempkey_from_input
    }

    fn counter_limit(&self, id: usize) -> u32 {
        let count_match = self.config[CONFIG_COUNT_MATCH];
        let matching = &self.slots[(count_match >> 4) as usize];
        if id != 0 || count_match & COUNT_MATCH_ENABLE == 0 {
            return COUNTER_MAX;
        }
        if matching[..4] != matching[4..8] {
            eprintln!(
                "atecc608: a match count with two different copies has no model; \
                 counter 0 is at its limit"
            );
            return 0;
        }
        let value = u32::from_le_bytes(matching[..4].try_into().unwrap());
        (value & !COUNT_MATCH_IGNORED_BITS).min(COUNTER_MAX)
    }

    /// Returns false if the slot has a limited-use key and counter 0 is at its limit.
    fn count_use(&mut self, slot: usize) -> bool {
        if self.slot_config(slot) & SLOT_CONFIG_LIMITED_USE == 0 {
            return true;
        }
        if self.counters[0] >= self.counter_limit(0) {
            return false;
        }
        self.counters[0] += 1;
        self.changed();
        true
    }

    /// Returns the slot, the offset in it and the length of a data zone address, or None if
    /// out of range.
    fn slot_data(&self, zone: u8, address: u16) -> Option<(usize, usize, usize)> {
        let block = usize::from(address >> 8) * 32;
        let offset = block + if zone & ZONE_32_BYTES != 0 { 0 } else { usize::from(address & 7) * 4 };
        let slot = usize::from(address >> 3 & 0xf);
        if offset >= slot_size(slot) {
            return None;
        }
        // The last block of a slot is shorter than 32 bytes.
        let length = (if zone & ZONE_32_BYTES != 0 { 32 } else { 4 }).min(slot_size(slot) - offset);
        Some((slot, offset, length))
    }

    fn read(&mut self, zone: u8, address: u16) {
        let length = if zone & ZONE_32_BYTES != 0 { 32 } else { 4 };
        match zone & ZONE_MASK {
            ZONE_CONFIG => {
                let offset = usize::from(address >> 3 & 3) * 32
                    + if zone & ZONE_32_BYTES != 0 { 0 } else { usize::from(address & 7) * 4 };
                if offset + length > CONFIG_SIZE {
                    self.respond_status(STATUS_PARSE_ERROR);
                    return;
                }
                let data = self.config;
                self.respond(&data[offset..offset + length]);
            }
            ZONE_DATA => {
                let Some((slot, offset, available)) = self.slot_data(zone, address) else {
                    self.respond_status(STATUS_PARSE_ERROR);
                    return;
                };
                let slot_config = self.slot_config(slot);
                let mut bytes = self.slots[slot];
                match &self.preset {
                    Some((preset, data)) if *preset == slot && !self.data_locked() => {
                        bytes[..data.len()].copy_from_slice(data);
                    }
                    _ if !self.data_locked() => {
                        self.respond_status(STATUS_EXECUTION);
                        return;
                    }
                    _ => {}
                }
                let mut data = [0; 32];
                data[..available].copy_from_slice(&bytes[offset..offset + available]);
                if slot_config & SLOT_CONFIG_IS_SECRET != 0 {
                    if slot_config & SLOT_CONFIG_ENCRYPT_READ == 0
                        || length != 32
                        || !self.tempkey_valid
                        || !self.tempkey_from_gendig
                        || u16::from(self.tempkey_gendig_slot) != slot_config & SLOT_CONFIG_READ_KEY
                    {
                        self.respond_status(STATUS_EXECUTION);
                        return;
                    }
                    for (byte, key) in data.iter_mut().zip(self.tempkey) {
                        *byte ^= key;
                    }
                    self.tempkey_valid = false;
                }
                self.respond(&data[..length]);
            }
            _ => {
                eprintln!("atecc608: the OTP zone has no model");
                self.respond_status(STATUS_EXECUTION);
            }
        }
    }

    fn write_data(&mut self, zone: u8, address: u16, input: &[u8]) -> u8 {
        let length = if zone & ZONE_32_BYTES != 0 { 32 } else { 4 };
        if zone & ZONE_MASK == ZONE_CONFIG {
            return self.write_config(zone, address, input);
        }
        if zone & ZONE_MASK != ZONE_DATA {
            eprintln!("atecc608: a write to the OTP zone has no model");
            return STATUS_EXECUTION;
        }
        let Some((slot, offset, available)) = self.slot_data(zone, address) else {
            return STATUS_PARSE_ERROR;
        };
        if input.len() < length {
            return STATUS_PARSE_ERROR;
        }
        let slot_config = self.slot_config(slot);
        let mut data = [0; 32];
        data[..length].copy_from_slice(&input[..length]);
        if self.slot_locked(slot) {
            return STATUS_EXECUTION;
        }
        if !self.data_locked() {
            // Before the data zone lock, only clear 32-byte writes are legal.
            if length != 32 || zone & ZONE_ENCRYPTED != 0 {
                return STATUS_EXECUTION;
            }
        } else if self.key_config(slot) & KEY_CONFIG_PRIVATE != 0 {
            return STATUS_EXECUTION;
        } else if slot_config & SLOT_CONFIG_WRITE_ENCRYPT != 0 {
            let [sn0, sn1] = self.sn01();
            let header = [OPCODE_WRITE, zone, address as u8, (address >> 8) as u8, self.sn8()[0], sn0, sn1];
            // KeyOS sends the encrypted data and the MAC without the encryption
            // bit of the zone, and the real device accepts this.
            if length != 32
                || input.len() < 64
                || !self.tempkey_valid
                || !self.tempkey_from_gendig
                || u16::from(self.tempkey_gendig_slot) != slot_config >> SLOT_CONFIG_WRITE_KEY_SHIFT & 0xf
            {
                return STATUS_EXECUTION;
            }
            for (byte, key) in data.iter_mut().zip(self.tempkey) {
                *byte ^= key;
            }
            let mac = sha256(&[&self.tempkey, &header, &[0; 25], &data]);
            self.tempkey_valid = false;
            if mac != input[32..64] {
                return STATUS_EXECUTION;
            }
        } else if slot_config & SLOT_CONFIG_WRITE_CONFIG != 0 || zone & ZONE_ENCRYPTED != 0 {
            return STATUS_EXECUTION;
        }
        self.slots[slot][offset..offset + available].copy_from_slice(&data[..available]);
        self.changed();
        STATUS_SUCCESS
    }

    /// A clear write to the configuration zone, while it is unlocked. The
    /// serial number, the revision, UserExtra and the locks keep their values.
    fn write_config(&mut self, zone: u8, address: u16, input: &[u8]) -> u8 {
        let length = if zone & ZONE_32_BYTES != 0 { 32 } else { 4 };
        if self.config[CONFIG_LOCK_CONFIG] != UNLOCKED || zone & ZONE_ENCRYPTED != 0 {
            return STATUS_EXECUTION;
        }
        let offset = usize::from(address >> 3 & 3) * 32
            + if zone & ZONE_32_BYTES != 0 { 0 } else { usize::from(address & 7) * 4 };
        if offset + length > CONFIG_SIZE || input.len() < length {
            return STATUS_PARSE_ERROR;
        }
        // a 4-byte write of the protected words is refused, a 32-byte write skips them
        if length == 4 && WRITE_PROTECTED.iter().any(|r| r.contains(&offset)) {
            return STATUS_EXECUTION;
        }
        for (i, &byte) in input[..length].iter().enumerate() {
            if !WRITE_PROTECTED.iter().any(|r| r.contains(&(offset + i))) {
                self.config[offset + i] = byte;
            }
        }
        self.changed();
        STATUS_SUCCESS
    }

    fn lock(&mut self, mode: u8, summary: u16) -> u8 {
        let slot = usize::from(mode >> 2 & 0xf);
        let slot_locked = self.config_u16(CONFIG_SLOT_LOCKED);
        match mode & LOCK_ZONE_MASK {
            LOCK_ZONE_CONFIG => {
                if self.config[CONFIG_LOCK_CONFIG] != UNLOCKED {
                    return STATUS_EXECUTION;
                }
                if mode & LOCK_NO_CRC == 0 && crc(&self.config) != summary {
                    return STATUS_MISCOMPARE;
                }
                self.config[CONFIG_LOCK_CONFIG] = LOCKED;
                self.changed();
                STATUS_SUCCESS
            }
            LOCK_ZONE_DATA => {
                if self.data_locked() || self.config[CONFIG_LOCK_CONFIG] == UNLOCKED {
                    return STATUS_EXECUTION;
                }
                if mode & LOCK_NO_CRC == 0 {
                    eprintln!("atecc608: the CRC of the data zone has no model");
                    return STATUS_EXECUTION;
                }
                self.config[CONFIG_LOCK_VALUE] = LOCKED;
                if let Some((slot, data)) = self.preset.take() {
                    self.slots[slot][..data.len()].copy_from_slice(&data);
                }
                self.changed();
                STATUS_SUCCESS
            }
            LOCK_ZONE_SLOT => {
                // the bootloader locks slots 0, 2 and 4 before the data zone
                if self.config[CONFIG_LOCK_CONFIG] == UNLOCKED
                    || self.key_config(slot) & KEY_CONFIG_LOCKABLE == 0
                    || self.slot_locked(slot)
                {
                    return STATUS_EXECUTION;
                }
                if mode & LOCK_NO_CRC == 0 && crc(&self.slots[slot][..slot_size(slot)]) != summary {
                    return STATUS_MISCOMPARE;
                }
                self.config[CONFIG_SLOT_LOCKED..CONFIG_SLOT_LOCKED + 2]
                    .copy_from_slice(&(slot_locked & !(1 << slot)).to_le_bytes());
                self.changed();
                STATUS_SUCCESS
            }
            _ => STATUS_PARSE_ERROR,
        }
    }

    fn nonce(&mut self, mode: u8, input: &[u8], rng: &mut Rng) {
        self.tempkey_from_gendig = false;
        if mode & NONCE_MODE_MASK == NONCE_MODE_PASSTHROUGH {
            if input.len() < 32 {
                self.respond_status(STATUS_PARSE_ERROR);
                return;
            }
            match mode & NONCE_TARGET_MASK {
                NONCE_TARGET_TEMPKEY => {
                    self.tempkey.copy_from_slice(&input[..32]);
                    self.tempkey_valid = true;
                    self.tempkey_from_input = true;
                    self.respond_status(STATUS_SUCCESS);
                }
                _ => {
                    eprintln!("atecc608: Nonce mode {mode:#04x} has no model");
                    self.respond_status(STATUS_PARSE_ERROR);
                }
            }
            return;
        }
        if mode & NONCE_MODE_MASK > 1 || input.len() < 20 {
            self.respond_status(STATUS_PARSE_ERROR);
            return;
        }
        let mut random = [0; 32];
        rng.fill(&mut random);
        self.tempkey = sha256(&[&random, &input[..20], &[OPCODE_NONCE, mode, 0x00]]);
        self.tempkey_valid = true;
        self.tempkey_from_input = false;
        self.respond(&random);
    }

    fn gendig(&mut self, zone: u8, key_id: u16) -> u8 {
        let [sn0, sn1] = self.sn01();
        let header = [OPCODE_GENDIG, zone, key_id as u8, (key_id >> 8) as u8, self.sn8()[0], sn0, sn1];
        if !self.tempkey_valid {
            return STATUS_EXECUTION;
        }
        let slot = usize::from(key_id);
        self.tempkey = match zone {
            GENDIG_ZONE_DATA => {
                if slot >= NUM_SLOTS
                    || !self.nonce_accepted(slot)
                    || !self.take_authorization(slot)
                    || !self.count_use(slot)
                {
                    return STATUS_EXECUTION;
                }
                sha256(&[&self.slots[slot][..32], &header, &[0; 25], &self.tempkey])
            }
            GENDIG_ZONE_COUNTER => {
                if slot >= NUM_COUNTERS {
                    return STATUS_PARSE_ERROR;
                }
                let mut counter = [0; 5];
                counter[1..].copy_from_slice(&self.counters[slot].to_le_bytes());
                sha256(&[&[0; 32], &header, &counter, &[0; 20], &self.tempkey])
            }
            _ => {
                eprintln!("atecc608: GenDig zone {zone} has no model");
                return STATUS_PARSE_ERROR;
            }
        };
        // only the digest of a slot is the key of an encrypted Read or Write
        self.tempkey_from_gendig = zone == GENDIG_ZONE_DATA;
        self.tempkey_gendig_slot = key_id as u8;
        STATUS_SUCCESS
    }

    fn mac(&mut self, mode: u8, key_id: u16) {
        let header = [OPCODE_MAC, mode, key_id as u8, (key_id >> 8) as u8];
        let serial = mode & MAC_MODE_SERIAL != 0;
        let slot = usize::from(key_id);
        if mode & !MAC_MODE_SERIAL != MAC_MODE_TEMPKEY {
            eprintln!("atecc608: MAC mode {mode:#04x} has no model");
            self.respond_status(STATUS_PARSE_ERROR);
            return;
        }
        if slot >= NUM_SLOTS
            || !self.tempkey_valid
            || !self.nonce_accepted(slot)
            || !self.take_authorization(slot)
            || !self.count_use(slot)
        {
            self.respond_status(STATUS_EXECUTION);
            return;
        }
        let digest = sha256(&[
            &self.slots[slot][..32],
            &self.tempkey,
            &header,
            &[0; 11],
            &self.sn8(),
            &if serial { self.sn47() } else { [0; 4] },
            &self.sn01(),
            &if serial { self.sn23() } else { [0; 2] },
        ]);
        self.tempkey_valid = false;
        self.respond(&digest);
    }

    /// The input is the client challenge, the client response and OtherData.
    fn checkmac(&mut self, mode: u8, key_id: u16, input: &[u8]) -> u8 {
        let slot = usize::from(key_id);
        if mode != CHECKMAC_MODE {
            eprintln!("atecc608: CheckMac mode {mode:#04x} has no model");
            return STATUS_PARSE_ERROR;
        }
        if input.len() < 77 || slot >= NUM_SLOTS {
            return STATUS_PARSE_ERROR;
        }
        if !self.tempkey_valid || !self.nonce_accepted(slot) || !self.take_authorization(slot) || !self.count_use(slot)
        {
            return STATUS_EXECUTION;
        }
        let response = &input[32..64];
        let other = &input[64..];
        let digest = sha256(&[
            &self.slots[slot][..32],
            &self.tempkey,
            &other[..4],
            &[0; 8],
            &other[4..7],
            &self.sn8(),
            &other[7..11],
            &self.sn01(),
            &other[11..13],
        ]);
        self.tempkey_valid = false;
        self.auth_valid = digest == response;
        self.auth_slot = key_id as u8;
        if self.auth_valid { STATUS_SUCCESS } else { STATUS_MISCOMPARE }
    }

    fn counter(&mut self, mode: u8, id: u16) {
        let id = usize::from(id);
        if id >= NUM_COUNTERS || mode > COUNTER_INCREMENT {
            self.respond_status(STATUS_PARSE_ERROR);
            return;
        }
        if mode == COUNTER_INCREMENT {
            if self.counters[id] >= self.counter_limit(id) {
                self.respond_status(STATUS_EXECUTION);
                return;
            }
            self.counters[id] += 1;
            self.changed();
        }
        self.respond(&self.counters[id].to_le_bytes());
    }

    fn sha(&mut self, mode: u8, param2: u16, input: &[u8]) {
        let status = match mode & SHA_MODE_MASK {
            SHA_START | SHA_HMAC_START => {
                // a new Start ends the computation before it
                self.sha = None;
                let hmac_slot = (mode & SHA_MODE_MASK == SHA_HMAC_START).then_some(usize::from(param2 & 0xf));
                if let Some(slot) = hmac_slot
                    && (!self.take_authorization(slot) || !self.count_use(slot))
                {
                    STATUS_EXECUTION
                } else {
                    self.sha = Some(Sha { hmac_slot, message: Vec::new() });
                    STATUS_SUCCESS
                }
            }
            SHA_UPDATE | SHA_END => match self.sha.take() {
                // no Start, or a Start that failed
                None => STATUS_EXECUTION,
                Some(sha) if sha.message.len() + input.len() > SHA_BUFFER => {
                    eprintln!("atecc608: a SHA message of more than {SHA_BUFFER} bytes has no model");
                    STATUS_EXECUTION
                }
                Some(mut sha) => {
                    sha.message.extend_from_slice(input);
                    if mode & SHA_MODE_MASK == SHA_UPDATE {
                        self.sha = Some(sha);
                        STATUS_SUCCESS
                    } else {
                        let digest = match sha.hmac_slot {
                            Some(slot) => hmac_sha256(&self.slots[slot][..32].try_into().unwrap(), &sha.message),
                            None => sha256(&[&sha.message]),
                        };
                        self.respond(&digest);
                        return;
                    }
                }
            },
            _ => {
                eprintln!("atecc608: SHA mode {mode:#04x} has no model");
                STATUS_PARSE_ERROR
            }
        };
        self.respond_status(status);
    }

    fn execute(&mut self, rng: &mut Rng) {
        let command = std::mem::take(&mut self.command);
        let count = usize::from(command[0]);
        if count < 7 || command[count - 2..count] != crc(&command[..count - 2]).to_le_bytes() {
            if trace() {
                eprintln!("se: bad command {:02x?}", command);
            }
            self.respond_status(STATUS_CRC_ERROR);
            return;
        }
        let opcode = command[1];
        let param1 = command[2];
        let param2 = u16::from_le_bytes([command[3], command[4]]);
        let input = &command[5..count - 2];
        if trace() {
            eprintln!("se: command {opcode:#04x} p1 {param1:#04x} p2 {param2:#06x}, {} bytes", input.len());
        }

        match opcode {
            OPCODE_INFO if param1 == INFO_GPIO => {
                if param2 & INFO_GPIO_SET != 0 {
                    self.gpio = param2 & 1 != 0;
                }
                self.respond(&[u8::from(self.gpio), 0, 0, 0]);
            }
            OPCODE_INFO => {
                if param1 != 0 {
                    eprintln!("atecc608: Info mode {param1} has no model");
                    self.respond_status(STATUS_PARSE_ERROR);
                    return;
                }
                self.respond(&REVISION);
            }
            OPCODE_READ => self.read(param1, param2),
            OPCODE_WRITE => {
                let status = self.write_data(param1, param2, input);
                self.respond_status(status);
            }
            OPCODE_LOCK => {
                let status = self.lock(param1, param2);
                self.respond_status(status);
            }
            OPCODE_NONCE => self.nonce(param1, input, rng),
            OPCODE_GENDIG => {
                let status = self.gendig(param1, param2);
                self.respond_status(status);
            }
            OPCODE_MAC => self.mac(param1, param2),
            OPCODE_CHECKMAC => {
                let status = self.checkmac(param1, param2, input);
                self.respond_status(status);
            }
            OPCODE_COUNTER => self.counter(param1, param2),
            OPCODE_SHA => self.sha(param1, param2, input),
            _ => {
                eprintln!(
                    "atecc608: opcode {opcode:#04x} (param1 {param1:#04x}, param2 {param2:#06x}, \
                     count {count}) has no model"
                );
                self.respond_status(STATUS_PARSE_ERROR);
            }
        }
    }

    fn byte(&mut self, byte: u8, rng: &mut Rng, reply: &mut Vec<u8>) {
        if self.in_command {
            self.command.push(byte);
            let count = usize::from(self.command[0]);
            if self.command.len() == count || count < 4 {
                self.in_command = false;
                if (4..=MAX_PACKET).contains(&count) {
                    self.execute(rng);
                } else {
                    self.respond_status(STATUS_PARSE_ERROR);
                }
            }
            return;
        }
        match byte {
            SWI_FLAG_CMD => {
                self.in_command = true;
                self.command.clear();
                self.response.clear();
            }
            SWI_FLAG_TX => {
                for byte in &self.response {
                    for bit in 0..8 {
                        reply.push(if byte & 1 << bit != 0 { SWI_BIT_ONE } else { SWI_BIT_ZERO });
                    }
                }
            }
            SWI_FLAG_SLEEP => {
                if trace() {
                    eprintln!("se: sleep");
                }
                self.tempkey_valid = false;
                self.auth_valid = false;
                self.sha = None;
                self.awake = false;
            }
            SWI_FLAG_IDLE => {
                if trace() {
                    eprintln!("se: idle");
                }
                self.awake = false
            }
            _ => {}
        }
    }

    /// One UART character from the host. The UART characters of the answer go to `reply`;
    /// `rng` gives the random numbers of the commands.
    pub fn write(&mut self, uart_byte: u8, baud: u32, rng: &mut Rng, reply: &mut Vec<u8>) {
        if uart_byte == 0 && baud < SWI_WAKE_MAX_BAUD {
            if trace() {
                eprintln!("se: wake at {baud} baud");
            }
            self.awake = true;
            self.in_command = false;
            self.bits = 0;
            self.num_bits = 0;
            self.respond_status(STATUS_WAKE);
            return;
        }
        if !self.awake || (uart_byte != SWI_BIT_ONE && uart_byte != SWI_BIT_ZERO) {
            return;
        }
        self.bits |= u8::from(uart_byte == SWI_BIT_ONE) << self.num_bits;
        self.num_bits += 1;
        if self.num_bits == 8 {
            let byte = self.bits;
            self.bits = 0;
            self.num_bits = 0;
            self.byte(byte, rng, reply);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// bytes [16..84) and [90..128) of the configuration of se-config.h.
    const CONFIG_1: [u8; 68] = [
        0xe1, 0x00, 0x61, 0x00, 0x00, 0x00, 0x8f, 0x80, 0x8f, 0x80, 0x8f, 0x43, 0xaf, 0x80, 0x00, 0x43, 0x00, 0x43,
        0x8f, 0x80, 0x00, 0x00, 0xc3, 0x43, 0x00, 0x43, 0xce, 0x4e, 0x00, 0x00, 0x00, 0x00, 0x8f, 0x4e, 0x00, 0x00,
        0xff, 0xff, 0xff, 0xff, 0x00, 0x00, 0x00, 0x00, 0xff, 0xff, 0xff, 0xff, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0xf0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    ];
    const CONFIG_2: [u8; 38] = [
        0x02, 0x15, 0x00, 0x00, 0x00, 0x00, 0x3c, 0x00, 0x5c, 0x00, 0xbc, 0x01, 0xfc, 0x01, 0xbc, 0x01, 0x9c, 0x01,
        0x9c, 0x01, 0xbc, 0x01, 0x3c, 0x00, 0xdc, 0x03, 0x9c, 0x01, 0xdc, 0x01, 0x3c, 0x00, 0x3c, 0x00, 0xdc, 0x01,
        0x3c, 0x00,
    ];
    const SN: [u8; 9] = [0x01, 0x23, 0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa5, 0xee];

    /// The host of se.c: SWI bits as UART characters.
    struct Host {
        device: Atecc608,
        rng: Rng,
    }

    impl Host {
        fn new() -> Self {
            let device = Atecc608::new([0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa5], None).unwrap();
            Host { device, rng: Rng::new(7) }
        }

        fn send_byte(&mut self, byte: u8) -> Vec<u8> {
            let mut reply = Vec::new();
            for bit in 0..8 {
                let c = if byte >> bit & 1 != 0 { SWI_BIT_ONE } else { SWI_BIT_ZERO };
                self.device.write(c, 230_400, &mut self.rng, &mut reply);
            }
            reply
        }

        fn wake(&mut self) {
            let mut reply = Vec::new();
            self.device.write(0x00, 115_200, &mut self.rng, &mut reply);
        }

        /// The bytes the device sends back on a transmit flag.
        fn receive(&mut self) -> Vec<u8> {
            let frames = self.send_byte(SWI_FLAG_TX);
            frames
                .chunks(8)
                .map(|bits| bits.iter().enumerate().fold(0u8, |b, (i, &c)| b | u8::from((c ^ 0x7f) < 2) << i))
                .collect()
        }

        /// A command as se.c sends it: wake, command, read, idle, sleep. The data of the answer.
        fn command(&mut self, opcode: u8, p1: u8, p2: u16, data: &[u8]) -> Vec<u8> {
            self.wake();
            let mut packet = vec![(7 + data.len()) as u8, opcode, p1, p2 as u8, (p2 >> 8) as u8];
            packet.extend_from_slice(data);
            let c = crc(&packet);
            packet.extend_from_slice(&c.to_le_bytes());
            self.send_byte(SWI_FLAG_CMD);
            for b in packet {
                self.send_byte(b);
            }
            let answer = self.receive();
            assert_eq!(usize::from(answer[0]), answer.len(), "count");
            assert_eq!(crc(&answer[..answer.len() - 2]).to_le_bytes(), answer[answer.len() - 2..], "crc");
            self.send_byte(SWI_FLAG_IDLE);
            self.send_byte(SWI_FLAG_SLEEP);
            answer[1..answer.len() - 2].to_vec()
        }

        /// What se_setup_config does: the configuration, its lock, the clear
        /// slots, the data zone lock.
        fn provision(&mut self, pairing: &[u8; 32]) {
            for (i, chunk) in CONFIG_1.chunks(4).enumerate() {
                let word = 4 + i as u16;
                if word == 21 {
                    continue;
                }
                assert_eq!(self.command(OPCODE_WRITE, 0, word, chunk), [0]);
            }
            let mut config = self.device.config;
            config[90..].copy_from_slice(&CONFIG_2);
            for word in 22..32u16 {
                let at = usize::from(word) * 4;
                assert_eq!(self.command(OPCODE_WRITE, 0, word, &config[at..at + 4]), [0], "word {word}");
            }
            let mut full = self.device.config;
            full[86] = 0x55;
            assert_eq!(self.command(OPCODE_LOCK, 0, crc(&full) ^ 1, &[]), [STATUS_MISCOMPARE], "bad summary");
            assert_eq!(self.command(OPCODE_LOCK, 0, crc(&full), &[]), [0]);
            assert_eq!(self.command(OPCODE_WRITE, 0x82, 1 << 3, pairing), [0]);
            let mut counts = [0xffu8; 32];
            counts[..8].copy_from_slice(&[0, 4, 0, 0, 0, 4, 0, 0]);
            assert_eq!(self.command(OPCODE_WRITE, 0x82, 6 << 3, &counts), [0]);
            for block in 0..3u16 {
                assert_eq!(self.command(OPCODE_WRITE, 0x82, block << 8 | 10 << 3, &[0; 32]), [0], "user key");
            }
            assert_eq!(self.command(OPCODE_LOCK, 0x81, 0, &[]), [0]);
            assert!(self.device.provisioned());
        }

        /// Nonce mode 0 as se.c: the TempKey the host computes.
        fn nonce(&mut self, num_in: &[u8; 20]) -> [u8; 32] {
            let rand = self.command(OPCODE_NONCE, 0, 0, num_in);
            sha256(&[&rand, num_in, &[0x16, 0x00, 0x00]])
        }
    }

    /// se_write_data_slot of se-atecc608a.c with its lock: the CRC of the
    /// 36- or 72-byte slot, padded with 0xFF.
    fn write_and_lock(host: &mut Host, slot: u16, data: &[u8; 32]) {
        assert_eq!(host.command(OPCODE_WRITE, 0x82, slot << 3, data), [0]);
        let mut copy = vec![0xffu8; if slot <= 7 { 36 } else { 72 }];
        copy[..32].copy_from_slice(data);
        assert_eq!(host.command(OPCODE_LOCK, 2 | (slot as u8) << 2, crc(&copy), &[]), [0], "slot {slot}");
    }

    #[test]
    fn slots_lock_before_the_data_zone_as_in_se_setup_config() {
        let mut host = Host::new();
        // the configuration, then its lock
        for (i, chunk) in CONFIG_1.chunks(4).enumerate() {
            if 4 + i != 21 {
                host.command(OPCODE_WRITE, 0, 4 + i as u16, chunk);
            }
        }
        let mut config = host.device.config;
        config[90..].copy_from_slice(&CONFIG_2);
        for word in 22..32u16 {
            let at = usize::from(word) * 4;
            host.command(OPCODE_WRITE, 0, word, &config[at..at + 4]);
        }
        let full = host.device.config;
        assert_eq!(host.command(OPCODE_LOCK, 0, crc(&full), &[]), [0]);
        // a summary that is not the CRC of the slot: the real device refuses the lock
        assert_eq!(host.command(OPCODE_WRITE, 0x82, 0, &[b'C'; 32]), [0]);
        assert_eq!(host.command(OPCODE_LOCK, 2, 0x1234, &[]), [STATUS_MISCOMPARE]);
        assert!(!host.device.slot_locked(0));
        write_and_lock(&mut host, 0, &[b'C'; 32]);
        write_and_lock(&mut host, 2, &[2; 32]);
        write_and_lock(&mut host, 4, &[4; 32]);
        assert_eq!(host.command(OPCODE_WRITE, 0x82, 0, &[0; 32]), [STATUS_EXECUTION], "slot 0 locked");
        for slot in [9u16, 10] {
            for block in 0..3u16 {
                assert_eq!(host.command(OPCODE_WRITE, 0x82, block << 8 | slot << 3, &[0; 32]), [0]);
            }
        }
        assert_eq!(host.command(OPCODE_LOCK, 0x81, 0, &[]), [0]);
        assert!(host.device.provisioned());
    }

    /// The first boot of the bootloader reads the user key (slot 10) to check the firmware,
    /// then writes zeros to it in se_setup_config and locks the data zone.
    #[test]
    fn a_preset_slot_reads_before_the_data_lock_and_holds_its_data_after() {
        let mut host = Host::new();
        let key: Vec<u8> = (1..=64).collect();
        host.device.preset(10, &key);
        assert_eq!(host.command(OPCODE_READ, 0x82, 10 << 3, &[]), key[..32]);
        assert_eq!(host.command(OPCODE_READ, 0x82, 1 << 8 | 10 << 3, &[]), key[32..]);
        assert_eq!(host.command(OPCODE_READ, 0x82, 9 << 3, &[]), [STATUS_EXECUTION], "another slot");
        host.provision(&[1; 32]);
        let mut slot = key.clone();
        slot.resize(72, 0);
        assert_eq!(host.device.slot(10), slot, "as the firmware writes it");
        assert_eq!(host.command(OPCODE_READ, 0x82, 1 << 8 | 10 << 3, &[]), key[32..]);
    }

    /// se_hmac32: SHA mode 4 (HMAC Start) on a slot, then End.
    #[test]
    fn an_hmac_needs_a_start_that_succeeded() {
        let mut host = Host::new();
        host.provision(&[1; 32]);
        // no Start
        assert_eq!(host.command(OPCODE_SHA, 0xc2, 32, &[0; 32]), [STATUS_EXECUTION]);
        // slot 4 needs the authorization of slot 1 (KeyConfig 0x01bc): no CheckMac, no Start
        assert_eq!(host.command(OPCODE_SHA, SHA_HMAC_START, 4, &[]), [STATUS_EXECUTION]);
        assert_eq!(host.command(OPCODE_SHA, SHA_UPDATE, 0, &[0; 32]), [STATUS_EXECUTION]);
        assert_eq!(host.command(OPCODE_SHA, 0xc2, 32, &[0; 32]), [STATUS_EXECUTION], "no key of slot 4");
        // a plain SHA: Start, End, and the End ends it
        assert_eq!(host.command(OPCODE_SHA, SHA_START, 0, &[]), [STATUS_SUCCESS]);
        assert_eq!(host.command(OPCODE_SHA, SHA_END, 3, b"abc"), sha256(&[b"abc"]));
        assert_eq!(host.command(OPCODE_SHA, SHA_END, 3, b"abc"), [STATUS_EXECUTION]);
    }

    #[test]
    fn a_wake_answers_0x11() {
        let mut host = Host::new();
        host.wake();
        assert_eq!(host.receive(), [0x04, 0x11, 0x33, 0x43]);
    }

    #[test]
    fn the_serial_number_is_the_one_se_c_expects() {
        let mut host = Host::new();
        let block = host.command(OPCODE_READ, 0x80, 0, &[]);
        assert_eq!(&block[..4], &SN[..4]);
        assert_eq!(&block[8..13], &SN[4..]);
        assert_eq!(&block[4..8], &REVISION);
    }

    #[test]
    fn the_config_lock_needs_its_crc_and_protects_the_serial() {
        let mut host = Host::new();
        assert_eq!(host.command(OPCODE_WRITE, 0, 0, &[0; 4]), [STATUS_EXECUTION], "serial number");
        host.provision(&[0x5a; 32]);
        assert_eq!(host.command(OPCODE_WRITE, 0, 5, &[0; 4]), [STATUS_EXECUTION], "locked");
        assert_eq!(&host.device.config[16..84], &CONFIG_1);
        assert_eq!(&host.device.config[90..], &CONFIG_2);
    }

    /// se_pair_unlock: Nonce, then CheckMac with the pairing secret (slot 1).
    #[test]
    fn checkmac_with_the_pairing_secret() {
        let mut host = Host::new();
        let pairing = [0x5a; 32];
        host.provision(&pairing);
        for (secret, expected) in [(pairing, 0), ([0; 32], STATUS_MISCOMPARE)] {
            let tempkey = host.nonce(&[0x11; 20]);
            let od = [0x28, 0x01, 0x01, 0x00, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            let response = sha256(&[
                &secret,
                &tempkey,
                &od[..4],
                &[0; 8],
                &od[4..7],
                &[0xee],
                &od[7..11],
                &[0x01, 0x23],
                &od[11..],
            ]);
            let mut payload = vec![0u8; 32];
            payload.extend_from_slice(&response);
            payload.extend_from_slice(&od);
            assert_eq!(host.command(OPCODE_CHECKMAC, 0x01, 1, &payload), [expected]);
        }
    }

    /// The boot counter of main.c: Counter increment, then Nonce, GenDig of the
    /// counter and MAC with the pairing secret, across idle and sleep.
    #[test]
    fn counter_digest_survives_idle_then_sleep() {
        let mut host = Host::new();
        let pairing = [0x33; 32];
        host.provision(&pairing);
        let count = host.command(OPCODE_COUNTER, 1, 1, &[]);
        assert_eq!(count, 1u32.to_le_bytes());
        let tempkey = host.nonce(&[0x22; 20]);
        assert_eq!(host.command(OPCODE_GENDIG, 4, 1, &[]), [0]);
        let tempkey = sha256(&[
            &[0; 32],
            &[0x15, 0x04, 0x01, 0x00, 0xee, 0x01, 0x23, 0x00],
            &1u32.to_le_bytes(),
            &[0; 20],
            &tempkey,
        ]);
        let mac = host.command(OPCODE_MAC, 0x41, 1, &[]);
        let expected =
            sha256(&[&pairing, &tempkey, &[0x08, 0x41, 0x01, 0x00], &[0; 11], &[0xee], &SN[4..8], &SN[..2], &SN[2..4]]);
        assert_eq!(mac, expected);
    }

    #[test]
    fn info_mode_3_drives_the_gpio() {
        let mut host = Host::new();
        assert_eq!(host.command(OPCODE_INFO, 3, 2 | 1, &[])[0], 1);
        assert!(host.device.gpio());
        assert_eq!(host.command(OPCODE_INFO, 3, 0, &[])[0], 1, "a read keeps it");
        assert_eq!(host.command(OPCODE_INFO, 3, 2, &[])[0], 0);
    }

    #[test]
    fn a_state_file_keeps_the_device() {
        let dir = std::env::temp_dir().join(format!("core-emu-se-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("se.bin");
        let _ = std::fs::remove_file(&path);
        {
            let mut host = Host::new();
            host.device = Atecc608::new([1, 2, 3, 4, 5, 6], Some(path.clone())).unwrap();
            assert!(!path.exists(), "the machine writes the file");
            host.provision(&[9; 32]);
            assert!(host.device.generation > 0);
            std::fs::write(&path, host.device.state()).unwrap();
        }
        let device = Atecc608::new([0; 6], Some(path.clone())).unwrap();
        assert!(device.provisioned());
        assert_eq!(device.config[2], 1, "the serial of the file");
        std::fs::write(&path, b"junk").unwrap();
        assert!(Atecc608::new([0; 6], Some(path)).is_err());
        let _ = std::fs::remove_dir_all(dir);
    }
}
