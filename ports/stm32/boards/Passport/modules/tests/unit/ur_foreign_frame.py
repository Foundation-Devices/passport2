# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# While an animated QR is scanned, a frame of another QR is skipped: it neither ends
# the scan nor goes into it. Scanned on its own, such a frame still fails as before.

from data_codecs.data_decoder import DecodeError
from data_codecs.ur2_codec import UR2Decoder
from foundation import ur

PAYLOAD = bytes([(i * 7 + 3) & 0xff for i in range(600)])


def parts(value, count):
    ur.encoder_start(value, 535)
    return [ur.encoder_next_part() for _ in range(count)]


scan = parts(ur.new_bytes(PAYLOAD), 20)
sequence = scan[0].split('/')[1]
too_big = scan[0].replace('/%s/' % sequence, '/1-200/')
foreign = (
    parts(ur.new_psbt(PAYLOAD), 1)[0],
    # Same type, length and fragment size: only the checksum differs.
    parts(ur.new_bytes(bytes(len(PAYLOAD))), 1)[0],
    parts(ur.new_bytes(b'single part'), 1)[0],
    too_big,
    'Not a UR',
)

decoder = UR2Decoder()
decoder.add_data(scan[0])
frames = decoder.num_frames()
for part in scan[1:]:
    for frame in foreign:
        decoder.add_data(frame)
    assert decoder.num_frames() == frames
    decoder.add_data(part)
    if decoder.is_complete():
        break
assert decoder.is_complete()
assert decoder.decode().unwrap_bytes() == PAYLOAD

for frame, error in (('Not a UR', DecodeError), (too_big, ur.TooBigError)):
    try:
        UR2Decoder().add_data(frame)
    except error:
        pass
    else:
        raise AssertionError(frame)

return_value.write(b'OK')
