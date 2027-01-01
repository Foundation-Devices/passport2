// SPDX-FileCopyrightText: 2023 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Decoder.

use core::{mem::MaybeUninit, ptr, slice, str};

use foundation_ur::{
    bytewords, bytewords::Style, decoder::Error, max_fragment_len,
    HeaplessDecoder, UR,
};

use crate::ur::{max_message_len, registry::UR_Value, UR_Error, UR_MAX_TYPE};

/// Maximum size of an encoded Uniform Resource.
///
/// This value assumes a QR code of version of 16 with ECC L using
/// alphanumeric characters.
pub const UR_DECODER_MAX_STRING: usize = 1408;

/// Maximum sequence count for the decoder.
///
/// Must be a power of two.
pub const UR_DECODER_MAX_SEQUENCE_COUNT: usize = 128;

/// Maximum fragment length.
pub const UR_DECODER_MAX_FRAGMENT_LEN: usize =
    max_fragment_len(UR_MAX_TYPE, usize::MAX, UR_DECODER_MAX_STRING);

/// Maximum message length that can be decoded.
pub const UR_DECODER_MAX_MESSAGE_LEN: usize = 24 * 1024;

/// Maximum message length for a single part UR.
pub const UR_DECODER_MAX_SINGLE_PART_MESSAGE_LEN: usize =
    max_message_len(UR_DECODER_MAX_STRING);

/// Maximum number of mixed parts that can be held.
pub const UR_DECODER_MAX_MIXED_PARTS: usize = 8;

/// Size of the decoder queue.
pub const UR_DECODER_QUEUE_SIZE: usize = 8;

/// Maximum length of the UR type.
/// cbindgen:ignore
pub const UR_DECODER_MAX_UR_TYPE: usize = "crypto-coin-info".len();

/// Statically allocted decoder.
///
/// On Passport it is in DTCM, which isn't loaded at boot, so this initialiser
/// never gets there. `Passport_board_init` writes the decoder with
/// `ur_decoder_init` before anything uses it.
#[no_mangle]
#[used]
#[cfg_attr(dtcm, link_section = ".dtcm")]
pub static mut UR_DECODER: UR_Decoder = UR_Decoder {
    inner: HeaplessDecoder::new(),
};

/// cbindgen:ignore
#[used]
#[cfg_attr(dtcm, link_section = ".dtcm")]
static mut UR_DECODER_SINGLE_PART_MESSAGE: heapless::Vec<
    u8,
    UR_DECODER_MAX_SINGLE_PART_MESSAGE_LEN,
> = heapless::Vec::new();

/// Uniform Resource decoder.
pub struct UR_Decoder {
    inner: HeaplessDecoder<
        UR_DECODER_MAX_MESSAGE_LEN,
        UR_DECODER_MAX_MIXED_PARTS,
        UR_DECODER_MAX_FRAGMENT_LEN,
        UR_DECODER_MAX_SEQUENCE_COUNT,
        UR_DECODER_QUEUE_SIZE,
        UR_DECODER_MAX_UR_TYPE,
    >,
}

/// Receive a Uniform Resource part.
///
/// # Safety
///
/// - `ur` must point to valid memory and must have a length of `ur_len` bytes.
#[no_mangle]
pub unsafe extern "C" fn ur_decoder_receive(
    decoder: &mut UR_Decoder,
    ur: *const u8,
    ur_len: usize,
    error: &mut UR_Error,
    num_frames: &mut u32,
) -> bool {
    // SAFETY: ur and ur_len are assumed to be valid.
    let ur = unsafe { slice::from_raw_parts(ur, ur_len) };

    let result = str::from_utf8(ur)
        .map_err(|e| unsafe { UR_Error::other(&e) })
        .and_then(|ur| {
            UR::parse(ur).map_err(|e| unsafe { UR_Error::other(&e) })
        })
        .and_then(|ur| match ur.sequence_count() {
            Some(n) if n > UR_DECODER_MAX_SEQUENCE_COUNT as u32 => {
                Err(unsafe {
                    UR_Error::too_big(n, UR_DECODER_MAX_SEQUENCE_COUNT)
                })
            }
            _ => Ok(ur),
        });

    let ur = match result {
        Ok(ur) => ur,
        Err(e) => {
            *error = e;
            return false;
        }
    };

    *num_frames = ur.sequence_count().unwrap_or(0);

    let result = decoder.inner.receive(ur).map_err(|e| match e {
        Error::NotMultiPart => unsafe {
            UR_Error::new(&e, super::UR_ErrorKind::UR_ERROR_KIND_NOT_MULTI_PART)
        },
        _ => unsafe { UR_Error::other(&e) },
    });

    match result {
        Ok(_) => true,
        Err(e) => {
            *error = e;
            false
        }
    }
}

