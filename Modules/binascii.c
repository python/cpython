/*
** Routines to represent binary data in ASCII and vice-versa
**
** This module currently supports the following encodings:
** uuencode:
**      each line encodes 45 bytes (except possibly the last)
**      First char encodes (binary) length, rest data
**      each char encodes 6 bits, as follows:
**      binary: 01234567 abcdefgh ijklmnop
**      ascii:  012345 67abcd efghij klmnop
**      ASCII encoding method is "excess-space": 000000 is encoded as ' ', etc.
**      short binary data is zero-extended (so the bits are always in the
**      right place), this does *not* reflect in the length.
** base64:
**      Line breaks are insignificant, but lines are at most 76 chars
**      each char encodes 6 bits, in similar order as uucode/hqx. Encoding
**      is done via a table.
**      Short binary data is filled (in ASCII) with '='.
** hqx:
**      File starts with introductory text, real data starts and ends
**      with colons.
**      Data consists of three similar parts: info, datafork, resourcefork.
**      Each part is protected (at the end) with a 16-bit crc
**      The binary data is run-length encoded, and then ascii-fied:
**      binary: 01234567 abcdefgh ijklmnop
**      ascii:  012345 67abcd efghij klmnop
**      ASCII encoding is table-driven, see the code.
**      Short binary data results in the runt ascii-byte being output with
**      the bits in the right place.
**
** While I was reading dozens of programs that encode or decode the formats
** here (documentation? hihi:-) I have formulated Jansen's Observation:
**
**      Programs that encode binary data in ASCII are written in
**      such a style that they are as unreadable as possible. Devices used
**      include unnecessary global variables, burying important tables
**      in unrelated sourcefiles, putting functions in include files,
**      using seemingly-descriptive variable names for different purposes,
**      calls to empty subroutines and a host of others.
**
** I have attempted to break with this tradition, but I guess that that
** does make the performance sub-optimal. Oh well, too bad...
**
** Jack Jansen, CWI, July 1995.
**
** Added support for quoted-printable encoding, based on rfc 1521 et al
** quoted-printable encoding specifies that non printable characters (anything
** below 32 and above 126) be encoded as =XX where XX is the hexadecimal value
** of the character.  It also specifies some other behavior to enable 8bit data
** in a mail message with little difficulty (maximum line sizes, protecting
** some cases of whitespace, etc).
**
** Brandon Long, September 2001.
*/

#ifndef Py_BUILD_CORE_BUILTIN
#  define Py_BUILD_CORE_MODULE 1
#endif

#include "Python.h"
#include "pycore_long.h"          // _PyLong_DigitValue
#include "pycore_strhex.h"        // _Py_strhex_bytes_with_sep()
#ifdef USE_ZLIB_CRC32
#  include "zlib.h"
#endif
#if (defined(__x86_64__) && defined(__GNUC__)) \
    || (defined(_M_X64) && !defined(_M_ARM64EC))
#  include <tmmintrin.h>          // SSSE3 intrinsics
#  ifdef _MSC_VER
#    include <intrin.h>           // __cpuid()
#  endif
#  define BASE64_HAVE_SSSE3 1
#endif

typedef struct binascii_state {
    PyObject *Error;
    PyObject *Incomplete;
    PyObject *reverse_table_cache;
} binascii_state;

static inline binascii_state *
get_binascii_state(PyObject *module)
{
    return (binascii_state *)PyModule_GetState(module);
}


/* Align to 64 bytes for L1 cache line friendliness */
static const _Py_ALIGNED_DEF(64, unsigned char) table_a2b_base64[] = {
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,62, -1,-1,-1,63,
    52,53,54,55, 56,57,58,59, 60,61,-1,-1, -1,64,-1,-1, /* PAD->64 detected by fast path */
    -1, 0, 1, 2,  3, 4, 5, 6,  7, 8, 9,10, 11,12,13,14,
    15,16,17,18, 19,20,21,22, 23,24,25,-1, -1,-1,-1,-1,
    -1,26,27,28, 29,30,31,32, 33,34,35,36, 37,38,39,40,
    41,42,43,44, 45,46,47,48, 49,50,51,-1, -1,-1,-1,-1,

    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
};

#define BASE64_PAD '='

/* Max binary chunk size; limited only by available memory */
#define BASE64_MAXBIN ((PY_SSIZE_T_MAX - 3) / 2)

/*
 * Fast base64 encoding/decoding helpers.
 *
 * Process complete groups without loop-carried dependencies.
 */

/* Align to 64 bytes for L1 cache line friendliness */
static const _Py_ALIGNED_DEF(64, unsigned char) table_b2a_base64[] =
"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/* Encode 3 bytes into 4 base64 characters. */
static inline void
base64_encode_trio(const unsigned char *in, unsigned char *out,
                   const unsigned char *table)
{
    unsigned int combined = ((unsigned int)in[0] << 16) |
                            ((unsigned int)in[1] << 8) |
                            (unsigned int)in[2];
    out[0] = table[(combined >> 18) & 0x3f];
    out[1] = table[(combined >> 12) & 0x3f];
    out[2] = table[(combined >> 6) & 0x3f];
    out[3] = table[combined & 0x3f];
}

#ifdef BASE64_HAVE_SSSE3
/*
 * SSSE3 base64 kernels for x86-64.  The decoder handles the standard
 * alphabet only.  The encoder takes any alphabet whose first 62 characters
 * are the standard ones, which includes the URL-safe alphabet.
 *
 * PSHUFB serves both as a byte shuffle and as a 16-entry lookup table,
 * which stands in for the per-character table lookups of the scalar code.
 * The method is described in W. Mula and D. Lemire, "Faster Base64 Encoding
 * and Decoding using AVX2 Instructions", ACM TOW 12(3), 2018.
 *
 * Each kernel handles a prefix of its input and returns how much of it was
 * consumed.  The scalar loops finish the rest and remain the reference for
 * behaviour: padding, characters outside the alphabet and errors are never
 * handled here.  Neither kernel reads outside [in, in + in_len) or writes
 * more than the scalar code would for the consumed prefix.
 *
 * SSSE3 is part of x86-64-v2.  A build that does not target it checks the
 * CPU at run time.  GCC and Clang then need a function target attribute to
 * compile the kernels; MSVC accepts the intrinsics as they are.
 */
#  ifdef __SSSE3__
#    define BASE64_SSSE3_TARGET
#    define base64_cpu_has_ssse3() 1
#  else
#    if defined(__GNUC__) || defined(__clang__)
#      define BASE64_SSSE3_TARGET __attribute__((target("ssse3")))
#    else
#      define BASE64_SSSE3_TARGET
#    endif
#    ifdef _MSC_VER
/* 0 until CPUID has been asked, then 1 if the CPU has SSSE3 and -1 if not.
 * __builtin_cpu_supports() is not used with the MSVC runtime, including by
 * clang-cl, since it needs support from the compiler's runtime library. */
static int base64_ssse3_state;

static inline int
base64_cpu_has_ssse3(void)
{
    int state = _Py_atomic_load_int_relaxed(&base64_ssse3_state);
    if (state == 0) {
        int info[4];
        __cpuid(info, 1);
        state = (info[2] & (1 << 9)) ? 1 : -1;      // ECX bit 9: SSSE3
        _Py_atomic_store_int_relaxed(&base64_ssse3_state, state);
    }
    return state > 0;
}
#    else
#      define base64_cpu_has_ssse3() __builtin_cpu_supports("ssse3")
#    endif
#  endif

/* Encode groups of 12 bytes into 16 characters.  Every step loads 16
 * bytes, so at least the last 4 bytes of the input are left to the caller.
 * Returns the number of bytes consumed.
 */
BASE64_SSSE3_TARGET static Py_ssize_t
base64_encode_ssse3(const unsigned char *in, Py_ssize_t in_len,
                    unsigned char *out, const unsigned char *table)
{
    /* Put each group [b0 b1 b2] in a 32-bit lane as [b1 b0 b2 b1], so
     * that every 6-bit field lies within one 16-bit half of the lane. */
    const __m128i spread = _mm_setr_epi8(
        1, 0, 2, 1, 4, 3, 5, 4, 7, 6, 8, 7, 10, 9, 11, 10);
    /* The difference between a character and its 6-bit value.  The index
     * is 13 for 0..25 (A-Z), 0 for 26..51 (a-z), 1..10 for 52..61 (0-9),
     * 11 for 62 and 12 for 63.  The last two entries depend on the
     * alphabet and are filled in below. */
    const __m128i fixed_offsets = _mm_setr_epi8(
        'a' - 26, '0' - 52, '0' - 52, '0' - 52, '0' - 52, '0' - 52,
        '0' - 52, '0' - 52, '0' - 52, '0' - 52, '0' - 52, 0, 0, 'A', 0, 0);
    int last = (unsigned char)(table[62] - 62)
               | ((unsigned char)(table[63] - 63) << 8);
    const __m128i offsets = _mm_or_si128(
        fixed_offsets, _mm_slli_si128(_mm_cvtsi32_si128(last), 11));
    Py_ssize_t done = 0;

    for (; in_len - done >= 16; done += 12, out += 16) {
        __m128i x = _mm_loadu_si128((const __m128i *)(in + done));
        x = _mm_shuffle_epi8(x, spread);
        /* Move each 6-bit field into a byte of its own.  A multiply shifts
         * the two 16-bit halves of a lane by different amounts: the high
         * product shifts right by 10 and 6, the low one left by 4 and 8. */
        __m128i ac = _mm_mulhi_epu16(
            _mm_and_si128(x, _mm_set1_epi32(0x0fc0fc00)),
            _mm_set1_epi32(0x04000040));
        __m128i bd = _mm_mullo_epi16(
            _mm_and_si128(x, _mm_set1_epi32(0x003f03f0)),
            _mm_set1_epi32(0x01000010));
        __m128i v = _mm_or_si128(ac, bd);
        __m128i idx = _mm_subs_epu8(v, _mm_set1_epi8(51));
        __m128i upper = _mm_cmpgt_epi8(_mm_set1_epi8(26), v);
        idx = _mm_or_si128(idx, _mm_and_si128(upper, _mm_set1_epi8(13)));
        v = _mm_add_epi8(v, _mm_shuffle_epi8(offsets, idx));
        _mm_storeu_si128((__m128i *)out, v);
    }
    return done;
}

/* Decode blocks of 16 characters into 12 bytes.  Stops before the first
 * block containing a character outside the alphabet, which is left for the
 * caller to deal with.  Returns the number of characters consumed.
 */
BASE64_SSSE3_TARGET static Py_ssize_t
base64_decode_ssse3(const unsigned char *in, Py_ssize_t in_len,
                    unsigned char *out)
{
    /* A character is in the alphabet iff the entries selected by its low
     * and high nibbles have no bit in common. */
    const __m128i lut_lo = _mm_setr_epi8(
        0x15, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x11,
        0x11, 0x11, 0x13, 0x1a, 0x1b, 0x1b, 0x1b, 0x1a);
    const __m128i lut_hi = _mm_setr_epi8(
        0x10, 0x10, 0x01, 0x02, 0x04, 0x08, 0x04, 0x08,
        0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x10);
    /* The difference between a 6-bit value and its character, indexed by
     * the high nibble.  '/' shares its high nibble with '+' and uses
     * index 1 instead. */
    const __m128i lut_roll = _mm_setr_epi8(
        0, 16, 19, 4, -65, -65, -71, -71, 0, 0, 0, 0, 0, 0, 0, 0);
    /* Reverse the low 3 bytes of each 32-bit lane and drop the fourth. */
    const __m128i pack = _mm_setr_epi8(
        2, 1, 0, 6, 5, 4, 10, 9, 8, 14, 13, 12, -1, -1, -1, -1);
    const __m128i nibble = _mm_set1_epi8(0x0f);
    Py_ssize_t done = 0;

    for (; in_len - done >= 16; done += 16, out += 12) {
        __m128i x = _mm_loadu_si128((const __m128i *)(in + done));
        __m128i lo = _mm_and_si128(x, nibble);
        __m128i hi = _mm_and_si128(_mm_srli_epi32(x, 4), nibble);
        __m128i bad = _mm_and_si128(_mm_shuffle_epi8(lut_lo, lo),
                                    _mm_shuffle_epi8(lut_hi, hi));
        if (_mm_movemask_epi8(_mm_cmpgt_epi8(bad, _mm_setzero_si128()))) {
            break;
        }
        /* The comparison gives -1 for '/', which turns its index 2 into 1. */
        __m128i slash = _mm_cmpeq_epi8(x, _mm_set1_epi8('/'));
        x = _mm_add_epi8(x, _mm_shuffle_epi8(lut_roll,
                                             _mm_add_epi8(hi, slash)));
        /* Merge the 6-bit values pairwise into 12 bits, then 24 bits. */
        x = _mm_maddubs_epi16(x, _mm_set1_epi32(0x01400140));
        x = _mm_madd_epi16(x, _mm_set1_epi32(0x00011000));
        x = _mm_shuffle_epi8(x, pack);
        /* Store exactly 12 bytes. */
        _mm_storel_epi64((__m128i *)out, x);
        int last = _mm_cvtsi128_si32(_mm_srli_si128(x, 8));
        memcpy(out + 8, &last, 4);
    }
    return done;
}
#endif /* BASE64_HAVE_SSSE3 */

/* Encode multiple complete 3-byte groups.
 * Returns the number of input bytes processed (always a multiple of 3).
 */
