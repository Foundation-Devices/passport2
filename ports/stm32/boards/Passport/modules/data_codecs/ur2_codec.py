# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# ur2_codec.py
#
# UR 2.0 Codec
#
import math
import re

from .data_encoder import DataEncoder
from .data_decoder import DataDecoder, DecodeError
from .data_sampler import DataSampler
from .qr_type import QRType

from foundation import ur

# Characters a part gains from number 1 to 65535, over 5 hours of animation: 4 digits,
# and 2 bytes of CBOR. The encoder's fragment length leaves room for more.
_PART_NUMBER_GROWTH = 4 + 2 * 2


class UR2Decoder(DataDecoder):
    def __init__(self):
        ur.decoder_clear()
        self.value = None
        self.frames = 0

    def add_data(self, data):
        data = data.lower()

        # Once parts are in, a refused frame is another QR's: the decoder keeps its parts, so skip it.
        try:
            self.frames = ur.decoder_receive(data)
        except ur.NotMultiPartError as exc:
            if ur.decoder_is_empty():
                try:
                    self.value = ur.decode_single_part(data)
                except ur.UnsupportedError as exc:
                    raise exc
                except ur.OtherError as exc:
                    raise DecodeError(str(exc))
        except ur.UnsupportedError as exc:
            raise exc
        except ur.TooBigError as exc:
            if ur.decoder_is_empty():
                raise exc  # Re-raise as ScanQRResult has a method to check it.
        except ur.OtherError as exc:
            if ur.decoder_is_empty():
                raise DecodeError(str(exc))

    def estimated_percent_complete(self):
        if self.value is not None:
            return 100

        return ur.decoder_estimated_percent_complete()

    def is_complete(self):
        if self.value is not None:
            return True

        return ur.decoder_is_complete()

    def decode(self):
        try:
            if self.value is None:
                self.value = ur.decoder_decode_message()
        except ur.OtherError as exc:
            raise DecodeError(str(exc))
        except ur.UnsupportedError as exc:
            raise exc

        return self.value

    def qr_type(self):
        return QRType.UR2

    def num_frames(self):
        return self.frames


def fits_in_ur(data):
    # Whether a bytes or psbt UR of data fits in the largest message the encoder takes.
    # Either one is a CBOR byte string: a head of 1 to 5 bytes, then the data.
    length = len(data)
    if length < 24:
        head = 1
    elif length < 0x100:
        head = 2
    elif length < 0x10000:
        head = 3
    else:
        head = 5
    return head + length <= ur.MAX_MESSAGE_LEN


class UR2Encoder(DataEncoder):
    def encode(self, value, max_fragment_len=200):
        """Initialize the encoder using the given UR data value"""

        ur.encoder_start(value, max_fragment_len)

    def next_part(self):
        """Returns the next part of the UR encoder"""

        return ur.encoder_next_part()

    def max_part_len(self, first_part):
        """Returns the length of the longest part to expect, given the first one"""

        # Parts are "ur:<type>/<number>-<count>/...", with no last one, even when the data
        # fits in one. The number is there in digits, and again in CBOR as two characters
        # per byte.
        return len(first_part) + _PART_NUMBER_GROWTH


class UR2Sampler(DataSampler):
    @classmethod
    def sample(cls, data):
        """
        Check if the given bytes look like UR2 data

        :param bytes data: The bytes to check.
        :return: True if it matches or False if not.
        """

        return ur.validate(data.lower())

    @classmethod
    def min_sample_size(cls):
        """Number of bytes required to successfully recognize this format."""
        return 20
