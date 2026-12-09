/* SPDX-License-Identifier: Apache-2.0 OR MIT */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int MPP_RET;
typedef int32_t RK_S32;
typedef uint32_t RK_U32;
typedef uint8_t RK_U8;
typedef int64_t RK_S64;
#define MPP_OK 0
#define MPP_ERR_VALUE (-2)
#define AV1_NUM_REF_FRAMES 8
#define AV1_REFS_PER_FRAME 7
#define AV1_FRAME_KEY 0
#define AV1_FRAME_INTER 1
#define AV1_FRAME_INTRA_ONLY 2
#define AV1_FRAME_SWITCH 3
#define AV1_REF_FRAME_LAST 1
#define AV1_REF_FRAME_LAST2 2
#define AV1_REF_FRAME_LAST3 3
#define AV1_REF_FRAME_GOLDEN 4
#define AV1_REF_FRAME_BWDREF 5
#define AV1_REF_FRAME_ALTREF2 6
#define AV1_REF_FRAME_ALTREF 7
#define AV1_OBU_SEQUENCE_HEADER 1
#define AV1_OBU_TEMPORAL_DELIMITER 2
#define AV1_OBU_FRAME_HEADER 3
#define AV1_OBU_TILE_GROUP 4
#define AV1_OBU_METADATA 5
#define AV1_OBU_FRAME 6
#define AV1_OBU_REDUNDANT_FRAME_HEADER 7
#define AV1_OBU_TILE_LIST 8
#define AV1_OBU_PADDING 15
#define MPP_VIDEO_CodingAV1 12
#define MPP_ARRAY_ELEMS(a) (sizeof(a) / sizeof((a)[0]))
#define mpp_err(...) ((void)0)
#define mpp_err_f(...) ((void)0)
#define av1d_dbg(...) ((void)0)
#define av1d_dbg_func(...) ((void)0)
#define MPP_FREE(p) do { free(p); (p) = NULL; } while (0)

static int frees;
static void tracked_free(void *p) { assert(p); frees++; free(p); }
#define mpp_free(p) tracked_free(p)

typedef struct { int puts; } Buffer;
typedef Buffer *MppBuffer;
typedef struct { MppBuffer buffer; int errinfo; RK_S64 pts, dts; } MppFrameImpl;
typedef MppFrameImpl *MppFrame;
typedef struct { int apply_grain, seed; } AV1FilmGrainParams;
typedef struct { int wmtype, wmmat[6]; } AV1WarpedMotion;
typedef struct {
    RK_S32 ref_count;
    RK_U32 invisible, is_output;
    RK_U32 lst_frame_offset, lst2_frame_offset, lst3_frame_offset;
    RK_U32 gld_frame_offset, bwd_frame_offset, alt2_frame_offset, alt_frame_offset;
    RK_U32 is_intra_frame, intra_only;
} Av1RefInfo;
typedef struct {
    MppFrame f;
    RK_S32 slot_index, temporal_id, spatial_id;
    RK_U8 order_hint;
    AV1WarpedMotion gm_params[8];
    RK_U8 skip_mode_frame_idx[2];
    AV1FilmGrainParams film_grain;
    RK_U8 coded_lossless;
    Av1RefInfo *ref;
} AV1FrameIInfo;
typedef struct {
    int valid, frame_id, upscaled_width, frame_width, frame_height;
    int render_width, render_height, frame_type, subsampling_x, subsampling_y;
    int bit_depth, order_hint;
    int8_t loop_filter_ref_deltas[8], loop_filter_mode_deltas[2];
    RK_U8 feature_enabled[8][8];
    int16_t feature_value[8][8];
} AV1RefFrameState;
typedef struct {
    struct { int subsampling_x, subsampling_y; } color_config;
    int operating_point_idc[32];
} AV1SeqHeader;
typedef struct {
    RK_U8 show_existing_frame, frame_to_show_map_idx, frame_type;
    RK_U8 show_frame, refresh_frame_flags, order_hint, ref_frame_idx[7];
    int current_frame_id;
    int8_t loop_filter_ref_deltas[8], loop_filter_mode_deltas[2];
    RK_U8 feature_enabled[8][8];
    int16_t feature_value[8][8];
} AV1FrameHeader;
typedef struct { RK_S32 tg_start, tg_end; } AV1TileGroup;
typedef struct { int spatial_id, temporal_id; } AV1OBUHeader;
typedef struct {
    AV1OBUHeader header;
    union {
        AV1SeqHeader seq_header;
        AV1FrameHeader frame_header;
        struct { AV1FrameHeader header; AV1TileGroup tile_group; } frame;
        AV1TileGroup tile_group;
    } payload;
} AV1OBU;
typedef struct { RK_U32 type; RK_U8 *data; size_t data_size; AV1OBU obu; } Av1ObuUnit;
typedef struct { RK_U8 *data; size_t data_size; RK_S32 nb_units; Av1ObuUnit *units; } Av1UnitFragment;
typedef struct { int value; } Cdfs;
typedef struct {
    AV1SeqHeader *seq_header, *seq_ref;
    AV1FrameHeader *frame_header;
    Av1UnitFragment current_obu;
    int seen_frame_header;
    RK_U8 *frame_header_data;
    size_t frame_header_size;
    AV1FrameIInfo ref[8], cur_frame;
    AV1RefFrameState ref_s[8];
    void *hdr_dynamic_meta;
    RK_U32 hdr_dynamic;
    RK_S32 operating_point_idc, operating_point, bit_depth, order_hint;
    RK_S32 frame_width, frame_height, upscaled_width, render_width, render_height;
    RK_S32 tile_num, eos;
    RK_U32 tile_offset, refresh_frame_flags;
    Cdfs *cdfs, *cdfs_ndvc, default_cdfs, default_cdfs_ndvc;
    RK_S64 pts, dts;
} Av1Codec;