static inline Py_ssize_t
base64_encode_fast(const unsigned char *in, Py_ssize_t in_len,
                   unsigned char *out, const unsigned char *table)
{
    Py_ssize_t done = 0;
#ifdef BASE64_HAVE_SSSE3
    if (in_len >= 16
        && (table == table_b2a_base64
            || memcmp(table, table_b2a_base64, 62) == 0)
        && base64_cpu_has_ssse3())
    {
        done = base64_encode_ssse3(in, in_len, out, table);
        in += done;
        out += done / 3 * 4;
        in_len -= done;
    }
#endif

    Py_ssize_t n_trios = in_len / 3;
    const unsigned char *in_end = in + n_trios * 3;

    while (in < in_end) {
        base64_encode_trio(in, out, table);
        in += 3;
        out += 4;
    }

    return done + n_trios * 3;
}

/* Decode 4 base64 characters into 3 bytes.
 * Returns 1 on success, 0 if any character is invalid.
 */
static inline int
base64_decode_quad(const unsigned char *in, unsigned char *out,
                   const unsigned char *table)
{
    unsigned char v0 = table[in[0]];
    unsigned char v1 = table[in[1]];
    unsigned char v2 = table[in[2]];
    unsigned char v3 = table[in[3]];

    if ((v0 | v1 | v2 | v3) & 0xc0) {
        return 0;
    }

    out[0] = (v0 << 2) | (v1 >> 4);
    out[1] = (v1 << 4) | (v2 >> 2);
    out[2] = (v2 << 6) | v3;
    return 1;
}

/* Decode multiple complete 4-character groups (no padding allowed).
 * Returns the number of input characters processed.
 * Stops at the first invalid character, padding, or incomplete group.
 */
static inline Py_ssize_t
base64_decode_fast(const unsigned char *in, Py_ssize_t in_len,
                   unsigned char *out, const unsigned char *table)
{
    Py_ssize_t done = 0;
#ifdef BASE64_HAVE_SSSE3
    if (table == table_a2b_base64 && in_len >= 16 && base64_cpu_has_ssse3()) {
        done = base64_decode_ssse3(in, in_len, out);
        in += done;
        out += done / 4 * 3;
        in_len -= done;
    }
#endif

    Py_ssize_t n_quads = in_len / 4;
    Py_ssize_t i;

    for (i = 0; i < n_quads; i++) {
        if (!base64_decode_quad(in + i * 4, out + i * 3, table)) {
            break;
        }
    }

    return done + i * 4;
}


static const _Py_ALIGNED_DEF(64, unsigned char) table_a2b_base85[] = {
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,62,-1,63, 64,65,66,-1, 67,68,69,70, -1,71,-1,-1,
     0, 1, 2, 3,  4, 5, 6, 7,  8, 9,-1,72, 73,74,75,76,
    77,10,11,12, 13,14,15,16, 17,18,19,20, 21,22,23,24,
    25,26,27,28, 29,30,31,32, 33,34,35,-1, -1,-1,78,79,
    80,36,37,38, 39,40,41,42, 43,44,45,46, 47,48,49,50,
    51,52,53,54, 55,56,57,58, 59,60,61,81, 82,83,84,-1,

    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
};

static const _Py_ALIGNED_DEF(64, unsigned char) table_a2b_base85_a85[] = {
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1, 0, 1, 2,  3, 4, 5, 6,  7, 8, 9,10, 11,12,13,14,
    15,16,17,18, 19,20,21,22, 23,24,25,26, 27,28,29,30,
    31,32,33,34, 35,36,37,38, 39,40,41,42, 43,44,45,46,
    47,48,49,50, 51,52,53,54, 55,56,57,58, 59,60,61,62,
    63,64,65,66, 67,68,69,70, 71,72,73,74, 75,76,77,78,
    79,80,81,82, 83,84,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,

    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
};

static const _Py_ALIGNED_DEF(64, unsigned char) table_b2a_base85[] =
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" \
    "abcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~";

static const _Py_ALIGNED_DEF(64, unsigned char) table_b2a_base85_a85[]  =
    "!\"#$%&\'()*+,-./0123456789:;<=>?@" \
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstu";


#define BASE85_A85_PREFIX '<'
#define BASE85_A85_AFFIX '~'
#define BASE85_A85_SUFFIX '>'
#define BASE85_A85_Z 0x00000000
#define BASE85_A85_Y 0x20202020

/* 85**0 through 85**4, used for canonical encoding checks. */
static const uint32_t pow85[] = {1, 85, 7225, 614125, 52200625};


static const _Py_ALIGNED_DEF(64, unsigned char) table_a2b_base32[] = {
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,26,27, 28,29,30,31, -1,-1,-1,-1, -1,-1,-1,-1,
    -1, 0, 1, 2,  3, 4, 5, 6,  7, 8, 9,10, 11,12,13,14,
    15,16,17,18, 19,20,21,22, 23,24,25,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,

    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
    -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1, -1,-1,-1,-1,
};

static const _Py_ALIGNED_DEF(64, unsigned char) table_b2a_base32[] =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

#define BASE32_PAD '='

/*
 * Fast base32 encoding/decoding helpers.
 *
 * Analogous to the helpers for base64.
 */

/* Encode 5 bytes into 8 base32 characters. */
static inline void
base32_encode_quint(const unsigned char *in, unsigned char *out,
                    const unsigned char table[])
{
    uint64_t combined = ((uint64_t)in[0] << 32) |
                        ((uint64_t)in[1] << 24) |
                        ((uint64_t)in[2] << 16) |
                        ((uint64_t)in[3] << 8) |
                         (uint64_t)in[4];
    out[0] = table[(combined >> 35) & 0x1f];
    out[1] = table[(combined >> 30) & 0x1f];
    out[2] = table[(combined >> 25) & 0x1f];
    out[3] = table[(combined >> 20) & 0x1f];
    out[4] = table[(combined >> 15) & 0x1f];
    out[5] = table[(combined >> 10) & 0x1f];
    out[6] = table[(combined >> 5) & 0x1f];
    out[7] = table[combined & 0x1f];
}

/*
 * Encode multiple complete 5-byte groups.
 * Returns the number of input bytes processed (always a multiple of 5).
 */
static inline Py_ssize_t
base32_encode_fast(const unsigned char *in, Py_ssize_t in_len,
                   unsigned char *out, const unsigned char table[])
{
    Py_ssize_t n_quints = in_len / 5;
    const unsigned char *in_end = in + n_quints * 5;

    while (in < in_end) {
        base32_encode_quint(in, out, table);
        in += 5;
        out += 8;
    }

    return n_quints * 5;
}

/*
 * Decode 8 base32 characters into 5 bytes.
 * Returns 1 on success, 0 if any character is invalid.
 */
static inline int
base32_decode_octa(const unsigned char *in, unsigned char *out,
                   const unsigned char table[])
{
    unsigned char v0 = table[in[0]];
    unsigned char v1 = table[in[1]];
    unsigned char v2 = table[in[2]];
    unsigned char v3 = table[in[3]];
    unsigned char v4 = table[in[4]];
    unsigned char v5 = table[in[5]];
    unsigned char v6 = table[in[6]];
    unsigned char v7 = table[in[7]];

    if ((v0 | v1 | v2 | v3 | v4 | v5 | v6 | v7) & 0xe0) {
        return 0;
    }

    out[0] = (v0 << 3) | (v1 >> 2);
    out[1] = (v1 << 6) | (v2 << 1) | (v3 >> 4);
    out[2] = (v3 << 4) | (v4 >> 1);
    out[3] = (v4 << 7) | (v5 << 2) | (v6 >> 3);
    out[4] = (v6 << 5) | v7;
    return 1;
}

/*
 * Decode multiple complete 8-character groups (no padding allowed).
 * Returns the number of input characters processed.
 * Stops at the first invalid character, padding, or incomplete group.
 */
static inline Py_ssize_t
base32_decode_fast(const unsigned char *in, Py_ssize_t in_len,
                   unsigned char *out, const unsigned char table[])
{
    Py_ssize_t n_quints = in_len / 8;
    Py_ssize_t i;

    for (i = 0; i < n_quints; i++) {
        if (!base32_decode_octa(in + i * 8, out + i * 5, table)) {
            break;
        }
    }

    return i * 8;
}


static const unsigned short crctab_hqx[256] = {
    0x0000, 0x1021, 0x2042, 0x3063, 0x4084, 0x50a5, 0x60c6, 0x70e7,
    0x8108, 0x9129, 0xa14a, 0xb16b, 0xc18c, 0xd1ad, 0xe1ce, 0xf1ef,
    0x1231, 0x0210, 0x3273, 0x2252, 0x52b5, 0x4294, 0x72f7, 0x62d6,
    0x9339, 0x8318, 0xb37b, 0xa35a, 0xd3bd, 0xc39c, 0xf3ff, 0xe3de,
    0x2462, 0x3443, 0x0420, 0x1401, 0x64e6, 0x74c7, 0x44a4, 0x5485,
    0xa56a, 0xb54b, 0x8528, 0x9509, 0xe5ee, 0xf5cf, 0xc5ac, 0xd58d,
    0x3653, 0x2672, 0x1611, 0x0630, 0x76d7, 0x66f6, 0x5695, 0x46b4,
    0xb75b, 0xa77a, 0x9719, 0x8738, 0xf7df, 0xe7fe, 0xd79d, 0xc7bc,
    0x48c4, 0x58e5, 0x6886, 0x78a7, 0x0840, 0x1861, 0x2802, 0x3823,
    0xc9cc, 0xd9ed, 0xe98e, 0xf9af, 0x8948, 0x9969, 0xa90a, 0xb92b,
    0x5af5, 0x4ad4, 0x7ab7, 0x6a96, 0x1a71, 0x0a50, 0x3a33, 0x2a12,
    0xdbfd, 0xcbdc, 0xfbbf, 0xeb9e, 0x9b79, 0x8b58, 0xbb3b, 0xab1a,
    0x6ca6, 0x7c87, 0x4ce4, 0x5cc5, 0x2c22, 0x3c03, 0x0c60, 0x1c41,
    0xedae, 0xfd8f, 0xcdec, 0xddcd, 0xad2a, 0xbd0b, 0x8d68, 0x9d49,
    0x7e97, 0x6eb6, 0x5ed5, 0x4ef4, 0x3e13, 0x2e32, 0x1e51, 0x0e70,
    0xff9f, 0xefbe, 0xdfdd, 0xcffc, 0xbf1b, 0xaf3a, 0x9f59, 0x8f78,
    0x9188, 0x81a9, 0xb1ca, 0xa1eb, 0xd10c, 0xc12d, 0xf14e, 0xe16f,
    0x1080, 0x00a1, 0x30c2, 0x20e3, 0x5004, 0x4025, 0x7046, 0x6067,
    0x83b9, 0x9398, 0xa3fb, 0xb3da, 0xc33d, 0xd31c, 0xe37f, 0xf35e,
    0x02b1, 0x1290, 0x22f3, 0x32d2, 0x4235, 0x5214, 0x6277, 0x7256,
    0xb5ea, 0xa5cb, 0x95a8, 0x8589, 0xf56e, 0xe54f, 0xd52c, 0xc50d,
    0x34e2, 0x24c3, 0x14a0, 0x0481, 0x7466, 0x6447, 0x5424, 0x4405,
    0xa7db, 0xb7fa, 0x8799, 0x97b8, 0xe75f, 0xf77e, 0xc71d, 0xd73c,
    0x26d3, 0x36f2, 0x0691, 0x16b0, 0x6657, 0x7676, 0x4615, 0x5634,
    0xd94c, 0xc96d, 0xf90e, 0xe92f, 0x99c8, 0x89e9, 0xb98a, 0xa9ab,
    0x5844, 0x4865, 0x7806, 0x6827, 0x18c0, 0x08e1, 0x3882, 0x28a3,
    0xcb7d, 0xdb5c, 0xeb3f, 0xfb1e, 0x8bf9, 0x9bd8, 0xabbb, 0xbb9a,
    0x4a75, 0x5a54, 0x6a37, 0x7a16, 0x0af1, 0x1ad0, 0x2ab3, 0x3a92,
    0xfd2e, 0xed0f, 0xdd6c, 0xcd4d, 0xbdaa, 0xad8b, 0x9de8, 0x8dc9,
    0x7c26, 0x6c07, 0x5c64, 0x4c45, 0x3ca2, 0x2c83, 0x1ce0, 0x0cc1,
    0xef1f, 0xff3e, 0xcf5d, 0xdf7c, 0xaf9b, 0xbfba, 0x8fd9, 0x9ff8,
    0x6e17, 0x7e36, 0x4e55, 0x5e74, 0x2e93, 0x3eb2, 0x0ed1, 0x1ef0,
};

/*[clinic input]
module binascii
[clinic start generated code]*/
/*[clinic end generated code: output=da39a3ee5e6b4b0d input=de89fb46bcaf3fec]*/

/*[python input]

class ascii_buffer_converter(CConverter):
    type = 'Py_buffer'
    converter = 'ascii_buffer_converter'
    impl_by_reference = True
    c_default = "{NULL, NULL}"

    def cleanup(self):
        name = self.name
        return "".join(["if (", name, ".obj)\n   PyBuffer_Release(&", name, ");\n"])

[python start generated code]*/
/*[python end generated code: output=da39a3ee5e6b4b0d input=3eb7b63610da92cd]*/

static int
ascii_buffer_converter(PyObject *arg, Py_buffer *buf)
{
    if (arg == NULL) {
        PyBuffer_Release(buf);
        return 1;
    }
    if (PyUnicode_Check(arg)) {
        if (!PyUnicode_IS_ASCII(arg)) {
            PyErr_SetString(PyExc_ValueError,
                            "string argument should contain only ASCII characters");
            return 0;
        }
        assert(PyUnicode_KIND(arg) == PyUnicode_1BYTE_KIND);
        buf->buf = (void *) PyUnicode_1BYTE_DATA(arg);
        buf->len = PyUnicode_GET_LENGTH(arg);
        buf->obj = NULL;
        return 1;
    }
    if (PyObject_GetBuffer(arg, buf, PyBUF_SIMPLE) != 0) {
        PyErr_Format(PyExc_TypeError,
                     "argument should be bytes, buffer or ASCII string, "
                     "not '%.100s'", Py_TYPE(arg)->tp_name);
        return 0;
    }
    assert(PyBuffer_IsContiguous(buf, 'C'));
    return Py_CLEANUP_SUPPORTED;
}

