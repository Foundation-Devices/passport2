# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# fits_in_ur() decides whether a signed PSBT goes back as a UR. The largest bytes or
# psbt UR it lets through must fit in the encoder, which stops the firmware on a
# message too long for it, and one byte more must not be let through.
#
# Passport's own decoder isn't the reader here: it needs room for the last fragment's
# padding too, so it can't take every message the encoder makes. The wallet decodes.

from data_codecs.ur2_codec import fits_in_ur
from foundation import ur

# A 3-byte CBOR head at this length.
LARGEST = ur.MAX_MESSAGE_LEN - 3
PAYLOAD = bytes([(i * 7 + 3) & 0xff for i in range(LARGEST)])

assert fits_in_ur(PAYLOAD)
assert not fits_in_ur(PAYLOAD + b'\0')
assert fits_in_ur(b'') and fits_in_ur(bytes(23)) and fits_in_ur(bytes(255))

for make, ur_type in ((ur.new_bytes, 'bytes'), (ur.new_psbt, 'crypto-psbt')):
    ur.encoder_start(make(PAYLOAD), 535)
    # The first of many parts: ur:<type>/<sequence>-<count>/<fragment>.
    part = ur.encoder_next_part()
    assert part.startswith('ur:{}/1-'.format(ur_type)), part[:24]

return_value.write(b'OK')