/// Returns `true` if the decoder is complete and no more data is needed.
#[no_mangle]
pub extern "C" fn ur_decoder_is_complete(decoder: &mut UR_Decoder) -> bool {
    decoder.inner.is_complete()
}

/// Returns the calculated estimated percentage of completion.
#[no_mangle]
pub extern "C" fn ur_decoder_estimated_percent_complete(
    decoder: &mut UR_Decoder,
) -> u32 {
    (decoder.inner.estimated_percent_complete() * 100.0) as u32
}

/// Write a new decoder over whatever `decoder` holds, without reading it.
///
/// The decoder is larger than the firmware stack. The compiler builds it in
/// place, except for its 17 KB part queue: heapless's `Deque::new` builds that
/// on the stack and copies it in. So this runs once, at boot, while the stack
/// is nearly empty.
#[no_mangle]
pub extern "C" fn ur_decoder_init(decoder: &mut MaybeUninit<UR_Decoder>) {
    decoder.write(UR_Decoder {
        inner: HeaplessDecoder::new(),
    });
}

/// Clear the decoder in order so a new message can be received.
#[no_mangle]
pub extern "C" fn ur_decoder_clear(decoder: &mut UR_Decoder) {
    decoder.inner.clear();
}

/// Returns `true` if the decoder doesn't contain any data.
#[no_mangle]
pub extern "C" fn ur_decoder_is_empty(decoder: &mut UR_Decoder) -> bool {
    decoder.inner.is_empty()
}

/// Decode the message as an UR value.
#[no_mangle]
pub extern "C" fn ur_decoder_decode_message(
    decoder: &mut UR_Decoder,
    value: &mut UR_Value,
    error: &mut UR_Error,
) -> bool {
    let message = decoder
        .inner
        .message()
        .map_err(|e| unsafe { UR_Error::other(&e) })
        .map(|v| {
            v.ok_or_else(|| unsafe {
                UR_Error::other(&"Decoder still needs more data")
            })
        });

    let message = match message {
        Ok(Ok(v)) => v,
        Err(e) | Ok(Err(e)) => {
            *error = e;
            return false;
        }
    };

    // The UR grammar allows an empty type, which the decoder stores as no
    // type at all. No registry type is empty, so it is unsupported.
    let Some(ur_type) = decoder.inner.ur_type() else {
        *error = unsafe { UR_Error::unsupported() };
        return false;
    };

    let result = unsafe { UR_Value::from_ur(ur_type, message) };
    *value = match result {
        Ok(v) => v,
        Err(e) => {
            *error = e;
            return false;
        }
    };

    true
}

/// Returns `true` if the string is a uniform resource, `false` otherwise.
///
/// # Safety
///
/// - `ur` must point to valid memory and must have a length of `ur_len` bytes.
#[no_mangle]
pub unsafe extern "C" fn ur_validate(ur: *const u8, ur_len: usize) -> bool {
    // SAFETY: ur and ur_len are assumed to be valid.
    let ur = unsafe { slice::from_raw_parts(ur, ur_len) };
    if let Ok(Ok(ur)) = str::from_utf8(ur).map(UR::parse) {
        let bytewords = ur
            .as_bytewords()
            .expect("Parsed URs shouldn't be in a deserialized variant");

        return bytewords::validate(bytewords, Style::Minimal).is_ok();
    }

    false
}