/* The function inserts '\n' each width characters, moving the data right.
 * It assumes that we allocated enough space for all of the newlines in data.
 * Returns the size of the data including the newlines.
 */
static Py_ssize_t
wraplines(unsigned char *data, Py_ssize_t size, size_t width)
{
    if ((size_t)size <= width) {
        return size;
    }
    unsigned char *src = data + size;
    Py_ssize_t newlines = (size - 1) / width;
    Py_ssize_t line_len = size - newlines * width;
    size += newlines;
    unsigned char *dst = data + size;

    while ((src -= line_len) != data) {
        dst -= line_len;
        memmove(dst, src, line_len);
        *--dst = '\n';
        line_len = width;
    }
    assert(dst == data + width);
    return size;
}

#include "clinic/binascii.c.h"

/*[clinic input]
binascii.a2b_uu

    data: ascii_buffer
    /

Decode a line of uuencoded data.
[clinic start generated code]*/

static PyObject *
binascii_a2b_uu_impl(PyObject *module, Py_buffer *data)
/*[clinic end generated code: output=e027f8e0b0598742 input=7cafeaf73df63d1c]*/
{
    const unsigned char *ascii_data;
    int leftbits = 0;
    unsigned char this_ch;
    unsigned int leftchar = 0;
    Py_ssize_t ascii_len, bin_len;
    binascii_state *state;

    ascii_data = data->buf;
    ascii_len = data->len;

    assert(ascii_len >= 0);

    /* First byte: binary data length (in bytes) */
    if (ascii_len == 0) {
        state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "Missing length byte");
        return NULL;
    }
    bin_len = (*ascii_data++ - ' ') & 077;
    ascii_len--;

    /* Allocate the buffer */
    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

    for( ; bin_len > 0 ; ascii_len--, ascii_data++ ) {
        /* XXX is it really best to add NULs if there's no more data */
        this_ch = (ascii_len > 0) ? *ascii_data : 0;
        if ( this_ch == '\n' || this_ch == '\r' || ascii_len <= 0) {
            /*
            ** Whitespace. Assume some spaces got eaten at
            ** end-of-line. (We check this later)
            */
            this_ch = 0;
        } else {
            /* Check the character for legality
            ** The 64 in stead of the expected 63 is because
            ** there are a few uuencodes out there that use
            ** '`' as zero instead of space.
            */
            if ( this_ch < ' ' || this_ch > (' ' + 64)) {
                state = get_binascii_state(module);
                if (state == NULL) {
                    goto error;
                }
                PyErr_SetString(state->Error, "Illegal char");
                goto error;
            }
            this_ch = (this_ch - ' ') & 077;
        }
        /*
        ** Shift it in on the low end, and see if there's
        ** a byte ready for output.
        */
        leftchar = (leftchar << 6) | (this_ch);
        leftbits += 6;
        if ( leftbits >= 8 ) {
            leftbits -= 8;
            *bin_data++ = (leftchar >> leftbits) & 0xff;
            leftchar &= ((1 << leftbits) - 1);
            bin_len--;
        }
    }
    /*
    ** Finally, check that if there's anything left on the line
    ** that it's whitespace only.
    */
    while( ascii_len-- > 0 ) {
        this_ch = *ascii_data++;
        /* Extra '`' may be written as padding in some cases */
        if ( this_ch != ' ' && this_ch != ' '+64 &&
             this_ch != '\n' && this_ch != '\r' ) {
            state = get_binascii_state(module);
            if (state == NULL) {
                goto error;
            }
            PyErr_SetString(state->Error, "Trailing garbage");
            goto error;
        }
    }
    return PyBytesWriter_Finish(writer);

error:
    PyBytesWriter_Discard(writer);
    return NULL;
}

/*[clinic input]
binascii.b2a_uu

    data: Py_buffer
    /
    *
    backtick: bool = False

Uuencode line of data.
[clinic start generated code]*/

static PyObject *
binascii_b2a_uu_impl(PyObject *module, Py_buffer *data, int backtick)
/*[clinic end generated code: output=b1b99de62d9bbeb8 input=beb27822241095cd]*/
{
    const unsigned char *bin_data;
    int leftbits = 0;
    unsigned char this_ch;
    unsigned int leftchar = 0;
    binascii_state *state;
    Py_ssize_t bin_len;

    bin_data = data->buf;
    bin_len = data->len;
    if ( bin_len > 45 ) {
        /* The 45 is a limit that appears in all uuencode's */
        state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "At most 45 bytes at once");
        return NULL;
    }

    /* We're lazy and allocate to much (fixed up later) */
    Py_ssize_t out_len = 2 + (bin_len + 2) / 3 * 4;
    PyBytesWriter *writer = PyBytesWriter_Create(out_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *ascii_data = PyBytesWriter_GetData(writer);

    /* Store the length */
    if (backtick && !bin_len)
        *ascii_data++ = '`';
    else
        *ascii_data++ = ' ' + (unsigned char)bin_len;

    for( ; bin_len > 0 || leftbits != 0 ; bin_len--, bin_data++ ) {
        /* Shift the data (or padding) into our buffer */
        if ( bin_len > 0 )              /* Data */
            leftchar = (leftchar << 8) | *bin_data;
        else                            /* Padding */
            leftchar <<= 8;
        leftbits += 8;

        /* See if there are 6-bit groups ready */
        while ( leftbits >= 6 ) {
            this_ch = (leftchar >> (leftbits-6)) & 0x3f;
            leftbits -= 6;
            if (backtick && !this_ch)
                *ascii_data++ = '`';
            else
                *ascii_data++ = this_ch + ' ';
        }
    }
    *ascii_data++ = '\n';       /* Append a courtesy newline */

    return PyBytesWriter_FinishWithPointer(writer, ascii_data);
}

static PyObject *
get_reverse_table(binascii_state *state, PyObject *alphabet, int size, int padchar)
{
    PyObject *reverse_table;
    if (state == NULL) {
        return NULL;
    }
    if (PyBytes_GET_SIZE(alphabet) != size) {
        PyErr_Format(PyExc_ValueError, "alphabet must have length %d", size);
        return NULL;
    }
    if (PyDict_GetItemRef(state->reverse_table_cache, alphabet, &reverse_table) < 0) {
        return NULL;
    }
    if (reverse_table == NULL) {
        unsigned char out[256];
        memset(out, (unsigned char)-1, 256);
        const unsigned char *in = (const unsigned char *)PyBytes_AS_STRING(alphabet);
        for (int i = 0; i < size; i++) {
            out[in[i]] = i;
        }
        if (padchar >= 0) {
            assert(padchar < 256);
            out[padchar] = size;
        }
        reverse_table = PyBytes_FromStringAndSize((char *)out, 256);
        if (reverse_table == NULL) {
            return NULL;
        }
        if (PyDict_SetItem(state->reverse_table_cache, alphabet, reverse_table) < 0) {
            Py_DECREF(reverse_table);
            return NULL;
        }
    }
    else {
        if (!PyBytes_Check(reverse_table)
            || PyBytes_GET_SIZE(reverse_table) != 256)
        {
            PyErr_SetString(PyExc_RuntimeError, "Broken binascii cache");
            Py_DECREF(reverse_table);
            return NULL;
        }
    }
    return reverse_table;
}

typedef unsigned char ignorecache_t[32];

static int
ignorechar(unsigned char c, const Py_buffer *ignorechars,
           ignorecache_t ignorecache)
{
    if (ignorechars == NULL) {
        return 0;
    }
    if (ignorecache[c >> 3] & (1 << (c & 7))) {
        return 1;
    }
    if (memchr(ignorechars->buf, c, ignorechars->len)) {
        ignorecache[c >> 3] |= 1 << (c & 7);
        return 1;
    }
    return 0;
}

/*[clinic input]
binascii.a2b_base64

    data: ascii_buffer
    /
    *
    strict_mode: bool(c_default="-1", py_default="<unrepresentable>") = False
        When set to true, bytes that are not part of the base64 standard are
        not allowed.  The same applies to excess data after padding (= / ==).
        Set to True by default if ignorechars is specified, False otherwise.
    padded: bool = True
        When set to false, padding in input is not required.
    alphabet: PyBytesObject(c_default="NULL") = BASE64_ALPHABET
    ignorechars: Py_buffer = NULL
        A byte string containing characters to ignore from the input when
        strict_mode is true.
    canonical: bool = False
        When set to true, reject non-zero padding bits per RFC 4648 section 3.5.

Decode a line of base64 data.
[clinic start generated code]*/

static PyObject *
binascii_a2b_base64_impl(PyObject *module, Py_buffer *data, int strict_mode,
                         int padded, PyBytesObject *alphabet,
                         Py_buffer *ignorechars, int canonical)
/*[clinic end generated code: output=77c46dcbf4239527 input=c99096d071deeec8]*/
{
    assert(data->len >= 0);

    const unsigned char *ascii_data = data->buf;
    size_t ascii_len = data->len;
    binascii_state *state = NULL;
    PyObject *table_obj = NULL;
    const unsigned char *table_a2b = table_a2b_base64;

    if (strict_mode == -1) {
        strict_mode = (ignorechars->buf != NULL);
    }
    if (!strict_mode || ignorechars->buf == NULL || ignorechars->len == 0) {
        ignorechars = NULL;
    }
    ignorecache_t ignorecache;
    if (ignorechars != NULL) {
        memset(ignorecache, 0, sizeof(ignorecache));
    }

    if (alphabet != NULL) {
        state = get_binascii_state(module);
        table_obj = get_reverse_table(state, (PyObject *)alphabet, 64, BASE64_PAD);
        if (table_obj == NULL) {
            return NULL;
        }
        table_a2b = (const unsigned char *)PyBytes_AS_STRING(table_obj);
    }

    /* Allocate the buffer */
    Py_ssize_t bin_len = ((ascii_len+3)/4)*3; /* Upper bound, corrected later */
    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        Py_XDECREF(table_obj);
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

fastpath:
    /* Fast path: use optimized decoder for complete quads.
     * This works for both strict and non-strict mode for valid input.
     * The fast path stops at padding, invalid chars, or incomplete groups.
     */
    if (ascii_len >= 4) {
        Py_ssize_t fast_chars = base64_decode_fast(ascii_data, (Py_ssize_t)ascii_len,
                                                   bin_data, table_a2b);
        if (fast_chars > 0) {
            ascii_data += fast_chars;
            ascii_len -= fast_chars;
            bin_data += (fast_chars / 4) * 3;
        }
    }

    /* Slow path: handle remaining input (padding, invalid chars, partial groups) */
    int quad_pos = 0;
    unsigned char leftchar = 0;
    int pads = 0;
    for (; ascii_len; ascii_data++, ascii_len--) {
        unsigned char this_ch = *ascii_data;

        /* Check for pad sequences and ignore
        ** the invalid ones.
        */
        if (padded && this_ch == BASE64_PAD) {
            pads++;
            if (quad_pos >= 2 && quad_pos + pads <= 4) {
                continue;
            }
            // See RFC 4648, section 3.3: "specifications MAY ignore the
            // pad character, "=", treating it as non-alphabet data, if
            // it is present before the end of the encoded data" and
            // "the excess pad characters MAY also be ignored."
            if (!strict_mode || ignorechar(BASE64_PAD, ignorechars, ignorecache)) {
                continue;
            }
            if (quad_pos == 1) {
                /* Set an error below. */
                break;
            }
            state = get_binascii_state(module);
            if (state) {
                unsigned char *bin_data_start = PyBytesWriter_GetData(writer);
                PyErr_SetString(state->Error,
                                (quad_pos == 0 && bin_data == bin_data_start)
                                ? "Leading padding not allowed"
                                : "Excess padding not allowed");
            }
            goto error_end;
        }

        unsigned char v = table_a2b[this_ch];
        if (v >= 64) {
            // See RFC 4648, section 3.3.
            if (strict_mode && !ignorechar(this_ch, ignorechars, ignorecache)) {
                state = get_binascii_state(module);
                if (state) {
                    PyErr_SetString(state->Error,
                                    (this_ch == BASE64_PAD)
                                    ? "Padding not allowed"
                                    : "Only base64 data is allowed");
                }
                goto error_end;
            }
            continue;
        }

        // Characters that are not '=', in the middle of the padding, are
        // not allowed (except when they are). See RFC 4648, section 3.3.
        if (pads && strict_mode &&
            !ignorechar(BASE64_PAD, ignorechars, ignorecache))
        {
            state = get_binascii_state(module);
            if (state) {
                PyErr_SetString(state->Error, (quad_pos + pads == 4)
                    ? "Excess data after padding"
                    : "Discontinuous padding not allowed");
            }
            goto error_end;
        }
        pads = 0;

        switch (quad_pos) {
            case 0:
                quad_pos = 1;
                leftchar = v;
                break;
            case 1:
                quad_pos = 2;
                *bin_data++ = (leftchar << 2) | (v >> 4);
                leftchar = v & 0x0f;
                break;
            case 2:
                quad_pos = 3;
                *bin_data++ = (leftchar << 4) | (v >> 2);
                leftchar = v & 0x03;
                break;
            case 3:
                quad_pos = 0;
                *bin_data++ = (leftchar << 6) | (v);
                leftchar = 0;
                ascii_data++;
                ascii_len--;
                goto fastpath;
        }
    }

    if (quad_pos == 1) {
        /* There is exactly one extra valid, non-padding, base64 character.
        ** This is an invalid length, as there is no possible input that
        ** could encoded into such a base64 string.
        */
        state = get_binascii_state(module);
        if (state) {
            unsigned char *bin_data_start = PyBytesWriter_GetData(writer);
            PyErr_Format(state->Error,
                         "Invalid base64-encoded string: "
                         "number of data characters (%zd) cannot be 1 more "
                         "than a multiple of 4",
                         (bin_data - bin_data_start) / 3 * 4 + 1);
        }
        goto error_end;
    }

    if (padded && quad_pos != 0 && quad_pos + pads < 4) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Incorrect padding");
        }
        goto error_end;
    }

    /* https://datatracker.ietf.org/doc/html/rfc4648.html#section-3.5
     * Decoders MAY reject non-zero padding bits. */
    if (canonical && leftchar != 0) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Non-zero padding bits");
        }
        goto error_end;
    }

    Py_XDECREF(table_obj);
    return PyBytesWriter_FinishWithPointer(writer, bin_data);