enum { SLOT_CODEC_USE, SLOT_HAL_INPUT, SLOT_QUEUE_USE, SLOT_HAL_OUTPUT,
       SLOT_BUFFER, SLOT_FRAME, SLOT_FRAME_PTR, QUEUE_DISPLAY };
typedef struct {
    int has_frame, codec, hal_input, hal_output, queue, codec_clears, queries;
    MppFrameImpl frame;
    Buffer buffer;
} Slot;
typedef struct { Slot slot[25]; int input_sets, output_sets, allocations, displays; } Slots;
typedef Slots *MppBufSlots;
typedef struct { RK_U8 data[4]; size_t length; RK_S64 pts, dts; } Packet;
typedef Packet *MppPacket;
typedef struct {
    int valid, output, refer[7];
    struct { void *data; int number; } syntax;
    struct { int ref_err, eos; } flags;
    MppPacket input_packet;
} HalDecTask;
typedef struct {
    void *priv_data;
    MppBufSlots slots;
    MppPacket pkt;
    int pic_params;
    struct { struct { int enable_hdr_meta; } base; } *cfg;
    RK_U32 frame_header_cnt, is_new_frame, stream_offset;
    int eos;
} Av1DecCtx;

static Slot *slot_at(Slots *s, int i) { assert(i >= 0 && i < 25); return &s->slot[i]; }
static void maybe_release(Slot *s) {
    if (!s->codec && !s->hal_input && !s->hal_output && !s->queue)
        s->has_frame = 0;
}
static void mpp_buffer_put(MppBuffer b) { assert(b); assert(++b->puts == 1); }
static void mpp_buf_slot_get_prop(Slots *s, int idx, int prop, void *out) {
    Slot *slot = slot_at(s, idx);
    if (prop == SLOT_BUFFER) { *(MppBuffer *)out = slot->frame.buffer; return; }
    assert(slot->has_frame); /* same invariant as production SLOT_FRAME_PTR */
    if (prop == SLOT_FRAME_PTR) {
        slot->queries++;
        *(MppFrame *)out = &slot->frame;
    } else {
        assert(prop == SLOT_FRAME);
        assert(*(MppFrame *)out);
        **(MppFrame *)out = slot->frame; /* MPP copies into the owned MppFrame */
    }
}
static void mpp_buf_slot_set_flag(Slots *s, int idx, int flag) {
    Slot *slot = slot_at(s, idx);
    assert(slot->has_frame);
    if (flag == SLOT_CODEC_USE) slot->codec = 1;
    else if (flag == SLOT_HAL_INPUT) { slot->hal_input++; s->input_sets++; }
    else if (flag == SLOT_HAL_OUTPUT) { slot->hal_output++; s->output_sets++; }
    else { assert(flag == SLOT_QUEUE_USE); slot->queue++; }
}
static void mpp_buf_slot_clr_flag(Slots *s, int idx, int flag) {
    Slot *slot = slot_at(s, idx);
    if (flag == SLOT_CODEC_USE) { assert(slot->codec); slot->codec = 0; slot->codec_clears++; }
    else if (flag == SLOT_HAL_INPUT) { assert(slot->hal_input > 0); slot->hal_input--; }
    else if (flag == SLOT_HAL_OUTPUT) { assert(slot->hal_output > 0); slot->hal_output--; }
    else { assert(flag == SLOT_QUEUE_USE && slot->queue > 0); slot->queue--; }
    maybe_release(slot);
}
static void mpp_buf_slot_enqueue(Slots *s, int idx, int queue) {
    assert(queue == QUEUE_DISPLAY && slot_at(s, idx)->has_frame); s->displays++;
}
static void mpp_frame_set_hdr_dynamic_meta(MppFrame f, void *m) { assert(f && m); }
static void fill_hdr_meta_to_frame(MppFrame f, int codec) { assert(f && codec == MPP_VIDEO_CodingAV1); }
static void mpp_frame_set_pts(MppFrame f, RK_S64 pts) { assert(f); f->pts = pts; }
static void mpp_frame_set_dts(MppFrame f, RK_S64 dts) { assert(f); f->dts = dts; }
static int mpp_frame_get_errinfo(MppFrame f) { assert(f); return f->errinfo; }
static int mpp_log2(unsigned v) { int n = -1; while (v) { v >>= 1; n++; } return n; }
static void *mpp_packet_get_pos(Packet *p) { return p->data; }
static size_t mpp_packet_get_length(Packet *p) { return p->length; }
static RK_S64 mpp_packet_get_pts(Packet *p) { return p->pts; }
static RK_S64 mpp_packet_get_dts(Packet *p) { return p->dts; }