/// # Safety
///
/// Same as in `ur_decoder_decode_message`
#[no_mangle]
pub unsafe extern "C" fn ur_decode_single_part(
    ur: *const u8,
    ur_len: usize,
    value: &mut UR_Value,
    error: &mut UR_Error,
) -> bool {
    // SAFETY: ur and ur_len are assumed to be valid.
    let ur = unsafe { slice::from_raw_parts(ur, ur_len) };

    let result = str::from_utf8(ur)
        .map_err(|e| unsafe { UR_Error::other(&e) })
        .and_then(|ur| {
            UR::parse(ur).map_err(|e| unsafe { UR_Error::other(&e) })
        });

    let ur = match result {
        Ok(ur) => ur,
        Err(e) => {
            *error = e;
            return false;
        }
    };

    let message =
        unsafe { &mut *ptr::addr_of_mut!(UR_DECODER_SINGLE_PART_MESSAGE) };
    message.clear();
    message
        .resize(UR_DECODER_MAX_SINGLE_PART_MESSAGE_LEN, 0)
        .expect("Message buffer should have the same size as in the constant");

    let result = bytewords::decode_to_slice(
        ur.as_bytewords()
            .expect("Uniform Resource should contain bytewords"),
        message,
        Style::Minimal,
    )
    .map_err(|e| unsafe { UR_Error::other(&e) });

    match result {
        Ok(len) => message.truncate(len),
        Err(e) => {
            *error = e;
            return false;
        }
    }

    let result = unsafe { UR_Value::from_ur(ur.as_type(), message) };

    *value = match result {
        Ok(v) => v,
        Err(e) => {
            *error = e;
            return false;
        }
    };

    true
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ur::{
        encoder::{UR_ENCODER_MAX_FRAGMENT_LEN, UR_ENCODER_MAX_SEQUENCE_COUNT},
        UR_ErrorKind, UR_ERROR_TEST_LOCK,
    };
    use foundation_ur::{fountain::part::Part, HeaplessEncoder};

    /// Scans `message` into `decoder`, in parts of 100 bytes.
    fn scan(decoder: &mut UR_Decoder, message: &[u8]) {
        let mut encoder = HeaplessEncoder::<
            UR_ENCODER_MAX_FRAGMENT_LEN,
            UR_ENCODER_MAX_SEQUENCE_COUNT,
        >::new();
        encoder.start("crypto-psbt", message, 100);
        let mut error = UR_Error {
            kind: UR_ErrorKind::UR_ERROR_KIND_OTHER,
            message: core::ptr::null(),
            len: 0,
        };
        let mut frames = 0;
        while !decoder.inner.is_complete() {
            let ur = encoder.next_part().to_string();
            // SAFETY: `ur` is a live string, and the caller's lock keeps
            // other tests off UR_ERROR.
            assert!(unsafe {
                ur_decoder_receive(
                    decoder,
                    ur.as_ptr(),
                    ur.len(),
                    &mut error,
                    &mut frames,
                )
            });
        }
        assert_eq!(frames as usize, message.len().div_ceil(100));
        assert_eq!(decoder.inner.message().unwrap(), Some(message));
    }

    #[test]
    fn init_starts_the_decoder_whatever_its_memory_held() {
        // A test that failed while holding the lock leaves nothing to undo.
        let _ur_error =
            UR_ERROR_TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let message: Vec<u8> = (0..800u32).map(|i| i as u8).collect();
        // What UR_DECODER holds at boot depends on what DTCM held before:
        // zero on core-emu, bootloader leftovers on a device.
        for leftover in [0x00, 0xa5, 0xff] {
            let mut decoder = Box::new(MaybeUninit::<UR_Decoder>::uninit());
            // SAFETY: fills exactly the decoder's memory.
            unsafe { decoder.as_mut_ptr().write_bytes(leftover, 1) };
            ur_decoder_init(&mut decoder);
            // SAFETY: the init wrote a decoder.
            scan(unsafe { decoder.assume_init_mut() }, &message);
        }
    }

    #[test]
    fn clearing_drops_the_scan_in_progress() {
        // A test that failed while holding the lock leaves nothing to undo.
        let _ur_error =
            UR_ERROR_TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut decoder = Box::new(MaybeUninit::<UR_Decoder>::uninit());
        ur_decoder_init(&mut decoder);
        // SAFETY: the init wrote a decoder.
        let decoder = unsafe { decoder.assume_init_mut() };
        let first: Vec<u8> = (0..500u32).map(|i| i as u8).collect();
        let second: Vec<u8> = (0..800u32).map(|i| (i * 7) as u8).collect();

        // A scan left after 2 of its 5 parts. Without the clear, the next
        // message's parts would be refused as inconsistent with it.
        let mut encoder = HeaplessEncoder::<
            UR_ENCODER_MAX_FRAGMENT_LEN,
            UR_ENCODER_MAX_SEQUENCE_COUNT,
        >::new();
        encoder.start("crypto-psbt", &first, 100);
        for _ in 0..2 {
            let ur = encoder.next_part().to_string();
            decoder.inner.receive(UR::parse(&ur).unwrap()).unwrap();
        }
        assert!(!decoder.inner.is_empty());

        ur_decoder_clear(decoder);
        scan(decoder, &second);
    }

    #[test]
    fn a_part_with_data_of_another_message_ends_the_scan() {
        // A test that failed while holding the lock leaves nothing to undo.
        let _ur_error =
            UR_ERROR_TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut decoder = Box::new(MaybeUninit::<UR_Decoder>::uninit());
        ur_decoder_init(&mut decoder);
        // SAFETY: the init wrote a decoder.
        let decoder = unsafe { decoder.assume_init_mut() };
        let message: Vec<u8> = (0..800u32).map(|i| i as u8).collect();

        let mut encoder = HeaplessEncoder::<
            UR_ENCODER_MAX_FRAGMENT_LEN,
            UR_ENCODER_MAX_SEQUENCE_COUNT,
        >::new();
        encoder.start("crypto-psbt", &message, 100);
        for _ in 0..7 {
            decoder.inner.receive(encoder.next_part()).unwrap();
        }
        // The eighth and last part, with the scan's own header but other data.
        let UR::MultiPartDeserialized { ur_type, fragment } =
            encoder.next_part()
        else {
            panic!("the encoder made another kind of part");
        };
        let crafted = UR::MultiPartDeserialized {
            ur_type,
            fragment: Part {
                data: &[0x55; 100],
                ..fragment
            },
        }
        .to_string();
        let mut error = UR_Error {
            kind: UR_ErrorKind::UR_ERROR_KIND_NOT_MULTI_PART,
            message: core::ptr::null(),
            len: 0,
        };
        let mut frames = 0;
        // SAFETY: `crafted` is a live string, and the lock keeps other tests
        // off UR_ERROR.
        assert!(!unsafe {
            ur_decoder_receive(
                decoder,
                crafted.as_ptr(),
                crafted.len(),
                &mut error,
                &mut frames,
            )
        });
        assert!(matches!(error.kind, UR_ErrorKind::UR_ERROR_KIND_OTHER));
        // An empty decoder is how UR2Decoder tells that the scan is over.
        assert!(ur_decoder_is_empty(decoder));

        scan(decoder, &message);
    }

    #[test]
    fn decoding_a_ur_without_a_type_is_unsupported() {
        // A test that failed while holding the lock leaves nothing to undo.
        let _ur_error =
            UR_ERROR_TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        for ur in [
            "ur:/1-1/lpadadadcyaatygsihfpnbutaofnfh",
            "ur:/1-1/lpadadbzcyhewmkomugooeadgdaeadaoaxaaahamatayasbkbdbnbtbabsaoykfptpcaem",
        ] {
            let mut decoder = UR_Decoder {
                inner: HeaplessDecoder::new(),
            };
            let mut error = UR_Error {
                kind: UR_ErrorKind::UR_ERROR_KIND_OTHER,
                message: core::ptr::null(),
                len: 0,
            };
            let mut frames = 0;
            // SAFETY: `ur` is a live string, and the lock keeps other tests
            // off UR_ERROR.
            unsafe {
                assert!(ur_validate(ur.as_ptr(), ur.len()));
                assert!(ur_decoder_receive(
                    &mut decoder,
                    ur.as_ptr(),
                    ur.len(),
                    &mut error,
                    &mut frames,
                ));
            }
            assert!(decoder.inner.is_complete());

            let mut value = UR_Value::Bytes {
                data: core::ptr::null(),
                len: 0,
            };
            assert!(!ur_decoder_decode_message(
                &mut decoder,
                &mut value,
                &mut error
            ));
            assert!(matches!(
                error.kind,
                UR_ErrorKind::UR_ERROR_KIND_UNSUPPORTED
            ));
        }
    }

    #[test]
    fn rejected_metadata_does_not_poison_next_scan() {
        // A test that failed while holding the lock leaves nothing to undo.
        let _ur_error =
            UR_ERROR_TEST_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut decoder = UR_Decoder {
            inner: HeaplessDecoder::new(),
        };
        let fragment = Part {
            sequence: 1,
            sequence_count: 2,
            message_length: 2,
            // The CRC32 of [1, 1], the message it completes below.
            checksum: 0x2fc5_1328,
            data: &[1],
        };
        let serialized = UR::MultiPartDeserialized {
            ur_type: "bytes",
            fragment: fragment.clone(),
        }
        .to_string()
        .replacen("1-2", "1-1", 1);
        let mut error = UR_Error {
            kind: super::super::UR_ErrorKind::UR_ERROR_KIND_OTHER,
            message: core::ptr::null(),
            len: 0,
        };
        let mut frames = 0;
        // SAFETY: `serialized` is a live string, and the lock keeps other
        // tests off UR_ERROR.
        assert!(!unsafe {
            ur_decoder_receive(
                &mut decoder,
                serialized.as_ptr(),
                serialized.len(),
                &mut error,
                &mut frames,
            )
        });
        assert!(decoder.inner.is_empty());
        assert_eq!(decoder.inner.ur_type(), None);
        for sequence in 1..=2 {
            let serialized = UR::MultiPartDeserialized {
                ur_type: "crypto-psbt",
                fragment: Part {
                    sequence,
                    ..fragment.clone()
                },
            }
            .to_string();
            // SAFETY: `serialized` is a live string, and the lock keeps other
            // tests off UR_ERROR.
            assert!(unsafe {
                ur_decoder_receive(
                    &mut decoder,
                    serialized.as_ptr(),
                    serialized.len(),
                    &mut error,
                    &mut frames,
                )
            });
        }
        assert!(decoder.inner.is_complete());
        assert_eq!(decoder.inner.message().unwrap(), Some(&[1, 1][..]));
    }
}