error_end:
    Py_XDECREF(table_obj);
    PyBytesWriter_Discard(writer);
    return NULL;
}


/*[clinic input]
binascii.b2a_base64

    data: Py_buffer
    /
    *
    padded: bool = True
        When set to false, omit padding in the output.
    wrapcol: size_t = 0
    newline: bool = True
    alphabet: Py_buffer(c_default="{NULL, NULL}") = BASE64_ALPHABET

Base64-code line of data.
[clinic start generated code]*/

static PyObject *
binascii_b2a_base64_impl(PyObject *module, Py_buffer *data, int padded,
                         size_t wrapcol, int newline, Py_buffer *alphabet)
/*[clinic end generated code: output=a2057b906dc201ab input=cfa33ad73051d3f7]*/
{
    const unsigned char *table_b2a = table_b2a_base64;
    const unsigned char *bin_data = data->buf;
    Py_ssize_t bin_len = data->len;
    assert(bin_len >= 0);

    if (alphabet->buf != NULL) {
        if (alphabet->len != 64) {
            PyErr_SetString(PyExc_ValueError, "alphabet must have length 64");
            return NULL;
        }
        table_b2a = alphabet->buf;
    }
    /* Each group of 3 bytes (rounded up) gets encoded as 4 characters,
     * not counting newlines.
     * Note that 'b' gets encoded as 'Yg==' (1 in, 4 out).
     *
     * Use unsigned integer arithmetic to avoid signed integer overflow.
     */
    size_t out_len = ((size_t)bin_len + 2u) / 3u * 4u;
    unsigned int pads = (3 - (bin_len % 3)) % 3 * 4 / 3;
    if (!padded) {
        out_len -= pads;
        pads = 0;
    }
    if (wrapcol && out_len) {
        /* Each line should encode a whole number of bytes. */
        wrapcol = wrapcol < 4 ? 4 : wrapcol / 4 * 4;
        out_len += (out_len - 1u) / wrapcol;
    }
    if (newline) {
        out_len++;
    }
    if (out_len > PY_SSIZE_T_MAX) {
        binascii_state *state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "Too much data for base64");
        return NULL;
    }
    PyBytesWriter *writer = PyBytesWriter_Create(out_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *ascii_data = PyBytesWriter_GetData(writer);

    /* Use the optimized fast path for complete 3-byte groups */
    Py_ssize_t fast_bytes = base64_encode_fast(bin_data, bin_len, ascii_data,
                                               table_b2a);
    bin_data += fast_bytes;
    ascii_data += (fast_bytes / 3) * 4;
    bin_len -= fast_bytes;

    /* Handle remaining 0-2 bytes */
    if (bin_len == 1) {
        /* 1 byte remaining: produces 2 base64 chars + 2 padding */
        assert(!padded || pads == 2);
        unsigned int val = bin_data[0];
        *ascii_data++ = table_b2a[(val >> 2) & 0x3f];
        *ascii_data++ = table_b2a[(val << 4) & 0x3f];
    }
    else if (bin_len == 2) {
        /* 2 bytes remaining: produces 3 base64 chars + 1 padding */
        assert(!padded || pads == 1);
        unsigned int val = ((unsigned int)bin_data[0] << 8) | bin_data[1];
        *ascii_data++ = table_b2a[(val >> 10) & 0x3f];
        *ascii_data++ = table_b2a[(val >> 4) & 0x3f];
        *ascii_data++ = table_b2a[(val << 2) & 0x3f];
    }
    else {
        assert(pads == 0);
    }
    for (; pads; pads--) {
        *ascii_data++ = BASE64_PAD;
    }

    if (wrapcol) {
        unsigned char *start = PyBytesWriter_GetData(writer);
        ascii_data = start + wraplines(start, ascii_data - start, wrapcol);
    }
    if (newline)
        *ascii_data++ = '\n';       /* Append a courtesy newline */

    return PyBytesWriter_FinishWithPointer(writer, ascii_data);
}

/*[clinic input]
binascii.a2b_ascii85

    data: ascii_buffer
    /
    *
    foldspaces: bool = False
        Allow 'y' as a short form encoding four spaces.
    adobe: bool = False
        Expect data to be terminated with '~>' as in Adobe Ascii85, and
        optionally accept leading '<~'.
    ignorechars: Py_buffer = b''
        A byte string containing characters to ignore from the input.
    canonical: bool = False
        When set to true, reject non-canonical encodings.

Decode Ascii85 data.
[clinic start generated code]*/

static PyObject *
binascii_a2b_ascii85_impl(PyObject *module, Py_buffer *data, int foldspaces,
                          int adobe, Py_buffer *ignorechars, int canonical)
/*[clinic end generated code: output=09b35f1eac531357 input=08eab2e53c62f1a8]*/
{
    const unsigned char *ascii_data = data->buf;
    Py_ssize_t ascii_len = data->len;
    binascii_state *state = NULL;

    assert(ascii_len >= 0);

    /* Consume Ascii85 prefix and suffix if present. */
    if (adobe) {
        if (ascii_len < 2
            || ascii_data[ascii_len - 2] != BASE85_A85_AFFIX
            || ascii_data[ascii_len - 1] != BASE85_A85_SUFFIX)
        {
            state = get_binascii_state(module);
            if (state != NULL) {
                PyErr_SetString(state->Error,
                                "Ascii85 encoded byte sequences must end with b'~>'");
            }
            return NULL;
        }
        ascii_len -= 2;
        if (ascii_len >= 2
            && ascii_data[0] == BASE85_A85_PREFIX
            && ascii_data[1] == BASE85_A85_AFFIX)
        {
            ascii_data += 2;
            ascii_len -= 2;
        }
    }

    ignorecache_t ignorecache;
    memset(ignorecache, 0, sizeof(ignorecache));

    /* Allocate output buffer. */
    size_t bin_len = ascii_len;
    unsigned char this_ch = 0;
    size_t count_yz = 0;
    for (Py_ssize_t i = 0; i < ascii_len; i++) {
        this_ch = ascii_data[i];
        if (this_ch == 'y' || this_ch == 'z') {
            count_yz++;
        }
    }
    bin_len = (bin_len - count_yz + 4) / 5 * 4;
    if (count_yz > (PY_SSIZE_T_MAX - bin_len) / 4) {
        binascii_state *state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "Too much Ascii85 data");
        return NULL;
    }
    bin_len += count_yz * 4;

    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

    uint32_t leftchar = 0;
    int group_pos = 0;
    int from_z = 0;  /* true when current group came from 'z' shorthand */
    for (; ascii_len > 0 || group_pos != 0; ascii_len--, ascii_data++) {
        /* Shift (in radix-85) data or padding into our buffer. */
        unsigned char this_digit;
        if (ascii_len > 0) {
            this_ch = *ascii_data;
            this_digit = table_a2b_base85_a85[this_ch];
        }
        else {
            /* Pad with largest radix-85 digit when decoding. */
            this_digit = 84;
        }
        if (this_digit < 85) {
            if (group_pos == 4
                && (leftchar > UINT32_MAX / 85
                    || leftchar * 85 > UINT32_MAX - this_digit))
            {
                state = get_binascii_state(module);
                if (state != NULL) {
                    PyErr_SetString(state->Error, "Ascii85 overflow");
                }
                goto error;
            }
            leftchar = leftchar * 85 + this_digit;
            group_pos++;
        }
        else if ((this_ch == 'y' && foldspaces) || this_ch == 'z') {
            if (group_pos != 0) {
                state = get_binascii_state(module);
                if (state != NULL) {
                    PyErr_Format(state->Error,
                                 "'%c' inside Ascii85 5-tuple", this_ch);
                }
                goto error;
            }
            leftchar = this_ch == 'y' ? BASE85_A85_Y : BASE85_A85_Z;
            from_z = (this_ch == 'z');
            group_pos = 5;
        }
        else if (!ignorechar(this_ch, ignorechars, ignorecache)) {
            state = get_binascii_state(module);
            if (state != NULL) {
                PyErr_Format(state->Error,
                             "Non-Ascii85 digit found: %c", this_ch);
            }
            goto error;
        }

        /* Wait until buffer is full. */
        if (group_pos != 5) {
            continue;
        }

        /* Write current chunk. */
        int chunk_len = ascii_len < 1 ? 3 + (int)ascii_len : 4;

        /* A final partial 5-tuple containing only one character is an
         * encoding violation per the PLRM spec; reject unconditionally. */
        if (chunk_len == 0) {
            state = get_binascii_state(module);
            if (state != NULL) {
                PyErr_SetString(state->Error,
                                "Incomplete Ascii85 group");
            }
            goto error;
        }

        for (int i = 0; i < chunk_len; i++) {
            *bin_data++ = (leftchar >> (24 - 8 * i)) & 0xff;
        }

        if (canonical) {
            /* The PLRM spec requires all-zero groups to use the 'z'
             * abbreviation.  Reject '!!!!!' (five zero digits). */
            if (chunk_len == 4 && leftchar == 0 && !from_z) {
                state = get_binascii_state(module);
                if (state != NULL) {
                    PyErr_SetString(state->Error,
                                    "Non-canonical encoding, "
                                    "use 'z' for all-zero groups");
                }
                goto error;
            }
            /* Reject non-canonical partial groups.
             *
             * A partial group of N chars (2-4) encodes N-1 bytes.
             * The decoder pads missing chars with digit 84 (the max).
             * The encoder produces the unique N chars for those bytes
             * by zero-padding the bytes to a uint32 and taking the
             * leading N base-85 digits.  Two encodings are equivalent
             * iff they yield the same quotient when divided by
             * 85**(5-N). */
            if (chunk_len < 4) {
                int n_pad = 4 - chunk_len;
                uint32_t canonical_top =
                    (leftchar >> (n_pad * 8)) << (n_pad * 8);
                if (canonical_top / pow85[n_pad]
                        != leftchar / pow85[n_pad])
                {
                    state = get_binascii_state(module);
                    if (state != NULL) {
                        PyErr_SetString(state->Error,
                                        "Non-zero padding bits");
                    }
                    goto error;
                }
            }
        }

        from_z = 0;
        group_pos = 0;
        leftchar = 0;
    }

    return PyBytesWriter_FinishWithPointer(writer, bin_data);

error:
    PyBytesWriter_Discard(writer);
    return NULL;
}

/*[clinic input]
binascii.b2a_ascii85

    data: Py_buffer
    /
    *
    foldspaces: bool = False
        Emit 'y' as a short form encoding four spaces.
    wrapcol: size_t = 0
        Split result into lines of provided width.
    pad: bool = False
        Retain zero-padding bytes at end of output.
    adobe: bool = False
        Wrap result in '<~' and '~>' as in Adobe Ascii85.

Ascii85-encode data.
[clinic start generated code]*/

static PyObject *
binascii_b2a_ascii85_impl(PyObject *module, Py_buffer *data, int foldspaces,
                          size_t wrapcol, int pad, int adobe)
/*[clinic end generated code: output=5ce8fdee843073f4 input=a77e31d63517bf19]*/
{
    const unsigned char *bin_data = data->buf;
    Py_ssize_t bin_len = data->len;

    assert(bin_len >= 0);

    if (adobe && wrapcol == 1) {
        wrapcol = 2;
    }

    /* Allocate output buffer. */
    size_t out_len = ((size_t)bin_len + 3) / 4 * 5;
    if (adobe) {
        out_len += 4;
    }
    if (!pad && (bin_len % 4)) {
        out_len -= 4 - (bin_len % 4);
    }
    if (wrapcol && out_len && out_len <= PY_SSIZE_T_MAX) {
        out_len += (out_len - 1) / wrapcol;
    }
    if (out_len > PY_SSIZE_T_MAX) {
        binascii_state *state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "Too much data for Ascii85");
        return NULL;
    }

    PyBytesWriter *writer = PyBytesWriter_Create(out_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *ascii_data = PyBytesWriter_GetData(writer);

    if (adobe) {
        *ascii_data++ = BASE85_A85_PREFIX;
        *ascii_data++ = BASE85_A85_AFFIX;
    }

    /* Encode all full-length chunks. */
    for (; bin_len >= 4; bin_len -= 4, bin_data += 4) {
        uint32_t leftchar = ((uint32_t)bin_data[0] << 24) | (bin_data[1] << 16) |
                            (bin_data[2] << 8)  |  bin_data[3];
        if (leftchar == BASE85_A85_Z) {
            *ascii_data++ = 'z';
        }
        else if (foldspaces && leftchar == BASE85_A85_Y) {
            *ascii_data++ = 'y';
        }
        else {
            ascii_data[4] = table_b2a_base85_a85[leftchar % 85];
            leftchar /= 85;
            ascii_data[3] = table_b2a_base85_a85[leftchar % 85];
            leftchar /= 85;
            ascii_data[2] = table_b2a_base85_a85[leftchar % 85];
            leftchar /= 85;
            ascii_data[1] = table_b2a_base85_a85[leftchar % 85];
            leftchar /= 85;
            ascii_data[0] = table_b2a_base85_a85[leftchar];

            ascii_data += 5;
        }
    }

    /* Encode partial-length final chunk. */
    if (bin_len > 0) {
        uint32_t leftchar = 0;
        for (Py_ssize_t i = 0; i < 4; i++) {
            leftchar <<= 8;     /* Pad with zero when encoding. */
            if (i < bin_len) {
                leftchar |= *bin_data++;
            }
        }
        if (pad && leftchar == BASE85_A85_Z) {
            *ascii_data++ = 'z';
        }
        else {
            Py_ssize_t group_len = pad ? 5 : bin_len + 1;
            for (Py_ssize_t i = 4; i >= 0; i--) {
                if (i < group_len) {
                    ascii_data[i] = table_b2a_base85_a85[leftchar % 85];
                }
                leftchar /= 85;
            }
            ascii_data += group_len;
        }
    }

    if (adobe) {
        *ascii_data++ = BASE85_A85_AFFIX;
        *ascii_data++ = BASE85_A85_SUFFIX;
    }

    if (wrapcol && out_len) {
        unsigned char *start = PyBytesWriter_GetData(writer);
        ascii_data = start + wraplines(start, ascii_data - start, wrapcol);
        if (adobe && ascii_data[-2] == '\n') {
            assert(ascii_data[-1] == BASE85_A85_SUFFIX);
            assert(ascii_data[-3] == BASE85_A85_AFFIX);
            ascii_data[-3] = '\n';
            ascii_data[-2] = BASE85_A85_AFFIX;
        }
    }

    return PyBytesWriter_FinishWithPointer(writer, ascii_data);
}

