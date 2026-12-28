""" Python 'utf-7' Codec

Written by Brian Quinlan (brian@sweetapp.com).
"""
import codecs

### Codec APIs

encode = codecs.utf_7_encode

def decode(input, errors='strict'):
    return codecs.utf_7_decode(input, errors, True)

class IncrementalEncoder(codecs.IncrementalEncoder):
    def encode(self, input, final=False):
        return codecs.utf_7_encode(input, self.errors)[0]

# Unterminated Base64 sections are decoded in blocks of this many characters.
# Must be a multiple of 8, as 8 Base64 characters are 3 UTF-16 code units.
_BLOCK_SIZE = 64

class IncrementalDecoder(codecs.BufferedIncrementalDecoder):
    # The length of a Base64 section is not limited, so buffering all of it
    # until its end would take quadratic time (gh-119382).

    def __init__(self, errors='strict'):
        super().__init__(errors)
        # 0 if the buffer does not start inside a Base64 section, otherwise
        # 1 + the number of characters at its start that were already returned
        self._shift_state = 0

    def decode(self, input, final=False):
        data = self.buffer + input
        in_shift = self._shift_state > 0
        returned = max(self._shift_state - 1, 0)
        if in_shift:
            data = b'+' + data
        result, consumed = codecs.utf_7_decode(data, self.errors, final)
        if consumed:
            result = result[returned:]
            data = data[consumed:]
            in_shift = False
            returned = 0
        # Now data is empty or an unterminated section, starting with '+'
        # Split it at the same places for any size of input, as
        # TextIOWrapper.tell() relies on it.  Keep at least one character,
        # as '-' has a different meaning just after '+'.
        start = 9 if returned else 1
        blocks = (len(data) - start - 1) // _BLOCK_SIZE
        if blocks > 0:
            in_shift = True
            end = start + blocks * _BLOCK_SIZE
            result += codecs.utf_7_decode(data[:end] + b'-')[0][returned:]
            returned = 0
            if '\ud800' <= result[-1] <= '\udbff':
                # The other half of the surrogate pair can follow, so keep
                # the last 8 characters
                result = result[:-1]
                end -= 8
                group = b'+' + data[end:end+8] + b'-'
                returned = len(codecs.utf_7_decode(group)[0]) - 1
            data = b'+' + data[end:]
        self.buffer = data[1:] if in_shift else data
        self._shift_state = 1 + returned if in_shift else 0
        return result

    def reset(self):
        super().reset()
        self._shift_state = 0

    def getstate(self):
        return (self.buffer, self._shift_state)

    def setstate(self, state):
        self.buffer, self._shift_state = state

class StreamWriter(codecs.StreamWriter):
    encode = codecs.utf_7_encode

class StreamReader(codecs.StreamReader):
    decode = codecs.utf_7_decode

### encodings module API

def getregentry():
    return codecs.CodecInfo(
        name='utf-7',
        encode=encode,
        decode=decode,
        incrementalencoder=IncrementalEncoder,
        incrementaldecoder=IncrementalDecoder,
        streamreader=StreamReader,
        streamwriter=StreamWriter,
        _expat_decoding_table=False,
    )