/* OBU injection is a boundary adapter, not an AV1 bitstream parser. */
static int av1d_get_fragment_units(Av1UnitFragment *f) { (void)f; return MPP_OK; }
static int av1d_read_fragment_uints(Av1Codec *s, Av1UnitFragment *f) { (void)s; (void)f; return MPP_OK; }
static int av1d_set_context_with_seq(Av1DecCtx *ctx, const AV1SeqHeader *seq) { (void)ctx; (void)seq; return MPP_OK; }
static int get_pixel_format(Av1DecCtx *ctx) { (void)ctx; return MPP_OK; }
static int get_tiles_info(Av1DecCtx *ctx, const AV1TileGroup *g) { (void)ctx; (void)g; return MPP_OK; }
/* Boundary reset: production av1d_fragment_reset clears these exact fields. */
static int av1d_fragment_reset(Av1UnitFragment *f) {
    for (int i = 0; i < f->nb_units; i++) {
        memset(&f->units[i].obu, 0, sizeof(f->units[i].obu));
        f->units[i].data = NULL; f->units[i].data_size = 0;
    }
    f->nb_units = 0; f->data = NULL; f->data_size = 0;
    return MPP_OK;
}
static int inject_bad_current;
static int av1d_parser2_syntax(Av1DecCtx *ctx) {
    if (inject_bad_current) ((Av1Codec *)ctx->priv_data)->cur_frame.ref->ref_count = 0;
    return MPP_OK;
}
static MPP_RET av1d_frame_unref(Av1DecCtx *, AV1FrameIInfo *);
/* Unmodified set_current_frame is outside the compiled lifecycle surface.
 * Allocate an output at the MPP boundary, with a codec hold and HAL output hold.
 * It still invokes the REAL unref when replacing the previous current frame. */
static int set_current_frame(Av1DecCtx *ctx) {
    Av1Codec *s = ctx->priv_data;
    if (s->cur_frame.ref) assert(av1d_frame_unref(ctx, &s->cur_frame) == MPP_OK);
    Slot *out = slot_at(ctx->slots, 24);
    assert(!out->has_frame);
    memset(out, 0, sizeof(*out)); out->has_frame = 1;
    out->frame.buffer = &out->buffer;
    s->cur_frame.slot_index = 24;
    s->cur_frame.ref = calloc(1, sizeof(Av1RefInfo)); assert(s->cur_frame.ref);
    s->cur_frame.ref->ref_count = 1;
    mpp_buf_slot_set_flag(ctx->slots, 24, SLOT_CODEC_USE);
    mpp_buf_slot_set_flag(ctx->slots, 24, SLOT_HAL_OUTPUT);
    ctx->slots->allocations++;
    return MPP_OK;
}

/* INSERT REAL MPP FUNCTIONS */