/*[clinic input]
binascii.a2b_base85

    data: ascii_buffer
    /
    *
    alphabet: PyBytesObject(c_default="NULL") = BASE85_ALPHABET
    ignorechars: Py_buffer = b''
        A byte string containing characters to ignore from the input.
    canonical: bool = False
        When set to true, reject non-canonical encodings.

Decode a line of Base85 data.
[clinic start generated code]*/

static PyObject *
binascii_a2b_base85_impl(PyObject *module, Py_buffer *data,
                         PyBytesObject *alphabet, Py_buffer *ignorechars,
                         int canonical)
/*[clinic end generated code: output=90dfef0c6b51e5f3 input=2819dc8aeffee5a2]*/
{
    const unsigned char *ascii_data = data->buf;
    Py_ssize_t ascii_len = data->len;
    binascii_state *state = NULL;
    PyObject *table_obj = NULL;
    const unsigned char *table_a2b = table_a2b_base85;

    if (alphabet != NULL) {
        state = get_binascii_state(module);
        table_obj = get_reverse_table(state, (PyObject *)alphabet, 85, -1);
        if (table_obj == NULL) {
            return NULL;
        }
        table_a2b = (const unsigned char *)PyBytes_AS_STRING(table_obj);
    }

    if (ignorechars->len == 0) {
        ignorechars = NULL;
    }
    ignorecache_t ignorecache;
    if (ignorechars != NULL) {
        memset(ignorecache, 0, sizeof(ignorecache));
    }

    assert(ascii_len >= 0);

    /* Allocate output buffer. */
    size_t bin_len = ((size_t)ascii_len + 4) / 5 * 4;
    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        Py_XDECREF(table_obj);
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

    uint32_t leftchar = 0;
    int group_pos = 0;
    for (; ascii_len > 0 || group_pos != 0; ascii_len--, ascii_data++) {
        /* Shift (in radix-85) data or padding into our buffer. */
        unsigned char this_ch;
        unsigned char this_digit;
        if (ascii_len > 0) {
            this_ch = *ascii_data;
            this_digit = table_a2b[this_ch];
        }
        else {
            /* Pad with largest radix-85 digit when decoding. */
            this_digit = 84;
        }
        if (this_digit < 85) {
            if (group_pos == 4
                && (leftchar > UINT32_MAX / 85
                    || leftchar * 85 > UINT32_MAX - this_digit))
            {
                state = get_binascii_state(module);
                if (state != NULL) {
                    PyErr_Format(state->Error,
                                 "Base85 overflow in hunk starting at byte %zd",
                                 (data->len - ascii_len) / 5 * 5);
                }
                goto error;
            }
            leftchar = leftchar * 85 + this_digit;
            group_pos++;
        }
        else if (!ignorechar(this_ch, ignorechars, ignorecache)) {
            state = get_binascii_state(module);
            if (state != NULL) {
                PyErr_Format(state->Error, "bad Base85 character at position %zd",
                             data->len - ascii_len);
            }
            goto error;
        }

        /* Wait until buffer is full. */
        if (group_pos != 5) {
            continue;
        }

        /* Write current chunk. */
        int chunk_len = ascii_len < 1 ? 3 + (int)ascii_len : 4;

        /* A 1-char final group is an encoding violation (no conforming
         * encoder produces it); reject unconditionally. */
        if (chunk_len == 0) {
            state = get_binascii_state(module);
            if (state != NULL) {
                PyErr_SetString(state->Error,
                                "Incomplete Base85 group");
            }
            goto error;
        }

        for (int i = 0; i < chunk_len; i++) {
            *bin_data++ = (leftchar >> (24 - 8 * i)) & 0xff;
        }

        /* Reject non-canonical encodings in the final group.
         * See the comment in a2b_ascii85 for the full explanation. */
        if (canonical && chunk_len < 4) {
            int n_pad = 4 - chunk_len;
            uint32_t canonical_top =
                (leftchar >> (n_pad * 8)) << (n_pad * 8);
            if (canonical_top / pow85[n_pad]
                    != leftchar / pow85[n_pad])
            {
                state = get_binascii_state(module);
                if (state != NULL) {
                    PyErr_SetString(state->Error,
                                    "Non-zero padding bits");
                }
                goto error;
            }
        }

        group_pos = 0;
        leftchar = 0;
    }

    Py_XDECREF(table_obj);
    return PyBytesWriter_FinishWithPointer(writer, bin_data);

error:
    PyBytesWriter_Discard(writer);
    Py_XDECREF(table_obj);
    return NULL;
}

/*[clinic input]
binascii.b2a_base85

    data: Py_buffer
    /
    *
    pad: bool = False
        Retain zero-padding bytes at end of output.
    wrapcol: size_t = 0
    alphabet: Py_buffer(c_default="{NULL, NULL}") = BASE85_ALPHABET

Base85-code line of data.
[clinic start generated code]*/

static PyObject *
binascii_b2a_base85_impl(PyObject *module, Py_buffer *data, int pad,
                         size_t wrapcol, Py_buffer *alphabet)
/*[clinic end generated code: output=98b962ed52c776a4 input=54886d05128d41a8]*/
{
    const unsigned char *bin_data = data->buf;
    Py_ssize_t bin_len = data->len;
    const unsigned char *table_b2a = table_b2a_base85;

    if (alphabet->buf != NULL) {
        if (alphabet->len != 85) {
            PyErr_SetString(PyExc_ValueError, "alphabet must have length 85");
            return NULL;
        }
        table_b2a = alphabet->buf;
    }

    assert(bin_len >= 0);

    /* Allocate output buffer. */
    size_t out_len = ((size_t)bin_len + 3) / 4 * 5;
    if (!pad && (bin_len % 4)) {
        out_len -= 4 - (bin_len % 4);
    }
    if (wrapcol && out_len) {
        /* Each line should encode a whole number of bytes. */
        wrapcol = wrapcol < 5 ? 5 : wrapcol / 5 * 5;
        out_len += (out_len - 1u) / wrapcol;
    }
    if (out_len > PY_SSIZE_T_MAX) {
        binascii_state *state = get_binascii_state(module);
        if (state == NULL) {
            return NULL;
        }
        PyErr_SetString(state->Error, "Too much data for Base85");
        return NULL;
    }

    PyBytesWriter *writer = PyBytesWriter_Create(out_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *ascii_data = PyBytesWriter_GetData(writer);

    /* Encode all full-length chunks. */
    for (; bin_len >= 4; bin_len -= 4, bin_data += 4) {
        uint32_t leftchar = ((uint32_t)bin_data[0] << 24) | (bin_data[1] << 16) |
                            (bin_data[2] << 8)  |  bin_data[3];

        ascii_data[4] = table_b2a[leftchar % 85];
        leftchar /= 85;
        ascii_data[3] = table_b2a[leftchar % 85];
        leftchar /= 85;
        ascii_data[2] = table_b2a[leftchar % 85];
        leftchar /= 85;
        ascii_data[1] = table_b2a[leftchar % 85];
        leftchar /= 85;
        ascii_data[0] = table_b2a[leftchar];

        ascii_data += 5;
    }

    /* Encode partial-length final chunk. */
    if (bin_len > 0) {
        uint32_t leftchar = 0;
        for (Py_ssize_t i = 0; i < 4; i++) {
            leftchar <<= 8;     /* Pad with zero when encoding. */
            if (i < bin_len) {
                leftchar |= *bin_data++;
            }
        }
        Py_ssize_t group_len = pad ? 5 : bin_len + 1;
        for (Py_ssize_t i = 4; i >= 0; i--) {
            if (i < group_len) {
                ascii_data[i] = table_b2a[leftchar % 85];
            }
            leftchar /= 85;
        }
        ascii_data += group_len;
    }

    if (wrapcol && out_len) {
        unsigned char *start = PyBytesWriter_GetData(writer);
        ascii_data = start + wraplines(start, ascii_data - start, wrapcol);
    }

    return PyBytesWriter_FinishWithPointer(writer, ascii_data);
}

/*[clinic input]
binascii.a2b_base32

    data: ascii_buffer
    /
    *
    padded: bool = True
        When set to false, padding in input is not required.
    alphabet: PyBytesObject(c_default="NULL") = BASE32_ALPHABET
    ignorechars: Py_buffer = b''
        A byte string containing characters to ignore from the input.
    canonical: bool = False
        When set to true, reject non-zero padding bits per RFC 4648 section 3.5.

Decode a line of base32 data.
[clinic start generated code]*/

static PyObject *
binascii_a2b_base32_impl(PyObject *module, Py_buffer *data, int padded,
                         PyBytesObject *alphabet, Py_buffer *ignorechars,
                         int canonical)
/*[clinic end generated code: output=bc70f2bb6001fb55 input=5bfe6d1ea2f30e3b]*/
{
    const unsigned char *ascii_data = data->buf;
    Py_ssize_t ascii_len = data->len;
    binascii_state *state = NULL;
    PyObject *table_obj = NULL;
    const unsigned char *table_a2b = table_a2b_base32;

    assert(ascii_len >= 0);

    if (alphabet != NULL) {
        state = get_binascii_state(module);
        table_obj = get_reverse_table(state, (PyObject *)alphabet, 32, BASE32_PAD);
        if (table_obj == NULL) {
            return NULL;
        }
        table_a2b = (const unsigned char *)PyBytes_AS_STRING(table_obj);
    }

    if (ignorechars->len == 0) {
        ignorechars = NULL;
    }
    ignorecache_t ignorecache;
    if (ignorechars != NULL) {
        memset(ignorecache, 0, sizeof(ignorecache));
    }

    /* Allocate output buffer. */
    size_t bin_len = ((size_t)ascii_len + 7) / 8 * 5;
    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        Py_XDECREF(table_obj);
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

fastpath:
    /*
     * Fast path: use optimized decoder for complete octas (groups of 8 bytes).
     * The fast path stops at padding, invalid chars, or incomplete octas.
     */
    if (ascii_len >= 8) {
        Py_ssize_t fast_chars = base32_decode_fast(ascii_data, ascii_len,
                                                   bin_data, table_a2b);
        if (fast_chars > 0) {
            ascii_data += fast_chars;
            ascii_len -= fast_chars;
            bin_data += (fast_chars / 8) * 5;
        }
    }

    /* Slow path: handle remaining input (padding, invalid chars, incomplete octas). */
    unsigned char leftchar = 0;
    int octa_pos = 0;
    int pads = 0;
    for (; ascii_len; ascii_len--, ascii_data++) {
        unsigned char this_ch = *ascii_data;

        /* Check for pad sequences. They may only occur at certain positions. */
        if (padded && this_ch == BASE32_PAD) {
            pads++;

            if ((octa_pos == 2 || octa_pos == 4 || octa_pos == 5 || octa_pos == 7)
                && octa_pos + pads <= 8)
            {
                continue;
            }
            // See RFC 4648, section 3.3: "specifications MAY ignore the
            // pad character, "=", treating it as non-alphabet data, if
            // it is present before the end of the encoded data" and
            // "the excess pad characters MAY also be ignored."
            if (ignorechar(BASE32_PAD, ignorechars, ignorecache)) {
                continue;
            }
            if (octa_pos == 1 || octa_pos == 3 || octa_pos == 6) {
                /* Set an error below. */
                break;
            }
            state = get_binascii_state(module);
            if (state) {
                unsigned char *bin_data_start = PyBytesWriter_GetData(writer);
                PyErr_SetString(state->Error,
                                (octa_pos == 0 && bin_data == bin_data_start)
                                ? "Leading padding not allowed"
                                : "Excess padding not allowed");
            }
            goto error;
        }

        unsigned char v = table_a2b[this_ch];
        if (v >= 32) {
            // See RFC 4648, section 3.3.
            if (!ignorechar(this_ch, ignorechars, ignorecache)) {
                state = get_binascii_state(module);
                if (state) {
                    PyErr_SetString(state->Error,
                                    (this_ch == BASE32_PAD)
                                    ? "Padding not allowed"
                                    : "Only base32 data is allowed");
                }
                goto error;
            }
            continue;
        }

        // Characters that are not '=', in the middle of the padding, are
        // not allowed (except when they are). See RFC 4648, section 3.3.
        if (pads && !ignorechar(BASE32_PAD, ignorechars, ignorecache)) {
            state = get_binascii_state(module);
            if (state) {
                PyErr_SetString(state->Error, (octa_pos + pads == 8)
                                ? "Excess data after padding"
                                : "Discontinuous padding not allowed");
            }
            goto error;
        }

        pads = 0;

        switch (octa_pos) {
            case 0:
                octa_pos = 1;
                leftchar = v;
                break;
            case 1:
                octa_pos = 2;
                *bin_data++ = (leftchar << 3) | (v >> 2);
                leftchar = v & 0x03;
                break;
            case 2:
                octa_pos = 3;
                leftchar = (leftchar << 5) | v;
                break;
            case 3:
                octa_pos = 4;
                *bin_data++ = (leftchar << 1) | (v >> 4);
                leftchar = v & 0x0f;
                break;
            case 4:
                octa_pos = 5;
                *bin_data++ = (leftchar << 4) | (v >> 1);
                leftchar = v & 0x01;
                break;
            case 5:
                octa_pos = 6;
                leftchar = (leftchar << 5) | v;
                break;
            case 6:
                octa_pos = 7;
                *bin_data++ = (leftchar << 2) | (v >> 3);
                leftchar = v & 0x07;
                break;
            case 7:
                octa_pos = 0;
                *bin_data++ = (leftchar << 5) | v;
                leftchar = 0;
                ascii_data++;
                ascii_len--;
                goto fastpath;
        }
    }

    if (octa_pos == 1 || octa_pos == 3 || octa_pos == 6) {
        state = get_binascii_state(module);
        if (state) {
            unsigned char *bin_data_start = PyBytesWriter_GetData(writer);
            PyErr_Format(state->Error,
                         "Invalid base32-encoded string: "
                         "number of data characters (%zd) "
                         "cannot be 1, 3, or 6 more than a multiple of 8",
                         (bin_data - bin_data_start) / 5 * 8 + octa_pos);
        }
        goto error;
    }

    if (padded && octa_pos != 0 && octa_pos + pads < 8) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Incorrect padding");
        }
        goto error;
    }

    /* https://datatracker.ietf.org/doc/html/rfc4648.html#section-3.5
     * Decoders MAY reject non-zero padding bits. */
    if (canonical && leftchar != 0) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Non-zero padding bits");
        }
        goto error;
    }

    Py_XDECREF(table_obj);
    return PyBytesWriter_FinishWithPointer(writer, bin_data);

