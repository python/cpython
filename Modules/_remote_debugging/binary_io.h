/******************************************************************************
 * Python Remote Debugging Module - Binary I/O Header
 *
 * This header provides declarations for high-performance binary file I/O
 * for profiling data with optional zstd compression.
 ******************************************************************************/

#ifndef Py_BINARY_IO_H
#define Py_BINARY_IO_H

#ifdef __cplusplus
extern "C" {
#endif

#include "Python.h"
#include "pycore_bitutils.h"
#include "pycore_hashtable.h"
#include <stdint.h>
#include <stdio.h>

/* ============================================================================
 * BINARY FORMAT CONSTANTS
 * ============================================================================ */

#define BINARY_FORMAT_MAGIC     0x54414348  /* "TACH" (Tachyon) in native byte order */
#define BINARY_FORMAT_MAGIC_SWAPPED 0x48434154  /* Byte-swapped magic for endianness detection */
#define BINARY_FORMAT_VERSION   2

/* Sentinel values for optional frame fields */
#define OPCODE_NONE             255  /* No opcode captured (u8 sentinel) */
#define LOCATION_NOT_AVAILABLE  (-1) /* lineno/column not available (zigzag sentinel) */

/* Conditional byte-swap macros for cross-endian file reading.
 * Uses Python's optimized byte-swap functions from pycore_bitutils.h */
#define SWAP16_IF(swap, x) ((swap) ? _Py_bswap16(x) : (x))
#define SWAP32_IF(swap, x) ((swap) ? _Py_bswap32(x) : (x))
#define SWAP64_IF(swap, x) ((swap) ? _Py_bswap64(x) : (x))

/* Header field offsets and sizes */
#define HDR_OFF_MAGIC        0
#define HDR_SIZE_MAGIC       4
#define HDR_OFF_VERSION      (HDR_OFF_MAGIC + HDR_SIZE_MAGIC)
#define HDR_SIZE_VERSION     4
#define HDR_OFF_PY_VERSION   (HDR_OFF_VERSION + HDR_SIZE_VERSION)
#define HDR_SIZE_PY_VERSION  4   /* 3 bytes: major, minor, micro + 1 reserved */
#define HDR_OFF_PY_MAJOR     HDR_OFF_PY_VERSION
#define HDR_OFF_PY_MINOR     (HDR_OFF_PY_VERSION + 1)
#define HDR_OFF_PY_MICRO     (HDR_OFF_PY_VERSION + 2)
#define HDR_OFF_START_TIME   (HDR_OFF_PY_VERSION + HDR_SIZE_PY_VERSION)
#define HDR_SIZE_START_TIME  8
#define HDR_OFF_INTERVAL     (HDR_OFF_START_TIME + HDR_SIZE_START_TIME)
#define HDR_SIZE_INTERVAL    8
#define HDR_OFF_SAMPLES      (HDR_OFF_INTERVAL + HDR_SIZE_INTERVAL)
#define HDR_SIZE_SAMPLES     8
#define HDR_OFF_THREADS      (HDR_OFF_SAMPLES + HDR_SIZE_SAMPLES)
#define HDR_SIZE_THREADS     4
#define HDR_OFF_STR_TABLE    (HDR_OFF_THREADS + HDR_SIZE_THREADS)
#define HDR_SIZE_STR_TABLE   8
#define HDR_OFF_FRAME_TABLE  (HDR_OFF_STR_TABLE + HDR_SIZE_STR_TABLE)
#define HDR_SIZE_FRAME_TABLE 8
#define HDR_OFF_COMPRESSION  (HDR_OFF_FRAME_TABLE + HDR_SIZE_FRAME_TABLE)
#define HDR_SIZE_COMPRESSION 4
#define HDR_OFF_CONFIG       (HDR_OFF_COMPRESSION + HDR_SIZE_COMPRESSION)
#define HDR_SIZE_CONFIG      4
#define FILE_HEADER_SIZE     (HDR_OFF_CONFIG + HDR_SIZE_CONFIG)
#define FILE_HEADER_PLACEHOLDER_SIZE 64

static_assert(FILE_HEADER_SIZE <= FILE_HEADER_PLACEHOLDER_SIZE,
              "FILE_HEADER_SIZE exceeds FILE_HEADER_PLACEHOLDER_SIZE");

/* Sample blocks */
#define BLOCK_MAGIC             "TBLK"
#define BLOCK_MAGIC_SIZE        (sizeof(BLOCK_MAGIC) - 1)
#define MAX_BLOCK_SIZE          (1024 * 1024)
#define MAX_BLOCK_STREAMS       4096

/* Block columns */
enum {
    COLUMN_STREAM_TABLE,
    COLUMN_SAMPLE_STREAM_IDS,
    COLUMN_TIMESTAMP_RESIDUALS,
    COLUMN_STATUS_BITMAPS,
    COLUMN_STACK_INSTRUCTIONS,
    COLUMN_FRAME_IDS,
    COLUMN_COUNT
};

/* Stream table entry offsets and sizes */
#define STM_OFF_THREAD_ID       0
#define STM_SIZE_THREAD_ID      sizeof(uint64_t)
#define STM_OFF_INTERPRETER_ID  (STM_OFF_THREAD_ID + STM_SIZE_THREAD_ID)
#define STM_SIZE_INTERPRETER_ID sizeof(uint32_t)
#define STREAM_ENTRY_SIZE       (STM_OFF_INTERPRETER_ID + STM_SIZE_INTERPRETER_ID)

static_assert(STREAM_ENTRY_SIZE == 12,
              "STREAM_ENTRY_SIZE must remain 12");

/* Footer field offsets and sizes */
#define FTR_OFF_STRINGS       0
#define FTR_SIZE_STRINGS      sizeof(uint32_t)
#define FTR_OFF_FRAMES        (FTR_OFF_STRINGS + FTR_SIZE_STRINGS)
#define FTR_SIZE_FRAMES       sizeof(uint32_t)
#define FTR_OFF_FILE_SIZE     (FTR_OFF_FRAMES + FTR_SIZE_FRAMES)
#define FTR_SIZE_FILE_SIZE    sizeof(uint64_t)
#define FTR_OFF_CHECKSUM      (FTR_OFF_FILE_SIZE + FTR_SIZE_FILE_SIZE)
#define FTR_SIZE_CHECKSUM     (2 * sizeof(uint64_t))
#define FILE_FOOTER_SIZE      (FTR_OFF_CHECKSUM + FTR_SIZE_CHECKSUM)

static_assert(FILE_FOOTER_SIZE == 32,
             "FILE_FOOTER_SIZE must remain 32");

/* Optional profiling statistics immediately precede the footer.  The
 * signature and size live at the end so readers can discover extensions
 * without changing the fixed header or moving streamed sample data. */
#define PROFILE_STATS_MAGIC       "TACHSTAT"
#define PROFILE_STATS_MAGIC_SIZE  8
#define PROFILE_STATS_VERSION     1
#define PST_OFF_DURATION          0
#define PST_SIZE_DURATION         8
#define PST_OFF_SAMPLE_RATE       (PST_OFF_DURATION + PST_SIZE_DURATION)
#define PST_SIZE_SAMPLE_RATE      8
#define PST_OFF_ERROR_RATE        (PST_OFF_SAMPLE_RATE + PST_SIZE_SAMPLE_RATE)
#define PST_SIZE_ERROR_RATE       8
#define PST_OFF_MISSED_SAMPLES    (PST_OFF_ERROR_RATE + PST_SIZE_ERROR_RATE)
#define PST_SIZE_MISSED_SAMPLES   8
#define PST_OFF_PRESENT           (PST_OFF_MISSED_SAMPLES + PST_SIZE_MISSED_SAMPLES)
#define PST_SIZE_PRESENT          4
#define PST_OFF_RESERVED          (PST_OFF_PRESENT + PST_SIZE_PRESENT)
#define PST_SIZE_RESERVED         4
#define PST_OFF_MAGIC             (PST_OFF_RESERVED + PST_SIZE_RESERVED)
#define PST_OFF_VERSION           (PST_OFF_MAGIC + PROFILE_STATS_MAGIC_SIZE)
#define PST_SIZE_VERSION          4
#define PST_OFF_SIZE              (PST_OFF_VERSION + PST_SIZE_VERSION)
#define PST_SIZE_SIZE             4
#define PROFILE_STATS_SIZE        (PST_OFF_SIZE + PST_SIZE_SIZE)
#define PROFILE_STATS_V1_SIZE     32
#define PROFILE_STATS_ERROR_RATE  0x01
#define PROFILE_STATS_MISSED      0x02

static_assert(PROFILE_STATS_SIZE == 56,
              "PROFILE_STATS_SIZE must remain 56");

/* Minimum on-disk bytes of a string (1) and frame (7) table entry. */
#define MIN_STRING_ENTRY_SIZE 1
#define MIN_FRAME_ENTRY_SIZE  7

/* Compression types */
#define COMPRESSION_NONE        0
#define COMPRESSION_ZSTD        1
#define COLUMN_CONSTANT         2  /* Column stored as one repeated byte */

/* Profiling configuration. The mode occupies the low three bits and is
 * stored plus one so zero remains compatible with files written before this
 * field was defined. Capture features are valid when bit 3 is set. */
#define PROFILING_CONFIG_MODE_MASK       0x7U
#define PROFILING_CONFIG_FEATURES_KNOWN  (1U << 3)
#define PROFILING_CONFIG_FEATURES_SHIFT  4
#define PROFILING_FEATURE_ALL_THREADS    (1U << 0)
#define PROFILING_FEATURE_NATIVE         (1U << 1)
#define PROFILING_FEATURE_GC             (1U << 2)
#define PROFILING_FEATURE_OPCODES        (1U << 3)
#define PROFILING_FEATURE_BLOCKING       (1U << 4)
#define PROFILING_FEATURE_MASK           0x1FU

/* Stack encoding types for delta compression */
#define STACK_REPEAT            0x00  /* RLE: identical to previous, with count */
#define STACK_REPLACE_SUFFIX    0x01  /* Keep outer frames, append new ones */
#define STACK_REUSE             0x02  /* Stack stored earlier in the block */

/* Maximum stack depth we'll buffer for delta encoding */
#define MAX_STACK_DEPTH         256

/* Writer's stack cache size per block */
#define STACK_CACHE_SIZE        4096
#define STACK_CACHE_BUCKET_SIZE 2
#define STACK_CACHE_BUCKET_COUNT \
    (STACK_CACHE_SIZE / STACK_CACHE_BUCKET_SIZE)

/* Initial capacities for dynamic arrays - sized to reduce reallocations */
#define INITIAL_STRING_CAPACITY 4096
#define INITIAL_FRAME_CAPACITY  4096
#define INITIAL_THREAD_CAPACITY 256
#define INITIAL_BLOCK_CAPACITY  256
#define INITIAL_BLOCK_STREAM_CAPACITY 16

/* ============================================================================
 * STATISTICS STRUCTURES
 * ============================================================================ */

/* Writer statistics - tracks encoding efficiency */
typedef struct {
    uint64_t repeat_records;      /* Number of RLE repeat records written */
    uint64_t repeat_samples;      /* Total samples encoded via RLE */
    uint64_t full_records;        /* Number of full stack records */
    uint64_t suffix_records;      /* Number of suffix match records */
    uint64_t reuse_records;       /* Number of stack reuse records */
    uint64_t total_frames_written;/* Total frame indices written */
    uint64_t frames_saved;        /* Frames avoided due to delta encoding */
    uint64_t bytes_written;       /* Total bytes written (before compression) */
} BinaryWriterStats;

/* Reader statistics - tracks reconstruction performance */
typedef struct {
    uint64_t repeat_records;      /* RLE records decoded */
    uint64_t repeat_samples;      /* Samples decoded from RLE */
    uint64_t full_records;        /* Full stack records decoded */
    uint64_t suffix_records;      /* Suffix match records decoded */
    uint64_t reuse_records;       /* Stack reuse records decoded */
    uint64_t total_samples;       /* Total samples reconstructed */
    uint64_t stack_reconstructions; /* Number of stack array reconstructions */
} BinaryReaderStats;

/* ============================================================================
 * PLATFORM ABSTRACTION
 * ============================================================================ */

#if defined(__linux__) || defined(__APPLE__)
    #include <sys/mman.h>
    #include <unistd.h>
    #include <sys/stat.h>
    #include <fcntl.h>
    #define USE_MMAP 1
#else
    #define USE_MMAP 0
#endif

/* 64-bit file position support for files larger than 2GB.
 * On POSIX: use ftello/fseeko with off_t (already 64-bit on 64-bit systems)
 * On Windows: use _ftelli64/_fseeki64 with __int64 */
#if defined(_WIN32) || defined(_WIN64)
    #include <io.h>
    typedef __int64 file_offset_t;
    #define FTELL64(fp) _ftelli64(fp)
    #define FSEEK64(fp, offset, whence) _fseeki64(fp, offset, whence)
#else
    /* POSIX - off_t is 64-bit on 64-bit systems, ftello/fseeko handle large files */
    typedef off_t file_offset_t;
    #define FTELL64(fp) ftello(fp)
    #define FSEEK64(fp, offset, whence) fseeko(fp, offset, whence)
#endif

/* Forward declare zstd types if available */
#ifdef HAVE_ZSTD
#include <zstd.h>
#endif

/* Branch prediction hints - same as Objects/obmalloc.c */
#if (defined(__clang__) || (defined(__GNUC__) && (__GNUC__ > 2))) && defined(__OPTIMIZE__)
#  define UNLIKELY(value) __builtin_expect((value), 0)
#  define LIKELY(value) __builtin_expect((value), 1)
#else
#  define UNLIKELY(value) (value)
#  define LIKELY(value) (value)
#endif

/* ============================================================================
 * BINARY WRITER STRUCTURES
 * ============================================================================ */

/* zstd compression state (only used if HAVE_ZSTD defined) */
typedef struct {
#ifdef HAVE_ZSTD
    ZSTD_CCtx *cctx;  /* Modern API: CCtx and CStream are the same since v1.3.0 */
#else
    void *cctx;  /* Placeholder */
#endif
} ZstdCompressor;

/* Frame entry - combines all frame data for better cache locality.
 * Stores full source position (line, end_line, column, end_column) and opcode.
 * Delta values are computed during serialization for efficiency. */
typedef struct {
    uint32_t filename_idx;
    uint32_t funcname_idx;
    int32_t lineno;         /* Start line number (-1 for synthetic frames) */
    int32_t end_lineno;     /* End line number (-1 if not available) */
    int32_t column;         /* Start column in UTF-8 bytes (-1 if not available) */
    int32_t end_column;     /* End column in UTF-8 bytes (-1 if not available) */
    uint8_t opcode;         /* Python opcode (0-254) or OPCODE_NONE (255) */
} FrameEntry;

/* Frame key for hash table lookup - includes all fields for proper deduplication */
typedef struct {
    uint32_t filename_idx;
    uint32_t funcname_idx;
    int32_t lineno;
    int32_t end_lineno;
    int32_t column;
    int32_t end_column;
    uint8_t opcode;
} FrameKey;

/* One entry per (thread, interpreter) pair seen in the file */
typedef struct {
    uint64_t thread_id;
    uint32_t interpreter_id;

    /* Stream index in the current block, or UINT32_MAX */
    uint32_t block_stream_index;
} ThreadEntry;

/* Delta encoding state of a stream, reset with each block */
typedef struct {
    uint64_t prev_timestamp;
    size_t thread_index;
    uint32_t current_repeat;

    /* Previous stack for delta encoding (frame indices, innermost first) */
    size_t prev_stack_depth;
    uint32_t prev_stack[MAX_STACK_DEPTH];
} BlockStream;

/* Limit errors occur before emitting an incomplete sample. Other write
 * failures may leave partial records and must prevent finalization. */
typedef enum {
    BINARY_WRITER_OPEN,
    BINARY_WRITER_LIMIT_REACHED,
    BINARY_WRITER_BROKEN,
} BinaryWriterState;

/* Byte buffer for block data */
typedef struct {
    uint8_t *data;
    size_t size;
    size_t capacity;
} ByteBuffer;

/* Column size and encoding */
typedef struct {
    uint32_t decoded_size;
    uint32_t stored_size;
    uint8_t encoding;
} ColumnDescriptor;

/* Block header as stored in the file */
typedef struct {
    uint32_t sample_count;
    uint64_t base_timestamp;
    uint8_t frame_width;
    uint8_t common_status_flags;
    uint8_t status_bitmap_flags;
    ColumnDescriptor columns[COLUMN_COUNT];
} BlockHeader;

/* Complete stack that later samples can REUSE */
typedef struct {
    Py_uhash_t hash;
    uint32_t offset;
    uint32_t depth;
} StackCacheEntry;

/* REPEAT instruction position and count */
typedef struct {
    uint32_t offset;
    uint32_t count;
} Repeat;

/* Samples buffered until the next flush */
typedef struct {
    ByteBuffer columns[COLUMN_COUNT];
    ByteBuffer repeats;
    ByteBuffer transformed;
    ByteBuffer compressed;
    ByteBuffer output;
    StackCacheEntry cache[STACK_CACHE_BUCKET_COUNT][STACK_CACHE_BUCKET_SIZE];
    BlockStream *streams;
    size_t stream_capacity;
    uint64_t base_timestamp;
    uint32_t sample_count;
    uint32_t stream_count;
    uint32_t max_frame;
    size_t size;
} SampleBlock;

/* Main binary writer structure */
typedef struct {
    FILE *fp;
    BinaryWriterState state;
    SampleBlock *block;

    /* Compression */
    int compression_type;
    ZstdCompressor zstd;

    /* Metadata */
    uint64_t start_time_us;
    uint64_t sample_interval_us;
    uint64_t total_samples;
    double duration_sec;
    double sample_rate;
    double error_rate;
    double missed_samples;
    uint32_t profile_stats_present;
    int has_profile_stats;
    int profiling_mode;
    int capture_features;

    /* String hash table: PyObject* -> uint32_t index */
    _Py_hashtable_t *string_hash;
    /* String storage: array of UTF-8 encoded strings */
    char **strings;
    size_t *string_lengths;
    size_t string_count;
    size_t string_capacity;

    /* Frame hash table: FrameKey* -> uint32_t index */
    _Py_hashtable_t *frame_hash;
    /* Frame storage: combined struct for better cache locality */
    FrameEntry *frame_entries;
    size_t frame_count;
    size_t frame_capacity;

    /* Thread timestamp tracking for delta encoding - combined for cache locality */
    ThreadEntry *thread_entries;
    size_t thread_count;
    size_t thread_capacity;

    /* Statistics */
    BinaryWriterStats stats;
} BinaryWriter;

/* ============================================================================
 * BINARY READER STRUCTURES
 * ============================================================================ */

typedef struct {
    uint32_t frame_index;
    PyObject *frame_info;
} ReaderFrameCacheEntry;

/* Decoded sample block */
typedef struct {
    BlockHeader header;
    uint32_t stream_count;
    uint32_t frame_count;
    ByteBuffer columns[COLUMN_COUNT];
    const uint32_t *stream_ids;
    const uint64_t *timestamps;
    const uint8_t *statuses;
    const uint32_t *frames;
    size_t instruction_offset;
    uint32_t frame_offset;
} DecodedBlock;

/* Per-stream replay state */
typedef struct {
    uint64_t thread_id;
    uint32_t interpreter_id;
    uint64_t prev_timestamp;
    uint32_t current_stack[MAX_STACK_DEPTH];
    size_t current_stack_depth;
    uint32_t pending_repeats;
    int has_stack;
    PyObject *batch;
    uint8_t batch_status;
} ReaderBlockStream;

/* Main binary reader structure */
typedef struct {
#if USE_MMAP
    uint8_t *mapped_data;
    size_t mapped_size;
    size_t page_size;
#else
    FILE *fp;
    size_t file_size;
    uint8_t *table_data;
    ByteBuffer sample_window;
    size_t sample_window_start;
#endif

    /* Decompression state */
    int compression_type;
#ifdef HAVE_ZSTD
    ZSTD_DCtx *dctx;
#endif

    /* Header metadata */
    uint8_t py_major;
    uint8_t py_minor;
    uint8_t py_micro;
    int needs_swap;  /* Non-zero if file was written on different-endian system */
    uint64_t start_time_us;
    uint64_t sample_interval_us;
    uint64_t sample_count;
    uint32_t thread_count;
    double duration_sec;
    double sample_rate;
    double error_rate;
    double missed_samples;
    uint32_t profile_stats_present;
    int has_profile_stats;
    uint64_t string_table_offset;
    uint64_t frame_table_offset;
    int profiling_mode;
    int capture_features;

    /* Parsed string table: array of Python string objects */
    PyObject **strings;
    uint32_t strings_count;

    /* Parsed frame table: array of FrameEntry structures */
    FrameEntry *frames;
    uint32_t frames_count;
    ReaderFrameCacheEntry *frame_info_cache;
    size_t frame_info_cache_size;

    /* Sample data region */
    uint8_t *sample_data;
    size_t sample_data_size;

    ByteBuffer block_data;
    ByteBuffer block_stream_ids;
    ByteBuffer block_timestamps;
    ByteBuffer block_statuses;
    ByteBuffer block_frames;
    ReaderBlockStream *block_streams;
    size_t block_stream_capacity;
    int replaying;

    /* Threads seen during replay */
    ThreadEntry *thread_states;
    size_t thread_state_count;
    size_t thread_state_capacity;

    /* Statistics */
    BinaryReaderStats stats;
} BinaryReader;

/* ============================================================================
 * VARINT ENCODING/DECODING (INLINE FOR PERFORMANCE)
 * ============================================================================ */

/* Encode unsigned 64-bit varint (LEB128). Returns bytes written. */
static inline size_t
encode_varint_u64(uint8_t *buf, uint64_t value)
{
    /* Fast path for single-byte values (0-127) - very common case */
    if (value < 0x80) {
        buf[0] = (uint8_t)value;
        return 1;
    }

    size_t i = 0;
    while (value >= 0x80) {
        buf[i++] = (uint8_t)((value & 0x7F) | 0x80);
        value >>= 7;
    }
    buf[i++] = (uint8_t)(value & 0x7F);
    return i;
}

/* Encode unsigned 32-bit varint. Returns bytes written. */
static inline size_t
encode_varint_u32(uint8_t *buf, uint32_t value)
{
    return encode_varint_u64(buf, value);
}

/* Encode signed 32-bit varint (zigzag encoding). Returns bytes written. */
static inline size_t
encode_varint_i32(uint8_t *buf, int32_t value)
{
    /* Zigzag encode: map signed to unsigned */
    uint32_t zigzag = ((uint32_t)value << 1) ^ (uint32_t)(value >> 31);
    return encode_varint_u32(buf, zigzag);
}

/* Encode signed 64-bit varint (zigzag encoding). Returns bytes written. */
static inline size_t
encode_varint_i64(uint8_t *buf, int64_t value)
{
    uint64_t zigzag = ((uint64_t)value << 1) ^ (uint64_t)(value >> 63);
    return encode_varint_u64(buf, zigzag);
}

/* Decode unsigned 64-bit varint (LEB128). Updates offset only on success.
 * On error (overflow or incomplete), offset is NOT updated, allowing callers
 * to detect errors via (offset == prev_offset) check. Sets PyErr on error. */
static inline uint64_t
decode_varint_u64(const uint8_t *data, size_t *offset, size_t max_size)
{
    size_t pos = *offset;
    uint64_t result = 0;
    int shift = 0;

    /* Fast path for single-byte varints (0-127) - most common case */
    if (LIKELY(pos < max_size && (data[pos] & 0x80) == 0)) {
        *offset = pos + 1;
        return data[pos];
    }

    while (pos < max_size) {
        uint8_t byte = data[pos++];
        result |= (uint64_t)(byte & 0x7F) << shift;
        if ((byte & 0x80) == 0) {
            *offset = pos;
            return result;
        }
        shift += 7;
        if (UNLIKELY(shift >= 64)) {
            PyErr_SetString(PyExc_ValueError, "Invalid or incomplete varint in binary data");
            return 0;
        }
    }

    PyErr_SetString(PyExc_ValueError, "Invalid or incomplete varint in binary data");
    return 0;
}

/* Decode unsigned 32-bit varint. If value exceeds UINT32_MAX, treats as error. */
static inline uint32_t
decode_varint_u32(const uint8_t *data, size_t *offset, size_t max_size)
{
    size_t saved_offset = *offset;
    uint64_t value = decode_varint_u64(data, offset, max_size);
    if (*offset == saved_offset) {
        return 0;  /* decode_varint_u64 already set PyErr */
    }
    if (UNLIKELY(value > UINT32_MAX)) {
        *offset = saved_offset;
        PyErr_SetString(PyExc_ValueError, "Invalid or incomplete varint in binary data");
        return 0;
    }
    return (uint32_t)value;
}

/* Decode signed 32-bit varint (zigzag encoding). */
static inline int32_t
decode_varint_i32(const uint8_t *data, size_t *offset, size_t max_size)
{
    size_t saved_offset = *offset;
    uint32_t zigzag = decode_varint_u32(data, offset, max_size);
    if (*offset == saved_offset) {
        return 0;  /* decode_varint_u32 already set PyErr */
    }
    return (int32_t)((zigzag >> 1) ^ -(int32_t)(zigzag & 1));
}

/* Decode signed 64-bit varint (zigzag encoding). */
static inline int64_t
decode_varint_i64(const uint8_t *data, size_t *offset, size_t max_size)
{
    size_t saved_offset = *offset;
    uint64_t zigzag = decode_varint_u64(data, offset, max_size);
    if (*offset == saved_offset) {
        return 0;  /* decode_varint_u64 already set PyErr */
    }
    return (int64_t)((zigzag >> 1) ^ (0 - (zigzag & 1)));
}

/* ============================================================================
 * SHARED UTILITY FUNCTIONS
 * ============================================================================ */

/* Grow a byte buffer to hold at least size bytes */
static inline int
buffer_reserve(ByteBuffer *buffer, size_t size)
{
    if (size <= buffer->capacity) {
        return 0;
    }
    size_t capacity = buffer->capacity ? buffer->capacity
                                       : INITIAL_BLOCK_CAPACITY;
    while (capacity < size) {
        if (capacity > SIZE_MAX / 2) {
            PyErr_NoMemory();
            return -1;
        }
        capacity *= 2;
    }
    uint8_t *data = PyMem_Realloc(buffer->data, capacity);
    if (data == NULL) {
        PyErr_NoMemory();
        return -1;
    }
    buffer->data = data;
    buffer->capacity = capacity;
    return 0;
}

static inline void
buffer_clear(ByteBuffer *buffer)
{
    PyMem_Free(buffer->data);
    buffer->data = NULL;
    buffer->size = 0;
    buffer->capacity = 0;
}

/* Bytes in one status bitmap */
static inline size_t
status_bitmap_size(uint32_t sample_count)
{
    return ((size_t)sample_count + CHAR_BIT - 1) / CHAR_BIT;
}

static inline unsigned
stream_id_bit_width(uint32_t stream_count)
{
    return stream_count <= 1
        ? 0
        : (unsigned)_Py_bit_length(stream_count - 1);
}

static inline size_t
stream_id_column_size(uint32_t sample_count, uint32_t stream_count)
{
    unsigned width = stream_id_bit_width(stream_count);
    return ((size_t)sample_count * width + CHAR_BIT - 1) / CHAR_BIT;
}

/* Generic array growth - returns new pointer or NULL (sets PyErr_NoMemory)
 * Includes overflow checking for capacity doubling and allocation size. */
static inline void *
grow_array(void *ptr, size_t *capacity, size_t elem_size)
{
    size_t old_cap = *capacity;

    /* Check for overflow when doubling capacity */
    if (old_cap > SIZE_MAX / 2) {
        PyErr_SetString(PyExc_OverflowError, "Array capacity overflow");
        return NULL;
    }
    size_t new_cap = old_cap * 2;

    /* Check for overflow when calculating allocation size */
    if (new_cap > SIZE_MAX / elem_size) {
        PyErr_SetString(PyExc_OverflowError, "Array allocation size overflow");
        return NULL;
    }

    void *new_ptr = PyMem_Realloc(ptr, new_cap * elem_size);
    if (new_ptr) {
        *capacity = new_cap;
    } else {
        PyErr_NoMemory();
    }
    return new_ptr;
}

static inline int
grow_array_inplace(void **ptr_addr, size_t count, size_t *capacity, size_t elem_size)
{
    if (count < *capacity) {
        return 0;
    }
    void *tmp = grow_array(*ptr_addr, capacity, elem_size);
    if (tmp == NULL) {
        return -1;
    }
    *ptr_addr = tmp;
    return 0;
}

#define GROW_ARRAY(ptr, count, cap, type) \
    grow_array_inplace((void**)&(ptr), (count), &(cap), sizeof(type))

/* ============================================================================
 * BINARY WRITER API
 * ============================================================================ */

/*
 * Create a new binary writer.
 *
 * Arguments:
 *   path: Path to output file
 *   sample_interval_us: Sampling interval in microseconds
 *   compression_type: COMPRESSION_NONE or COMPRESSION_ZSTD
 *   start_time_us: Start timestamp in microseconds (from time.monotonic() * 1e6)
 *   profiling_mode: PROFILING_MODE_* value, or -1 if unknown
 *   capture_features: PROFILING_FEATURE_* bit mask, or -1 if unknown
 *
 * Returns:
 *   New BinaryWriter* on success, NULL on failure (PyErr set)
 */
BinaryWriter *binary_writer_create(
    PyObject *path,
    uint64_t sample_interval_us,
    int compression_type,
    uint64_t start_time_us,
    int profiling_mode,
    int capture_features
);

/*
 * Write a sample to the binary file.
 *
 * Arguments:
 *   writer: Writer from binary_writer_create
 *   stack_frames: List of InterpreterInfo struct sequences
 *   timestamp_us: Current timestamp in microseconds (from time.monotonic() * 1e6)
 *
 * Returns:
 *   0 on success, -1 on failure (PyErr set)
 */
int binary_writer_write_sample(
    BinaryWriter *writer,
    PyObject *stack_frames,
    uint64_t timestamp_us
);

/*
 * Finalize and close the binary file.
 * Writes string/frame tables, footer, and updates header.
 *
 * Arguments:
 *   writer: Writer to finalize
 *
 * Returns:
 *   0 on success, -1 on failure (PyErr set)
 */
int binary_writer_finalize(BinaryWriter *writer);

/* Store measured statistics to write during finalization. */
int binary_writer_set_stats(
    BinaryWriter *writer,
    double duration_sec,
    double sample_rate,
    double error_rate,
    double missed_samples,
    uint32_t present
);

/*
 * Destroy a binary writer and free all resources.
 * Safe to call even if writer is partially initialized.
 *
 * Arguments:
 *   writer: Writer to destroy (may be NULL)
 */
void binary_writer_destroy(BinaryWriter *writer);

/* ============================================================================
 * BINARY READER API
 * ============================================================================ */

/*
 * Open a binary file for reading.
 *
 * Arguments:
 *   path: Path to input file
 *
 * Returns:
 *   New BinaryReader* on success, NULL on failure (PyErr set)
 */
BinaryReader *binary_reader_open(PyObject *path);

/*
 * Replay samples from binary file through a collector.
 *
 * Arguments:
 *   reader: Reader from binary_reader_open
 *   collector: Python collector with collect() method
 *   progress_callback: Optional callable(current, total) or NULL
 *
 * Returns:
 *   Number of samples replayed on success, -1 on failure (PyErr set)
 */
Py_ssize_t binary_reader_replay(
    BinaryReader *reader,
    PyObject *collector,
    PyObject *progress_callback
);

/*
 * Get metadata about the binary file.
 *
 * Arguments:
 *   reader: Reader from binary_reader_open
 *
 * Returns:
 *   Dict with file metadata on success, NULL on failure (PyErr set)
 */
PyObject *binary_reader_get_info(BinaryReader *reader);

/*
 * Close a binary reader and free all resources.
 *
 * Arguments:
 *   reader: Reader to close (may be NULL)
 */
void binary_reader_close(BinaryReader *reader);

/* ============================================================================
 * STATISTICS FUNCTIONS
 * ============================================================================ */

/*
 * Get writer statistics as a Python dict.
 *
 * Arguments:
 *   writer: Writer to get stats from
 *
 * Returns:
 *   Dict with statistics on success, NULL on failure (PyErr set)
 */
PyObject *binary_writer_get_stats(BinaryWriter *writer);

/*
 * Decoded bytes of the samples buffered in the current block, not yet
 * counted in the writer's bytes_written statistic.
 */
size_t binary_writer_buffered_size(BinaryWriter *writer);

/*
 * Get reader statistics as a Python dict.
 *
 * Arguments:
 *   reader: Reader to get stats from
 *
 * Returns:
 *   Dict with statistics on success, NULL on failure (PyErr set)
 */
PyObject *binary_reader_get_stats(BinaryReader *reader);

/* ============================================================================
 * UTILITY FUNCTIONS
 * ============================================================================ */

/*
 * Check if zstd compression is available.
 *
 * Returns:
 *   1 if zstd available, 0 otherwise
 */
int binary_io_zstd_available(void);

/*
 * Get the best available compression type.
 *
 * Returns:
 *   COMPRESSION_ZSTD if available, COMPRESSION_NONE otherwise
 */
int binary_io_get_best_compression(void);

#ifdef __cplusplus
}
#endif

#endif /* Py_BINARY_IO_H */