static Av1Codec codec;
static Slots slots;
static Packet packet;
static Av1DecCtx ctx;
static Av1ObuUnit unit;
static HalDecTask task;
static MppFrameImpl frames[9];
static AV1SeqHeader seq;
static void init(void) {
    memset(&codec, 0, sizeof(codec)); memset(&slots, 0, sizeof(slots));
    memset(&task, 0, sizeof(task)); memset(&unit, 0, sizeof(unit));
    memset(frames, 0, sizeof(frames)); memset(&seq, 0, sizeof(seq));
    memset(&ctx, 0, sizeof(ctx));
    ctx.priv_data = &codec; ctx.slots = &slots; ctx.pkt = &packet;
    for (int i = 0; i < 8; i++) { codec.ref[i].f = &frames[i]; codec.ref[i].slot_index = 0xff; }
    codec.cur_frame.f = &frames[8]; codec.cur_frame.slot_index = 0xff;
    codec.seq_header = codec.seq_ref = &seq; codec.tile_num = 1;
    codec.cdfs = &codec.default_cdfs; codec.cdfs_ndvc = &codec.default_cdfs_ndvc;
    frees = 0; inject_bad_current = 0;
}
static void own(AV1FrameIInfo *f, int idx) {
    Slot *p = slot_at(&slots, idx); assert(!p->has_frame);
    p->has_frame = p->codec = 1; p->frame.buffer = &p->buffer;
    f->slot_index = idx; f->ref = calloc(1, sizeof(*f->ref)); assert(f->ref);
    f->ref->ref_count = 1;
}
static void shared(void) {
    own(&codec.cur_frame, 3);
    for (int i = 0; i < 8; i++) {
        assert(av1d_frame_ref(&ctx, &codec.ref[i], &codec.cur_frame) == MPP_OK);
        codec.ref_s[i].valid = 1;
    }
    assert(codec.cur_frame.ref->ref_count == 9);
}
static void feed(int type, int frame_type, int refresh) {
    memset(&unit, 0, sizeof(unit)); memset(&task, 0, sizeof(task));
    unit.type = type; unit.data = packet.data; unit.data_size = 1;
    AV1FrameHeader *h = type == AV1_OBU_FRAME ? &unit.obu.payload.frame.header : &unit.obu.payload.frame_header;
    h->frame_type = frame_type; h->refresh_frame_flags = refresh;
    for (int i = 0; i < 7; i++) h->ref_frame_idx[i] = i;
    unit.obu.payload.frame.tile_group.tg_end = 0;
    codec.current_obu.units = &unit; codec.current_obu.nb_units = 1;
    codec.tile_num = 1;
}
static void complete(void) {
    for (int i = 0; i < 7; i++)
        if (task.refer[i] >= 0) mpp_buf_slot_clr_flag(&slots, task.refer[i], SLOT_HAL_INPUT);
    if (slots.slot[24].hal_output) mpp_buf_slot_clr_flag(&slots, 24, SLOT_HAL_OUTPUT);
    memset(&task, 0, sizeof(task));
    for (int i = 0; i < 7; i++) task.refer[i] = -1;
}
static void cleanup(void) {
    assert(av1d_paser_reset(&ctx) == MPP_OK);
    for (int i = 0; i < 25; i++) {
        while (slots.slot[i].queue) mpp_buf_slot_clr_flag(&slots, i, SLOT_QUEUE_USE);
        assert(!slots.slot[i].codec && !slots.slot[i].hal_input && !slots.slot[i].hal_output);
        assert(!slots.slot[i].has_frame);
    }
    for (int i = 0; i < 8; i++) assert(codec.ref[i].f == &frames[i]);
    assert(codec.cur_frame.f == &frames[8] && codec.seq_header == &seq);
}
static void nonlast(void) {
    shared(); Av1RefInfo *r = codec.cur_frame.ref;
    assert(av1d_frame_unref(&ctx, &codec.ref[0]) == MPP_OK);
    assert(codec.ref[0].slot_index == 0xff && !codec.ref[0].ref);
    assert(r->ref_count == 8 && codec.ref[1].slot_index == 3);
    assert(slots.slot[3].codec && slots.slot[3].has_frame);
    assert(!frees && !slots.slot[3].codec_clears && !slots.slot[3].buffer.puts);
    cleanup(); assert(frees == 1 && slots.slot[3].codec_clears == 1 && slots.slot[3].buffer.puts == 1);
}
static void reset_indices(void) {
    shared(); assert(av1d_paser_reset(&ctx) == MPP_OK);
    for (int i = 0; i < 8; i++) assert(!codec.ref[i].ref && codec.ref[i].slot_index == 0xff);
    assert(codec.cur_frame.slot_index == 0xff && !codec.cur_frame.ref);
    assert(frees == 1 && slots.slot[3].codec_clears == 1 && !slots.slot[3].has_frame);
    cleanup(); assert(frees == 1);
}
static void repeat_reset(void) {
    codec.ref[2].slot_index = 4; /* already-unowned record from a previous reset */
    for (int n = 0; n < 3; n++) {
        assert(av1d_paser_reset(&ctx) == MPP_OK);
        assert(codec.ref[2].slot_index == 0xff && !codec.ref[2].ref && !frees);
    }
    cleanup();
}
static void partial_reset(void) {
    shared(); feed(AV1_OBU_FRAME_HEADER, AV1_FRAME_INTER, 0);
    codec.frame_header = &unit.obu.payload.frame_header;
    codec.ref_s[0].frame_id = 42; codec.seen_frame_header = 1;
    codec.frame_header_data = malloc(32); assert(codec.frame_header_data); codec.frame_header_size = 32;
    codec.cdfs = codec.cdfs_ndvc = NULL; codec.refresh_frame_flags = 255;
    codec.tile_num = 9; codec.tile_offset = 99; codec.eos = 1;
    ctx.frame_header_cnt = ctx.is_new_frame = ctx.stream_offset = ctx.eos = 1;
    assert(av1d_paser_reset(&ctx) == MPP_OK);
    assert(!codec.frame_header && !codec.seen_frame_header && !codec.frame_header_data && !codec.frame_header_size);
    assert(!codec.current_obu.nb_units && !codec.tile_num && !codec.tile_offset && !codec.refresh_frame_flags && !codec.eos);
    assert(!ctx.frame_header_cnt && !ctx.is_new_frame && !ctx.stream_offset && !ctx.eos);
    assert(codec.cdfs == &codec.default_cdfs && codec.cdfs_ndvc == &codec.default_cdfs_ndvc);
    for (int i = 0; i < 8; i++) assert(!codec.ref_s[i].valid);
    assert(!codec.ref_s[0].frame_id); cleanup();
}
static void missing_show(void) {
    own(&codec.cur_frame, 2); Av1RefInfo *previous = codec.cur_frame.ref;
    codec.ref[0].slot_index = 3; codec.ref_s[0].valid = 1;
    feed(AV1_OBU_FRAME_HEADER, AV1_FRAME_INTER, 0);
    unit.obu.payload.frame_header.show_existing_frame = 1;
    assert(av1d_parser_frame(&ctx, &task) < 0);
    assert(!task.valid && !slots.input_sets && !slots.allocations);
    assert(codec.cur_frame.ref == previous && previous->ref_count == 1);
    cleanup();
}
static void good_show(void) {
    own(&codec.ref[0], 2); codec.ref_s[0].valid = 1;
    feed(AV1_OBU_FRAME_HEADER, AV1_FRAME_KEY, 255);
    unit.obu.payload.frame_header.show_existing_frame = 1;
    assert(av1d_parser_frame(&ctx, &task) == MPP_OK);
    assert(!task.valid && !slots.input_sets && !slots.allocations && slots.displays == 1);
    assert(codec.cur_frame.ref->ref_count == 9 && codec.cur_frame.ref->is_output);
    cleanup(); assert(frees == 1 && slots.slot[2].codec_clears == 1 && !slots.slot[2].buffer.puts);
}
static void missing_inter(int kind) {
    shared(); feed(AV1_OBU_FRAME, AV1_FRAME_INTER, 0);
    if (kind == 0) {
        assert(av1d_frame_unref(&ctx, &codec.ref[6]) == MPP_OK);
        codec.ref[6].slot_index = 0xff;
    } else if (kind == 1) codec.ref_s[6].valid = 0;
    else unit.obu.payload.frame.header.ref_frame_idx[6] = 255;
    assert(av1d_parser_frame(&ctx, &task) < 0);
    assert(!task.valid && !slots.input_sets && !slots.allocations);
    for (int i = 0; i < 7; i++) assert(task.refer[i] == -1);
    cleanup();
}
static void intra(int type) {
    codec.ref[0].slot_index = 3; /* has_frame has been cleared after reset */
    codec.ref[0].order_hint = 99;
    feed(AV1_OBU_FRAME, type, type == AV1_FRAME_KEY ? 255 : 2);
    assert(av1d_parser_frame(&ctx, &task) == MPP_OK);
    assert(task.valid && !slots.input_sets && !slots.slot[3].queries);
    for (int i = 0; i < 7; i++) assert(task.refer[i] == -1);
    assert(codec.cur_frame.ref->lst_frame_offset == 0);
    assert(codec.cur_frame.ref->ref_count == (type == AV1_FRAME_KEY ? 9 : 2));
    complete(); cleanup(); assert(frees == 1 && slots.slot[24].codec_clears == 1);
}
static void good_inter(void) {
    shared(); slots.slot[3].frame.errinfo = 4;
    feed(AV1_OBU_FRAME, AV1_FRAME_INTER, 1);
    assert(av1d_parser_frame(&ctx, &task) == MPP_OK);
    assert(task.valid && slots.input_sets == 7 && task.flags.ref_err == 4);
    assert(slots.slot[3].hal_input == 7 && slots.slot[3].codec);
    for (int i = 0; i < 7; i++) assert(task.refer[i] == 3);
    complete(); cleanup(); assert(frees == 2);
}
static void missing_ref(int kind) {
    AV1FrameIInfo src = {0}, before = codec.cur_frame;
    Av1RefInfo empty = {0};
    src.slot_index = kind == 2 ? -1 : 3;
    if (kind) src.ref = &empty;
    if (kind == 2) empty.ref_count = 1;
    assert(av1d_frame_ref(&ctx, &codec.cur_frame, &src) < 0);
    assert(!memcmp(&before, &codec.cur_frame, sizeof(before)) && !slots.input_sets);
    cleanup();
}
static void pin_error_cleanup(void) {
    shared(); feed(AV1_OBU_FRAME, AV1_FRAME_INTER, 1); inject_bad_current = 1;
    assert(av1d_parser_frame(&ctx, &task) < 0);
    assert(!task.valid && slots.input_sets == 7 && !slots.slot[3].hal_input);
    for (int i = 0; i < 7; i++) assert(task.refer[i] == -1);
    codec.cur_frame.ref->ref_count = 1; inject_bad_current = 0;
    complete(); cleanup();
}
static void cycles(void) {
    for (int n = 0; n < 200; n++) {
        feed(AV1_OBU_FRAME, AV1_FRAME_KEY, 255);
        assert(av1d_parser_frame(&ctx, &task) == MPP_OK && task.valid);
        complete(); assert(av1d_paser_reset(&ctx) == MPP_OK);
        for (int i = 0; i < 8; i++) assert(!codec.ref[i].ref && codec.ref[i].slot_index == 0xff);
        assert(!slots.slot[24].has_frame);
        assert(av1d_paser_reset(&ctx) == MPP_OK);
    }
    assert(frees == 200 && slots.allocations == 200); cleanup();
}
int main(int argc, char **argv) {
    assert(argc == 2); init();
    fprintf(stderr, "CASE:%s\n", argv[1]); fflush(stderr);
    if (!strcmp(argv[1], "nonlast")) nonlast();
    else if (!strcmp(argv[1], "reset_indices")) reset_indices();
    else if (!strcmp(argv[1], "repeat_reset")) repeat_reset();
    else if (!strcmp(argv[1], "partial_reset")) partial_reset();
    else if (!strcmp(argv[1], "missing_show")) missing_show();
    else if (!strcmp(argv[1], "good_show")) good_show();
    else if (!strcmp(argv[1], "missing_inter")) missing_inter(0);
    else if (!strcmp(argv[1], "invalid_state")) missing_inter(1);
    else if (!strcmp(argv[1], "invalid_index")) missing_inter(2);
    else if (!strcmp(argv[1], "key_stale")) intra(AV1_FRAME_KEY);
    else if (!strcmp(argv[1], "intra_stale")) intra(AV1_FRAME_INTRA_ONLY);
    else if (!strcmp(argv[1], "good_inter")) good_inter();
    else if (!strcmp(argv[1], "missing_ref")) missing_ref(0);
    else if (!strcmp(argv[1], "zero_ref")) missing_ref(1);
    else if (!strcmp(argv[1], "negative_slot")) missing_ref(2);
    else if (!strcmp(argv[1], "pin_error_cleanup")) pin_error_cleanup();
    else if (!strcmp(argv[1], "cycles")) cycles();
    else assert(!"unknown case");
    printf("PASS:%s\n", argv[1]);
    return 0;
}