error:
    PyBytesWriter_Discard(writer);
    Py_XDECREF(table_obj);
    return NULL;
}

/*[clinic input]
binascii.b2a_base32

    data: Py_buffer
    /
    *
    padded: bool = True
        When set to false, omit padding in the output.
    wrapcol: size_t = 0
    alphabet: Py_buffer(c_default="{NULL, NULL}") = BASE32_ALPHABET

Base32-code line of data.
[clinic start generated code]*/

static PyObject *
binascii_b2a_base32_impl(PyObject *module, Py_buffer *data, int padded,
                         size_t wrapcol, Py_buffer *alphabet)
/*[clinic end generated code: output=acc09e685569aab9 input=1889b0c497a1d3c2]*/
{
    const unsigned char *table_b2a = table_b2a_base32;
    const unsigned char *bin_data = data->buf;
    Py_ssize_t bin_len = data->len;
    binascii_state *state = NULL;

    assert(bin_len >= 0);

    if (alphabet->buf != NULL) {
        if (alphabet->len != 32) {
            PyErr_SetString(PyExc_ValueError, "alphabet must have length 32");
            return NULL;
        }
        table_b2a = alphabet->buf;
    }

    /*
     * Each group of 5 bytes (rounded up) gets encoded as 8 characters.
     * Use unsigned integer arithmetic to avoid signed integer overflow.
     */
    size_t ascii_len = ((size_t)bin_len + 4u) / 5u * 8u;
    unsigned int pads = (5 - (bin_len % 5)) % 5 * 8 / 5;
    if (!padded) {
        ascii_len -= pads;
        pads = 0;
    }
    if (wrapcol && ascii_len) {
        /* Each line should encode a whole number of bytes. */
        wrapcol = wrapcol < 8 ? 8 : wrapcol / 8 * 8;
        ascii_len += (ascii_len - 1u) / wrapcol;
    }
    if (ascii_len > PY_SSIZE_T_MAX) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Too much data for base32");
        }
        return NULL;
    }
    PyBytesWriter *writer = PyBytesWriter_Create(ascii_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *ascii_data = PyBytesWriter_GetData(writer);

    /* Use the optimized fast path for complete 5-byte groups. */
    Py_ssize_t fast_bytes = base32_encode_fast(bin_data, bin_len, ascii_data,
                                               table_b2a);
    bin_data += fast_bytes;
    ascii_data += (fast_bytes / 5) * 8;
    bin_len -= fast_bytes;

    /* Handle the remaining 0-4 bytes. */
    if (bin_len == 1) {
        /* 1 byte remaining: produces 2 encoded + 6 padding chars. */
        assert(!padded || pads == 6);
        uint32_t val = bin_data[0];
        *ascii_data++ = table_b2a[(val >> 3) & 0x1f];
        *ascii_data++ = table_b2a[(val << 2) & 0x1f];
    }
    else if (bin_len == 2) {
        /* 2 bytes remaining: produces 4 encoded + 4 padding chars. */
        assert(!padded || pads == 4);
        uint32_t val = ((uint32_t)bin_data[0] << 8) | bin_data[1];
        *ascii_data++ = table_b2a[(val >> 11) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 6) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 1) & 0x1f];
        *ascii_data++ = table_b2a[(val << 4) & 0x1f];
    }
    else if (bin_len == 3) {
        /* 3 bytes remaining: produces 5 encoded + 3 padding chars. */
        assert(!padded || pads == 3);
        uint32_t val = ((uint32_t)bin_data[0] << 16)
                       | ((uint32_t)bin_data[1] << 8)
                       | bin_data[2];
        *ascii_data++ = table_b2a[(val >> 19) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 14) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 9) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 4) & 0x1f];
        *ascii_data++ = table_b2a[(val << 1) & 0x1f];
    }
    else if (bin_len == 4) {
        /* 4 bytes remaining: produces 7 encoded + 1 padding chars. */
        assert(!padded || pads == 1);
        uint32_t val = ((uint32_t)bin_data[0] << 24)
                       | ((uint32_t)bin_data[1] << 16)
                       | ((uint32_t)bin_data[2] << 8)
                       | bin_data[3];
        *ascii_data++ = table_b2a[(val >> 27) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 22) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 17) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 12) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 7) & 0x1f];
        *ascii_data++ = table_b2a[(val >> 2) & 0x1f];
        *ascii_data++ = table_b2a[(val << 3) & 0x1f];
    }
    else {
        assert(pads == 0);
    }
    for (; pads; pads--) {
        *ascii_data++ = BASE32_PAD;
    }

    if (wrapcol && ascii_len) {
        unsigned char *start = PyBytesWriter_GetData(writer);
        ascii_data = start + wraplines(start, ascii_data - start, wrapcol);
    }

    return PyBytesWriter_FinishWithPointer(writer, ascii_data);
}

/*[clinic input]
binascii.crc_hqx

    data: Py_buffer
    crc: unsigned_int(bitwise=True)
    /

Compute CRC-CCITT incrementally.
[clinic start generated code]*/

static PyObject *
binascii_crc_hqx_impl(PyObject *module, Py_buffer *data, unsigned int crc)
/*[clinic end generated code: output=2fde213d0f547a98 input=56237755370a951c]*/
{
    const unsigned char *bin_data;
    Py_ssize_t len;

    crc &= 0xffff;
    bin_data = data->buf;
    len = data->len;

    while(len-- > 0) {
        crc = ((crc<<8)&0xff00) ^ crctab_hqx[(crc>>8)^*bin_data++];
    }

    return PyLong_FromUnsignedLong(crc);
}

#ifndef USE_ZLIB_CRC32
/*  Crc - 32 BIT ANSI X3.66 CRC checksum files
    Also known as: ISO 3307
**********************************************************************|
*                                                                    *|
* Demonstration program to compute the 32-bit CRC used as the frame  *|
* check sequence in ADCCP (ANSI X3.66, also known as FIPS PUB 71     *|
* and FED-STD-1003, the U.S. versions of CCITT's X.25 link-level     *|
* protocol).  The 32-bit FCS was added via the Federal Register,     *|
* 1 June 1982, p.23798.  I presume but don't know for certain that   *|
* this polynomial is or will be included in CCITT V.41, which        *|
* defines the 16-bit CRC (often called CRC-CCITT) polynomial.  FIPS  *|
* PUB 78 says that the 32-bit FCS reduces otherwise undetected       *|
* errors by a factor of 10^-5 over 16-bit FCS.                       *|
*                                                                    *|
**********************************************************************|

 Copyright (C) 1986 Gary S. Brown.  You may use this program, or
 code or tables extracted from it, as desired without restriction.

 First, the polynomial itself and its table of feedback terms.  The
 polynomial is
 X^32+X^26+X^23+X^22+X^16+X^12+X^11+X^10+X^8+X^7+X^5+X^4+X^2+X^1+X^0
 Note that we take it "backwards" and put the highest-order term in
 the lowest-order bit.  The X^32 term is "implied"; the LSB is the
 X^31 term, etc.  The X^0 term (usually shown as "+1") results in
 the MSB being 1.

 Note that the usual hardware shift register implementation, which
 is what we're using (we're merely optimizing it by doing eight-bit
 chunks at a time) shifts bits into the lowest-order term.  In our
 implementation, that means shifting towards the right.  Why do we
 do it this way?  Because the calculated CRC must be transmitted in
 order from highest-order term to lowest-order term.  UARTs transmit
 characters in order from LSB to MSB.  By storing the CRC this way,
 we hand it to the UART in the order low-byte to high-byte; the UART
 sends each low-bit to hight-bit; and the result is transmission bit
 by bit from highest- to lowest-order term without requiring any bit
 shuffling on our part.  Reception works similarly.

 The feedback terms table consists of 256, 32-bit entries.  Notes:

  1. The table can be generated at runtime if desired; code to do so
     is shown later.  It might not be obvious, but the feedback
     terms simply represent the results of eight shift/xor opera-
     tions for all combinations of data and CRC register values.

  2. The CRC accumulation logic is the same for all CRC polynomials,
     be they sixteen or thirty-two bits wide.  You simply choose the
     appropriate table.  Alternatively, because the table can be
     generated at runtime, you can start by generating the table for
     the polynomial in question and use exactly the same "updcrc",
     if your application needn't simultaneously handle two CRC
     polynomials.  (Note, however, that XMODEM is strange.)

  3. For 16-bit CRCs, the table entries need be only 16 bits wide;
     of course, 32-bit entries work OK if the high 16 bits are zero.

  4. The values must be right-shifted by eight bits by the "updcrc"
     logic; the shift must be unsigned (bring in zeroes).  On some
     hardware you could probably optimize the shift in assembler by
     using byte-swap instructions.
********************************************************************/

static const unsigned int crc_32_tab[256] = {
0x00000000U, 0x77073096U, 0xee0e612cU, 0x990951baU, 0x076dc419U,
0x706af48fU, 0xe963a535U, 0x9e6495a3U, 0x0edb8832U, 0x79dcb8a4U,
0xe0d5e91eU, 0x97d2d988U, 0x09b64c2bU, 0x7eb17cbdU, 0xe7b82d07U,
0x90bf1d91U, 0x1db71064U, 0x6ab020f2U, 0xf3b97148U, 0x84be41deU,
0x1adad47dU, 0x6ddde4ebU, 0xf4d4b551U, 0x83d385c7U, 0x136c9856U,
0x646ba8c0U, 0xfd62f97aU, 0x8a65c9ecU, 0x14015c4fU, 0x63066cd9U,
0xfa0f3d63U, 0x8d080df5U, 0x3b6e20c8U, 0x4c69105eU, 0xd56041e4U,
0xa2677172U, 0x3c03e4d1U, 0x4b04d447U, 0xd20d85fdU, 0xa50ab56bU,
0x35b5a8faU, 0x42b2986cU, 0xdbbbc9d6U, 0xacbcf940U, 0x32d86ce3U,
0x45df5c75U, 0xdcd60dcfU, 0xabd13d59U, 0x26d930acU, 0x51de003aU,
0xc8d75180U, 0xbfd06116U, 0x21b4f4b5U, 0x56b3c423U, 0xcfba9599U,
0xb8bda50fU, 0x2802b89eU, 0x5f058808U, 0xc60cd9b2U, 0xb10be924U,
0x2f6f7c87U, 0x58684c11U, 0xc1611dabU, 0xb6662d3dU, 0x76dc4190U,
0x01db7106U, 0x98d220bcU, 0xefd5102aU, 0x71b18589U, 0x06b6b51fU,
0x9fbfe4a5U, 0xe8b8d433U, 0x7807c9a2U, 0x0f00f934U, 0x9609a88eU,
0xe10e9818U, 0x7f6a0dbbU, 0x086d3d2dU, 0x91646c97U, 0xe6635c01U,
0x6b6b51f4U, 0x1c6c6162U, 0x856530d8U, 0xf262004eU, 0x6c0695edU,
0x1b01a57bU, 0x8208f4c1U, 0xf50fc457U, 0x65b0d9c6U, 0x12b7e950U,
0x8bbeb8eaU, 0xfcb9887cU, 0x62dd1ddfU, 0x15da2d49U, 0x8cd37cf3U,
0xfbd44c65U, 0x4db26158U, 0x3ab551ceU, 0xa3bc0074U, 0xd4bb30e2U,
0x4adfa541U, 0x3dd895d7U, 0xa4d1c46dU, 0xd3d6f4fbU, 0x4369e96aU,
0x346ed9fcU, 0xad678846U, 0xda60b8d0U, 0x44042d73U, 0x33031de5U,
0xaa0a4c5fU, 0xdd0d7cc9U, 0x5005713cU, 0x270241aaU, 0xbe0b1010U,
0xc90c2086U, 0x5768b525U, 0x206f85b3U, 0xb966d409U, 0xce61e49fU,
0x5edef90eU, 0x29d9c998U, 0xb0d09822U, 0xc7d7a8b4U, 0x59b33d17U,
0x2eb40d81U, 0xb7bd5c3bU, 0xc0ba6cadU, 0xedb88320U, 0x9abfb3b6U,
0x03b6e20cU, 0x74b1d29aU, 0xead54739U, 0x9dd277afU, 0x04db2615U,
0x73dc1683U, 0xe3630b12U, 0x94643b84U, 0x0d6d6a3eU, 0x7a6a5aa8U,
0xe40ecf0bU, 0x9309ff9dU, 0x0a00ae27U, 0x7d079eb1U, 0xf00f9344U,
0x8708a3d2U, 0x1e01f268U, 0x6906c2feU, 0xf762575dU, 0x806567cbU,
0x196c3671U, 0x6e6b06e7U, 0xfed41b76U, 0x89d32be0U, 0x10da7a5aU,
0x67dd4accU, 0xf9b9df6fU, 0x8ebeeff9U, 0x17b7be43U, 0x60b08ed5U,
0xd6d6a3e8U, 0xa1d1937eU, 0x38d8c2c4U, 0x4fdff252U, 0xd1bb67f1U,
0xa6bc5767U, 0x3fb506ddU, 0x48b2364bU, 0xd80d2bdaU, 0xaf0a1b4cU,
0x36034af6U, 0x41047a60U, 0xdf60efc3U, 0xa867df55U, 0x316e8eefU,
0x4669be79U, 0xcb61b38cU, 0xbc66831aU, 0x256fd2a0U, 0x5268e236U,
0xcc0c7795U, 0xbb0b4703U, 0x220216b9U, 0x5505262fU, 0xc5ba3bbeU,
0xb2bd0b28U, 0x2bb45a92U, 0x5cb36a04U, 0xc2d7ffa7U, 0xb5d0cf31U,
0x2cd99e8bU, 0x5bdeae1dU, 0x9b64c2b0U, 0xec63f226U, 0x756aa39cU,
0x026d930aU, 0x9c0906a9U, 0xeb0e363fU, 0x72076785U, 0x05005713U,
0x95bf4a82U, 0xe2b87a14U, 0x7bb12baeU, 0x0cb61b38U, 0x92d28e9bU,
0xe5d5be0dU, 0x7cdcefb7U, 0x0bdbdf21U, 0x86d3d2d4U, 0xf1d4e242U,
0x68ddb3f8U, 0x1fda836eU, 0x81be16cdU, 0xf6b9265bU, 0x6fb077e1U,
0x18b74777U, 0x88085ae6U, 0xff0f6a70U, 0x66063bcaU, 0x11010b5cU,
0x8f659effU, 0xf862ae69U, 0x616bffd3U, 0x166ccf45U, 0xa00ae278U,
0xd70dd2eeU, 0x4e048354U, 0x3903b3c2U, 0xa7672661U, 0xd06016f7U,
0x4969474dU, 0x3e6e77dbU, 0xaed16a4aU, 0xd9d65adcU, 0x40df0b66U,
0x37d83bf0U, 0xa9bcae53U, 0xdebb9ec5U, 0x47b2cf7fU, 0x30b5ffe9U,
0xbdbdf21cU, 0xcabac28aU, 0x53b39330U, 0x24b4a3a6U, 0xbad03605U,
0xcdd70693U, 0x54de5729U, 0x23d967bfU, 0xb3667a2eU, 0xc4614ab8U,
0x5d681b02U, 0x2a6f2b94U, 0xb40bbe37U, 0xc30c8ea1U, 0x5a05df1bU,
0x2d02ef8dU
};

static unsigned int
internal_crc32(const unsigned char *bin_data, Py_ssize_t len, unsigned int crc)
{ /* By Jim Ahlstrom; All rights transferred to CNRI */
    unsigned int result;

    crc = ~ crc;
    while (len-- > 0) {
        crc = crc_32_tab[(crc ^ *bin_data++) & 0xff] ^ (crc >> 8);
        /* Note:  (crc >> 8) MUST zero fill on left */
    }

    result = (crc ^ 0xFFFFFFFF);
    return result & 0xffffffff;
}
#endif  /* USE_ZLIB_CRC32 */

/*[clinic input]
binascii.crc32 -> unsigned_int

    data: Py_buffer
    crc: unsigned_int(bitwise=True) = 0
    /

Compute CRC-32 incrementally.
[clinic start generated code]*/

static unsigned int
binascii_crc32_impl(PyObject *module, Py_buffer *data, unsigned int crc)
/*[clinic end generated code: output=52cf59056a78593b input=bbe340bc99d25aa8]*/

#ifdef USE_ZLIB_CRC32
/* This is the same as zlibmodule.c zlib_crc32_impl. It exists in two
 * modules for historical reasons. */
{
    /* Releasing the GIL for very small buffers is inefficient
       and may lower performance */
    if (data->len > 1024*5) {
        unsigned char *buf = data->buf;
        Py_ssize_t len = data->len;

        Py_BEGIN_ALLOW_THREADS
        /* Avoid truncation of length for very large buffers. crc32() takes
           length as an unsigned int, which may be narrower than Py_ssize_t.
           We further limit size due to bugs in Apple's macOS zlib.
           See https://github.com/python/cpython/issues/105967
         */
#define ZLIB_CRC_CHUNK_SIZE 0x40000000
#if ZLIB_CRC_CHUNK_SIZE > INT_MAX
# error "unsupported less than 32-bit platform?"
#endif
        while ((size_t)len > ZLIB_CRC_CHUNK_SIZE) {
            crc = crc32(crc, buf, ZLIB_CRC_CHUNK_SIZE);
            buf += (size_t) ZLIB_CRC_CHUNK_SIZE;
            len -= (size_t) ZLIB_CRC_CHUNK_SIZE;
        }
#undef ZLIB_CRC_CHUNK_SIZE
        crc = crc32(crc, buf, (unsigned int)len);
        Py_END_ALLOW_THREADS
    } else {
        crc = crc32(crc, data->buf, (unsigned int)data->len);
    }
    return crc & 0xffffffff;
}
#else  /* USE_ZLIB_CRC32 */
{
    const unsigned char *bin_data = data->buf;
    Py_ssize_t len = data->len;

    /* Releasing the GIL for very small buffers is inefficient
       and may lower performance */
    if (len > 1024*5) {
        unsigned int result;
        Py_BEGIN_ALLOW_THREADS
        result = internal_crc32(bin_data, len, crc);
        Py_END_ALLOW_THREADS
        return result;
    } else {
        return internal_crc32(bin_data, len, crc);
    }
}
#endif  /* USE_ZLIB_CRC32 */

/*[clinic input]
binascii.b2a_hex

    data: Py_buffer
    sep: object = NULL
        An optional single character or byte to separate hex bytes.
    bytes_per_sep: Py_ssize_t = 1
        How many bytes between separators.  Positive values count from the
        right, negative values count from the left.

Hexadecimal representation of binary data.

The return value is a bytes object.  This function is also
available as "hexlify()".

Example:
>>> binascii.b2a_hex(b'\xb9\x01\xef')
b'b901ef'
>>> binascii.hexlify(b'\xb9\x01\xef', ':')
b'b9:01:ef'
>>> binascii.b2a_hex(b'\xb9\x01\xef', b'_', 2)
b'b9_01ef'
[clinic start generated code]*/

static PyObject *
binascii_b2a_hex_impl(PyObject *module, Py_buffer *data, PyObject *sep,
                      Py_ssize_t bytes_per_sep)
/*[clinic end generated code: output=7d703f866f74a813 input=6a1606f01a87118c]*/
{
    return _Py_strhex_bytes_with_sep((const char *)data->buf, data->len,
                                     sep, bytes_per_sep);
}

/*[clinic input]
binascii.hexlify = binascii.b2a_hex

Hexadecimal representation of binary data.

The return value is a bytes object.  This function is also
available as "b2a_hex()".
[clinic start generated code]*/

static PyObject *
binascii_hexlify_impl(PyObject *module, Py_buffer *data, PyObject *sep,
                      Py_ssize_t bytes_per_sep)
/*[clinic end generated code: output=b99b3b39d234a3d4 input=bc317bd4e241f76b]*/
{
    return _Py_strhex_bytes_with_sep((const char *)data->buf, data->len,
                                     sep, bytes_per_sep);
}

/*[clinic input]
binascii.a2b_hex

    hexstr: ascii_buffer
    /
    *
    ignorechars: Py_buffer = b''
        A byte string containing characters to ignore from the input.

Binary data of hexadecimal representation.

hexstr must contain an even number of hex digits (upper or lower case).
This function is also available as "unhexlify()".
[clinic start generated code]*/

static PyObject *
binascii_a2b_hex_impl(PyObject *module, Py_buffer *hexstr,
                      Py_buffer *ignorechars)
/*[clinic end generated code: output=021a7ed5a742cb20 input=6154b3f4e6e2c0c3]*/
{
    const unsigned char *ascii_data = hexstr->buf;
    size_t ascii_len = hexstr->len;
    binascii_state *state = NULL;

    if (ignorechars->len == 0) {
        ignorechars = NULL;
    }
    ignorecache_t ignorecache;
    if (ignorechars != NULL) {
        memset(ignorecache, 0, sizeof(ignorecache));
    }

    /* Allocate the buffer */
    Py_ssize_t bin_len = ascii_len/2;
    PyBytesWriter *writer = PyBytesWriter_Create(bin_len);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *bin_data = PyBytesWriter_GetData(writer);

    int pair_pos = 0;
    unsigned char leftchar = 0;
    for (; ascii_len; ascii_data++, ascii_len--) {
        unsigned char this_ch = *ascii_data;

        unsigned char this_digit = _PyLong_DigitValue[this_ch];
        if (this_digit >= 16) {
            // See RFC 4648, section 3.3.
            if (!ignorechar(this_ch, ignorechars, ignorecache)) {
                state = get_binascii_state(module);
                if (state) {
                    PyErr_SetString(state->Error,
                                    "Non-hexadecimal digit found");
                }
                goto error;
            }
            continue;
        }

        if (!pair_pos) {
            pair_pos = 1;
            leftchar = this_digit;
        }
        else {
            pair_pos = 0;
            *bin_data++ = (leftchar << 4) | this_digit;
        }
    }

    if (pair_pos) {
        state = get_binascii_state(module);
        if (state) {
            PyErr_SetString(state->Error, "Odd number of hexadecimal digits");
        }
        goto error;
    }

    return PyBytesWriter_FinishWithPointer(writer, bin_data);

error:
    PyBytesWriter_Discard(writer);
    return NULL;
}

/*[clinic input]
binascii.unhexlify = binascii.a2b_hex

Binary data of hexadecimal representation.

hexstr must contain an even number of hex digits (upper or lower case).
[clinic start generated code]*/

static PyObject *
binascii_unhexlify_impl(PyObject *module, Py_buffer *hexstr,
                        Py_buffer *ignorechars)
/*[clinic end generated code: output=40e87f8a0ded5880 input=dd8c012725f462da]*/
{
    return binascii_a2b_hex_impl(module, hexstr, ignorechars);
}

#define MAXLINESIZE 76


/*[clinic input]
binascii.a2b_qp

    data: ascii_buffer
    header: bool = False
    *
    strip_ws: bool = False

Decode a string of qp-encoded data.

If strip_ws is true, whitespace at the end of a line is stripped, as
required by RFC 2045 when decoding a quoted-printable body.
[clinic start generated code]*/

static PyObject *
binascii_a2b_qp_impl(PyObject *module, Py_buffer *data, int header,
                     int strip_ws)
/*[clinic end generated code: output=7e9431376a28709d input=679b714f08932dd1]*/
{
    Py_ssize_t in, out;
    char ch;
    const unsigned char *ascii_data;
    unsigned char *stripped = NULL;
    Py_ssize_t datalen = 0;

    ascii_data = data->buf;
    datalen = data->len;

    /* Strip trailing space and tab before each line break and at the end of
     * the data (RFC 2045).  Done before decoding, so that a "=" left at the
     * end of a line becomes a soft line break and a "=20" is preserved.
     */
    if (strip_ws) {
        Py_ssize_t i = 0, j = 0, start = 0;
        while (i < datalen) {
            if (ascii_data[i] != ' ' && ascii_data[i] != '\t') {
                i++;
                continue;
            }
            /* Find the run of space and tab. */
            Py_ssize_t k = i;
            while (k < datalen &&
                   (ascii_data[k] == ' ' || ascii_data[k] == '\t')) {
                k++;
            }
            /* Drop it if it ends a line: before "\n", "\r\n" or the end of the
             * data, but not a bare "\r" (RFC 2045: CR occurs only in CRLF).
             */
            if (k == datalen || ascii_data[k] == '\n' ||
                (ascii_data[k] == '\r' && k + 1 < datalen &&
                 ascii_data[k+1] == '\n')) {
                if (stripped == NULL) {
                    /* Allocate only once something is actually stripped. */
                    stripped = (unsigned char *) PyMem_Malloc(datalen);
                    if (stripped == NULL) {
                        PyErr_NoMemory();
                        return NULL;
                    }
                }
                memcpy(stripped + j, ascii_data + start, i - start);
                j += i - start;
                start = k;
            }
            i = k;
        }
        if (stripped != NULL) {
            memcpy(stripped + j, ascii_data + start, datalen - start);
            j += datalen - start;
            ascii_data = stripped;
            datalen = j;
        }
    }

    PyBytesWriter *writer = PyBytesWriter_Create(datalen);
    if (writer == NULL) {
        PyMem_Free(stripped);
        return NULL;
    }
    unsigned char *odata = PyBytesWriter_GetData(writer);

    in = out = 0;
    while (in < datalen) {
        if (ascii_data[in] == '=') {
            in++;
            if (in >= datalen) break;
            /* Soft line breaks */
            if ((ascii_data[in] == '\n') || (ascii_data[in] == '\r')) {
                if (ascii_data[in] != '\n') {
                    while (in < datalen && ascii_data[in] != '\n') in++;
                }
                if (in < datalen) in++;
            }
            else if ((in + 1 < datalen) &&
                     ((ascii_data[in] >= 'A' && ascii_data[in] <= 'F') ||
                      (ascii_data[in] >= 'a' && ascii_data[in] <= 'f') ||
                      (ascii_data[in] >= '0' && ascii_data[in] <= '9')) &&
                     ((ascii_data[in+1] >= 'A' && ascii_data[in+1] <= 'F') ||
                      (ascii_data[in+1] >= 'a' && ascii_data[in+1] <= 'f') ||
                      (ascii_data[in+1] >= '0' && ascii_data[in+1] <= '9'))) {
                /* hexval */
                ch = _PyLong_DigitValue[ascii_data[in]] << 4;
                in++;
                ch |= _PyLong_DigitValue[ascii_data[in]];
                in++;
                odata[out++] = ch;
            }
            else {
              odata[out++] = '=';
            }
        }
        else if (header && ascii_data[in] == '_') {
            odata[out++] = ' ';
            in++;
        }
        else {
            odata[out] = ascii_data[in];
            in++;
            out++;
        }
    }
    PyMem_Free(stripped);
    return PyBytesWriter_FinishWithSize(writer, out);
}

static int
to_hex (unsigned char ch, unsigned char *s)
{
    unsigned int uvalue = ch;

    s[1] = "0123456789ABCDEF"[uvalue % 16];
    uvalue = (uvalue / 16);
    s[0] = "0123456789ABCDEF"[uvalue % 16];
    return 0;
}

/* XXX: This is ridiculously complicated to be backward compatible
 * (mostly) with the quopri module.  It doesn't re-create the quopri
 * module bug where text ending in CRLF has the CR encoded */

/*[clinic input]
binascii.b2a_qp

    data: Py_buffer
    quotetabs: bool = False
    istext: bool = True
    header: bool = False

Encode a string using quoted-printable encoding.

On encoding, when istext is set, newlines are not encoded, and white
space at end of lines is.  When istext is not set, \r and \n (CR/LF)
are both encoded.  When quotetabs is set, space and tabs are encoded.
[clinic start generated code]*/

static PyObject *
binascii_b2a_qp_impl(PyObject *module, Py_buffer *data, int quotetabs,
                     int istext, int header)
/*[clinic end generated code: output=e9884472ebb1a94c input=e9102879afb0defd]*/
{
    Py_ssize_t in, out;
    const unsigned char *databuf;
    Py_ssize_t datalen = 0, odatalen = 0;
    unsigned int linelen = 0;
    unsigned char ch;
    int crlf = 0;
    const unsigned char *p;

    databuf = data->buf;
    datalen = data->len;

    /* See if this string is using CRLF line ends */
    /* XXX: this function has the side effect of converting all of
     * the end of lines to be the same depending on this detection
     * here */
    p = (const unsigned char *) memchr(databuf, '\n', datalen);
    if ((p != NULL) && (p > databuf) && (*(p-1) == '\r'))
        crlf = 1;

    /* First, scan to see how many characters need to be encoded */
    in = 0;
    while (in < datalen) {
        Py_ssize_t delta = 0;
        if ((databuf[in] > 126) ||
            (databuf[in] == '=') ||
            (header && databuf[in] == '_') ||
            ((databuf[in] == '.') && (linelen == 0) &&
             (in + 1 == datalen || databuf[in+1] == '\n' ||
              databuf[in+1] == '\r' || databuf[in+1] == 0)) ||
            (!istext && ((databuf[in] == '\r') || (databuf[in] == '\n'))) ||
            ((databuf[in] == '\t' || databuf[in] == ' ') && (in + 1 == datalen)) ||
            ((databuf[in] < 33) &&
             (databuf[in] != '\r') && (databuf[in] != '\n') &&
             (quotetabs || ((databuf[in] != '\t') && (databuf[in] != ' ')))))
        {
            if ((linelen + 3) >= MAXLINESIZE) {
                linelen = 0;
                if (crlf)
                    delta += 3;
                else
                    delta += 2;
            }
            linelen += 3;
            delta += 3;
            in++;
        }
        else {
            if (istext &&
                ((databuf[in] == '\n') ||
                 ((in+1 < datalen) && (databuf[in] == '\r') &&
                 (databuf[in+1] == '\n'))))
            {
                linelen = 0;
                /* Protect against whitespace on end of line */
                if (in && ((databuf[in-1] == ' ') || (databuf[in-1] == '\t')))
                    delta += 2;
                if (crlf)
                    delta += 2;
                else
                    delta += 1;
                if (databuf[in] == '\r')
                    in += 2;
                else
                    in++;
            }
            else {
                if ((in + 1 != datalen) &&
                    (databuf[in+1] != '\n') &&
                    (linelen + 1) >= MAXLINESIZE) {
                    linelen = 0;
                    if (crlf)
                        delta += 3;
                    else
                        delta += 2;
                }
                linelen++;
                delta++;
                in++;
            }
        }
        if (PY_SSIZE_T_MAX - delta < odatalen) {
            PyErr_NoMemory();
            return NULL;
        }
        odatalen += delta;
    }

    PyBytesWriter *writer = PyBytesWriter_Create(odatalen);
    if (writer == NULL) {
        return NULL;
    }
    unsigned char *odata = PyBytesWriter_GetData(writer);

    in = out = linelen = 0;
    while (in < datalen) {
        if ((databuf[in] > 126) ||
            (databuf[in] == '=') ||
            (header && databuf[in] == '_') ||
            ((databuf[in] == '.') && (linelen == 0) &&
             (in + 1 == datalen || databuf[in+1] == '\n' ||
              databuf[in+1] == '\r' || databuf[in+1] == 0)) ||
            (!istext && ((databuf[in] == '\r') || (databuf[in] == '\n'))) ||
            ((databuf[in] == '\t' || databuf[in] == ' ') && (in + 1 == datalen)) ||
            ((databuf[in] < 33) &&
             (databuf[in] != '\r') && (databuf[in] != '\n') &&
             (quotetabs || ((databuf[in] != '\t') && (databuf[in] != ' ')))))
        {
            if ((linelen + 3 )>= MAXLINESIZE) {
                odata[out++] = '=';
                if (crlf) odata[out++] = '\r';
                odata[out++] = '\n';
                linelen = 0;
            }
            odata[out++] = '=';
            to_hex(databuf[in], &odata[out]);
            out += 2;
            in++;
            linelen += 3;
        }
        else {
            if (istext &&
                ((databuf[in] == '\n') ||
                 ((in+1 < datalen) && (databuf[in] == '\r') &&
                 (databuf[in+1] == '\n'))))
            {
                linelen = 0;
                /* Protect against whitespace on end of line */
                if (out && ((odata[out-1] == ' ') || (odata[out-1] == '\t'))) {
                    ch = odata[out-1];
                    odata[out-1] = '=';
                    to_hex(ch, &odata[out]);
                    out += 2;
                }

                if (crlf) odata[out++] = '\r';
                odata[out++] = '\n';
                if (databuf[in] == '\r')
                    in += 2;
                else
                    in++;
            }
            else {
                if ((in + 1 != datalen) &&
                    (databuf[in+1] != '\n') &&
                    (linelen + 1) >= MAXLINESIZE) {
                    odata[out++] = '=';
                    if (crlf) odata[out++] = '\r';
                    odata[out++] = '\n';
                    linelen = 0;
                }
                linelen++;
                if (header && databuf[in] == ' ') {
                    odata[out++] = '_';
                    in++;
                }
                else {
                    odata[out++] = databuf[in++];
                }
            }
        }
    }
    return PyBytesWriter_FinishWithSize(writer, out);
}

/* List of functions defined in the module */

static struct PyMethodDef binascii_module_methods[] = {
    BINASCII_A2B_UU_METHODDEF
    BINASCII_B2A_UU_METHODDEF
    BINASCII_A2B_BASE64_METHODDEF
    BINASCII_B2A_BASE64_METHODDEF
    BINASCII_B2A_ASCII85_METHODDEF
    BINASCII_A2B_ASCII85_METHODDEF
    BINASCII_A2B_BASE85_METHODDEF
    BINASCII_B2A_BASE85_METHODDEF
    BINASCII_A2B_BASE32_METHODDEF
    BINASCII_B2A_BASE32_METHODDEF
    BINASCII_A2B_HEX_METHODDEF
    BINASCII_B2A_HEX_METHODDEF
    BINASCII_HEXLIFY_METHODDEF
    BINASCII_UNHEXLIFY_METHODDEF
    BINASCII_CRC_HQX_METHODDEF
    BINASCII_CRC32_METHODDEF
    BINASCII_A2B_QP_METHODDEF
    BINASCII_B2A_QP_METHODDEF
    {NULL, NULL}                             /* sentinel */
};


/* Initialization function for the module (*must* be called PyInit_binascii) */
PyDoc_STRVAR(doc_binascii, "Conversion between binary data and ASCII");

static int
binascii_exec(PyObject *module)
{
    binascii_state *state = PyModule_GetState(module);
    if (state == NULL) {
        return -1;
    }

    state->Error = PyErr_NewException("binascii.Error", PyExc_ValueError, NULL);
    if (PyModule_AddObjectRef(module, "Error", state->Error) < 0) {
        return -1;
    }

    state->Incomplete = PyErr_NewException("binascii.Incomplete", NULL, NULL);
    if (PyModule_AddObjectRef(module, "Incomplete", state->Incomplete) < 0) {
        return -1;
    }

    if (PyModule_Add(module, "BASE64_ALPHABET",
        PyBytes_FromStringAndSize((const char *)table_b2a_base64, 64)) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "URLSAFE_BASE64_ALPHABET",
        PyBytes_FromString("ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                           "abcdefghijklmnopqrstuvwxyz"
                           "0123456789-_")) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "CRYPT_ALPHABET",
        PyBytes_FromString("./0123456789"
                           "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                           "abcdefghijklmnopqrstuvwxyz")) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "UU_ALPHABET",
        PyBytes_FromString(" !\"#$%&'()*+,-./"
                           "0123456789:;<=>?@"
                           "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                           "[\\]^_")) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "BINHEX_ALPHABET",
        PyBytes_FromString("!\"#$%&'()*+,-012345689@"
                           "ABCDEFGHIJKLMNPQRSTUVXYZ[`"
                           "abcdefhijklmpqr")) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "BASE85_ALPHABET",
        PyBytes_FromStringAndSize((const char *)table_b2a_base85, 85)) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "ASCII85_ALPHABET",
        PyBytes_FromStringAndSize((const char *)table_b2a_base85_a85, 85)) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "Z85_ALPHABET",
        PyBytes_FromString("0123456789"
                           "abcdefghijklmnopqrstuvwxyz"
                           /* clinic doesn't like '/' followed by '*' */
                           "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                           ".-:+=^!/\x2a?&<>()[]{}@%$#")) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "BASE32_ALPHABET",
        PyBytes_FromStringAndSize((const char *)table_b2a_base32, 32)) < 0)
    {
        return -1;
    }
    if (PyModule_Add(module, "BASE32HEX_ALPHABET",
        PyBytes_FromString("0123456789ABCDEFGHIJKLMNOPQRSTUV")) < 0)
    {
        return -1;
    }

    state->reverse_table_cache = PyDict_New();
    if (state->reverse_table_cache == NULL) {
        return -1;
    }

    return 0;
}

static PyModuleDef_Slot binascii_slots[] = {
    _Py_ABI_SLOT,
    {Py_mod_exec, binascii_exec},
    {Py_mod_multiple_interpreters, Py_MOD_PER_INTERPRETER_GIL_SUPPORTED},
    {Py_mod_gil, Py_MOD_GIL_NOT_USED},
    {0, NULL}
};

static int
binascii_traverse(PyObject *module, visitproc visit, void *arg)
{
    binascii_state *state = get_binascii_state(module);
    Py_VISIT(state->Error);
    Py_VISIT(state->Incomplete);
    Py_VISIT(state->reverse_table_cache);
    return 0;
}

static int
binascii_clear(PyObject *module)
{
    binascii_state *state = get_binascii_state(module);
    Py_CLEAR(state->Error);
    Py_CLEAR(state->Incomplete);
    Py_CLEAR(state->reverse_table_cache);
    return 0;
}

static void
binascii_free(void *module)
{
    binascii_clear((PyObject *)module);
}

static struct PyModuleDef binasciimodule = {
    PyModuleDef_HEAD_INIT,
    "binascii",
    doc_binascii,
    sizeof(binascii_state),
    binascii_module_methods,
    binascii_slots,
    binascii_traverse,
    binascii_clear,
    binascii_free
};

PyMODINIT_FUNC
PyInit_binascii(void)
{
    return PyModuleDef_Init(&binasciimodule);
}
