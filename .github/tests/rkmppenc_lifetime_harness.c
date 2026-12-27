/*
 * Real allocations mock MPP 9b56348cc61393c84662e6d6dd78feae67773a36:
 * mpp/mpp.c async put trylock and finite get timeout; osal/mpp_list.c timeout;
 * mpp/base/mpp_meta.c KEY_INPUT_FRAME consumption and MPP teardown ownership.
 * BEGIN/END PINNED WRAPPERS below contain complete unmodified encode.c functions
 * from FFmpeg 3214b34b1ab3deebe0ffe071b8441943c2474798 (LGPL 2.1 or later).
 * Python verifies them against the fixed source when available, and extracts
 * patched RKMPP functions. Unrelated wrapper dependencies are stubbed, not the
 * legacy input-unref/draining_done or public send/receive control flow.
 * No real hardware, worker concurrency or wall-clock timeout is simulated.
 */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define AVERROR(x) (-(x))
#define attribute_align_arg
#define av_unused
#define av_assert0 assert
#define ff_assert1_fpu() ((void)0)
#define CONFIG_FRAME_THREAD_ENCODER 0
#define AV_NOPTS_VALUE INT64_MIN
#define AVMEDIA_TYPE_VIDEO 0
#define AVMEDIA_TYPE_AUDIO 1
#define AV_CODEC_CAP_DELAY 1
#define AV_CODEC_CAP_VARIABLE_FRAME_SIZE 2
#define AV_CODEC_CAP_SMALL_LAST_FRAME 4
#define AV_CODEC_FLAG_COPY_OPAQUE 2
#define AV_CODEC_FLAG_PASS1 4
#define AV_CODEC_FLAG_FRAME_DURATION 8
#define AV_CODEC_PROP_REORDER 1
#define FF_CODEC_CAP_EOF_FLUSH 1
#define FF_CODEC_CB_TYPE_ENCODE 0
#define FF_CODEC_CB_TYPE_RECEIVE_PACKET 1
#define AV_FRAME_DATA_AUDIO_SERVICE_TYPE 1
#define AVERROR_EXTERNAL (-10001)
#define AVERROR_EOF (-10002)
#define AV_LOG_ERROR 0
#define AV_LOG_DEBUG 1
#define av_log(...) ((void)0)
#define av_cold
#define MPP_OK 0
#define MPP_NOK (-1)
#define MPP_ERR_TIMEOUT (-8)
#define MPP_TIMEOUT_NON_BLOCK 0
#define MPP_TIMEOUT_BLOCK (-1)
#define MPP_ENC_SET_IDR_FRAME 1
#define MPP_SET_OUTPUT_TIMEOUT 2
#define MPP_BUFFER_TYPE_DRM 1
#define MPP_FRAME_FBC_AFBC_V2 256
#define AV_PIX_FMT_FLAG_PLANAR 1
#define AV_PIX_FMT_FLAG_RGB 2
#define AV_PIX_FMT_DRM_PRIME 100
#define AV_PIX_FMT_YUV420P 1
#define AV_PIX_FMT_YUVJ420P 2
#define AV_PIX_FMT_YUV422P 3
#define AV_PIX_FMT_YUVJ422P 4
#define AV_PIX_FMT_YUVJ444P 5
#define AV_PIX_FMT_NV24 6
#define AV_CODEC_ID_H264 1
#define AV_CODEC_ID_HEVC 2
#define AV_CODEC_ID_MJPEG 3
#define AV_CODEC_FLAG_LOW_DELAY 1
#define AV_PICTURE_TYPE_I 1
#define AV_PICTURE_TYPE_P 2
#define AV_PKT_FLAG_KEY 1
#define AVCOL_RANGE_JPEG 1
#define FF_QP2LAMBDA 118
#define DRM_FORMAT_MOD_LINEAR 0
#define FFALIGN(x,a) (((x)+(a)-1)&~((a)-1))
#define PTS_TO_MPP_PTS(x,tb) (x)
#define MPP_PTS_TO_PTS(x,tb) (x)
#define KEY_INPUT_FRAME 1
#define KEY_OUTPUT_INTRA 2
#define KEY_ENC_AVERAGE_QP 3

typedef struct { int pitch; } AVDRMPlaneDescriptor;
typedef struct { int format; AVDRMPlaneDescriptor planes[1]; } AVDRMLayerDescriptor;
typedef struct { int fd; size_t size; uint64_t format_modifier; } Object;
typedef struct { Object objects[1]; AVDRMLayerDescriptor layers[1]; } AVDRMFrameDescriptor;
typedef struct Resource { int refs; AVDRMFrameDescriptor drm; } Resource;
typedef struct { int dummy; } AVBufferRef;
typedef struct AVFrame {
    uint8_t *data[1];
    int width, height, pict_type, crop_top;
    int64_t pts, duration;
    int nb_samples;
    AVBufferRef *hw_frames_ctx, *buf[1], *opaque_ref;
    void *opaque;
    Resource *resource;
} AVFrame;
typedef struct { int num, den; } AVRational;
typedef struct AVPacket {
    uint8_t *data; int size, flags; int64_t pts, dts, duration; AVRational time_base;
    void *side_data, *opaque; AVBufferRef *buf, *opaque_ref;
} AVPacket;
typedef struct AVCodec { int type, capabilities; } AVCodec;
typedef struct AVCodecInternal {
    int draining, draining_done, frame_thread_encoder, pad_samples;
    AVFrame *buffer_frame, *in_frame;
    AVPacket *buffer_pkt;
} AVCodecInternal;
typedef struct EncodeContext {
    AVCodecInternal avci;
    int intra_only_flag, last_audio_frame;
} EncodeContext;
typedef struct AVCodecContext { void *priv_data; int pix_fmt, codec_id, flags, width;
    int colorspace, color_primaries, color_trc, color_range; AVRational time_base;
    AVCodecInternal *internal; const AVCodec *codec;
    struct { int props; } *codec_descriptor;
    char *stats_out; int frame_num, frame_size, audio_service_type;
} AVCodecContext;
typedef struct FFCodec {
    AVCodec p; int caps_internal, cb_type;
    struct {
        int (*encode)(AVCodecContext *, AVPacket *, const AVFrame *, int *);
        int (*receive_packet)(AVCodecContext *, AVPacket *);
    } cb;
} FFCodec;
typedef struct { size_t size; uint8_t *data; } AVFrameSideData;
enum AVAudioServiceType { MOCK_AUDIO_SERVICE };
#define ffcodec(codec) ((const FFCodec *)(codec))
typedef int MppFrameFormat;
enum AVPixelFormat { MOCK_NV12 = 7 };
typedef int AVClass;
typedef int *MppEncCfg;
typedef void *MppParam;
typedef struct { void *datas; int count; } MppEncUserDataSet;
typedef struct Buffer { int refs; } *MppBuffer;
typedef struct Frame { MppBuffer buffer; int eos; int64_t pts; uint8_t *sei; } *MppFrame;
typedef struct Meta { MppFrame frame; } *MppMeta;
typedef struct Packet { struct Meta meta; int eos, has_meta; int64_t pts; uint8_t data[8]; } *MppPacket;
typedef struct { int type, fd, index; size_t size; } MppBufferInfo;
typedef struct { int flags, nb_components; } AVPixFmtDescriptor;
typedef struct MockCtx {
    MppFrame input[512]; int ninput;
    MppPacket output[512]; int noutput;
    int capacity, hold_outputs, reject_put, reject_first, get_error, null_packet, control_error, reset_error;
    int tries, gets, accepted, eos_count, reset_count, timeout, sleeps, elapsed_us;
    int timed_gets, empty_blocks, blocks, packet_overwrites;
    int events[2048], nevents; /* input: positive pts+1, output: negative pts-1 */
    int64_t order[512];
} *MppCtx;
typedef struct MppApi {
    int (*control)(MppCtx, int, MppParam);
    int (*encode_put_frame)(MppCtx, MppFrame);
    int (*encode_get_packet)(MppCtx, MppPacket *);
    int (*reset)(MppCtx);
} MppApi;

/* Actual structures and functions are inserted here by the Python test. */
#define INSERT_STRUCTURES

enum Failure { NONE, SLOT_ALLOC, FRAME_INIT, FRAME_ALLOC, CLONE, HW_BUFFER,
    TRANSFER, PROPS, STRIDE, IMPORT, SEI, PACKET_ALLOC, PREP, IDR };
static enum Failure fail;
static int av_live, resource_live, frame_live, buffer_live, packet_live;
static int alloc_calls;
static int failing(enum Failure f) { if (fail == f) { fail = NONE; return 1; } return 0; }
static void *av_mallocz(size_t size) {
    alloc_calls++;
    return failing(SLOT_ALLOC) ? NULL : calloc(1, size);
}
static void av_freep(void *ptr) { void **p = ptr; free(*p); *p = NULL; }
static AVFrame *av_frame_alloc(void) {
    if (failing(FRAME_ALLOC)) return NULL;
    AVFrame *f = calloc(1, sizeof(*f)); assert(f); av_live++; return f;
}
static void set_resource(AVFrame *f) {
    f->resource = calloc(1, sizeof(*f->resource)); assert(f->resource);
    resource_live++; f->resource->refs = 1;
    f->resource->drm.objects[0] = (Object){ .fd = 10, .size = 8192 };
    f->resource->drm.layers[0].planes[0].pitch = 64;
    f->data[0] = (uint8_t *)&f->resource->drm;
    f->buf[0] = (AVBufferRef *)f->resource;
}
static AVFrame *av_frame_clone(AVFrame *src) {
    if (failing(CLONE)) return NULL;
    AVFrame *f = av_frame_alloc(); assert(f); *f = *src;
    if (f->resource) f->resource->refs++;
    return f;
}
static void av_frame_unref(AVFrame *f) {
    if (f->resource && --f->resource->refs == 0) { resource_live--; free(f->resource); }
    memset(f, 0, sizeof(*f)); f->pts = AV_NOPTS_VALUE;
}
static void av_frame_free(AVFrame **p) {
    if (!*p) return;
    av_frame_unref(*p); av_live--; free(*p); *p = NULL;
}
static int av_frame_ref(AVFrame *dst, const AVFrame *src) {
    assert(!dst->resource); *dst = *src;
    if (dst->resource) dst->resource->refs++;
    return 0;
}
static void av_frame_move_ref(AVFrame *dst, AVFrame *src) {
    assert(!dst->resource); *dst = *src;
    memset(src, 0, sizeof(*src)); src->pts = AV_NOPTS_VALUE;
}
static void av_packet_unref(AVPacket *p) {
    free(p->data); memset(p, 0, sizeof(*p)); p->pts = p->dts = AV_NOPTS_VALUE;
}
static void av_packet_move_ref(AVPacket *dst, AVPacket *src) {
    assert(!dst->data); *dst = *src; memset(src, 0, sizeof(*src));
}
static int avcodec_is_open(AVCodecContext *c) { return c->internal != NULL; }
static int av_codec_is_encoder(const AVCodec *c) { return c != NULL; }
static int ff_samples_to_time_base(AVCodecContext *c, int n) { (void)c; return n; }
static int ff_encode_reordered_opaque(AVCodecContext *c, AVPacket *p, const AVFrame *f) {
    (void)c; (void)p; (void)f; return 0;
}
static AVFrameSideData *av_frame_get_side_data(const AVFrame *f, int t) {
    (void)f; (void)t; return NULL;
}
static int pad_last_frame(AVCodecContext *c, AVFrame *d, const AVFrame *s, int n) {
    (void)c; (void)d; (void)s; (void)n; assert(0); return -EINVAL;
}
static int encode_generate_icc_profile(AVCodecContext *c, AVFrame *f) {
    (void)c; (void)f; return 0;
}
static MppCtx sleep_ctx;
static int av_usleep(unsigned us) {
    assert(sleep_ctx && us == 1000);
    sleep_ctx->sleeps++; sleep_ctx->elapsed_us += us; return 0;
}
static int av_hwframe_get_buffer(AVBufferRef *ctx, AVFrame *f, int flags) {
    (void)ctx; (void)flags;
    if (failing(HW_BUFFER)) return -ENOMEM;
    set_resource(f); return 0;
}
static int av_hwframe_transfer_data(AVFrame *dst, AVFrame *src, int flags) {
    (void)flags;
    if (failing(TRANSFER)) return -EIO;
    assert(!src->hw_frames_ctx); dst->width = src->width; dst->height = src->height;
    return 0;
}
static int av_frame_copy_props(AVFrame *dst, AVFrame *src) {
    if (failing(PROPS)) return -ENOMEM;
    dst->pts = src->pts; return 0;
}
static const AVPixFmtDescriptor *av_pix_fmt_desc_get(int fmt) {
    static AVPixFmtDescriptor desc = {0, 3}; (void)fmt; return &desc;
}
static const char *av_get_pix_fmt_name(int fmt) { (void)fmt; return "mock"; }
static const char *avcodec_get_name(int codec) { (void)codec; return "mock"; }
#define drm_is_afbc(mod) ((mod) == 1)
static uint32_t rkmpp_get_drm_afbc_format(int fmt) { (void)fmt; return 0; }
static int get_afbc_byte_stride(const AVPixFmtDescriptor *d, int *stride, int reverse) {
    (void)d; (void)stride; (void)reverse; return 0;
}
static int get_byte_stride(const Object *obj, const AVDRMLayerDescriptor *layer,
                           int rgb, int planar, int *hor, int *ver) {
    (void)obj; (void)layer; (void)rgb; (void)planar;
    if (failing(STRIDE)) return -EINVAL;
    *hor = *ver = 64; return 0;
}
static int mpp_frame_init(MppFrame *p) {
    if (failing(FRAME_INIT)) return MPP_NOK;
    *p = calloc(1, sizeof(**p)); assert(*p); frame_live++; return MPP_OK;
}
static int mpp_buffer_import(MppBuffer *p, MppBufferInfo *info) {
    (void)info;
    if (failing(IMPORT)) return MPP_NOK;
    *p = calloc(1, sizeof(**p)); assert(*p); (*p)->refs = 1; buffer_live++; return MPP_OK;
}
static void mpp_buffer_put(MppBuffer b) {
    assert(b && b->refs > 0);
    if (--b->refs == 0) { buffer_live--; free(b); }
}
static void mpp_frame_set_buffer(MppFrame f, MppBuffer b) {
    assert(!f->buffer); b->refs++; f->buffer = b;
}
static void mpp_frame_deinit(MppFrame *p) {
    assert(p && *p); MppFrame f = *p;
    if (f->sei) assert(f->sei[0] == 0xa5); /* SEI stays live until ownership return */
    if (f->buffer) mpp_buffer_put(f->buffer);
    frame_live--; free(f); *p = NULL;
}
static void mpp_frame_set_pts(MppFrame f, int64_t pts) { f->pts = pts; }
static void mpp_frame_set_eos(MppFrame f, int eos) { f->eos = eos; }
#define setter(name) static void name(MppFrame f, int v) { assert(f); (void)v; }
setter(mpp_frame_set_width)
setter(mpp_frame_set_height)
setter(mpp_frame_set_colorspace)
setter(mpp_frame_set_color_primaries)
setter(mpp_frame_set_color_trc)
setter(mpp_frame_set_color_range)
setter(mpp_frame_set_offset_y)
setter(mpp_frame_set_fmt)
setter(mpp_frame_set_fbc_hdr_stride)
setter(mpp_frame_set_hor_stride)
setter(mpp_frame_set_ver_stride)
setter(mpp_frame_set_buf_size)
static int rkmpp_prepare_udu_sei_data(AVCodecContext *avctx, MPPEncFrame *slot) {
    (void)avctx; slot->mpp_sei_set.datas = malloc(32); slot->mpp_sei_set.count = 1;
    memset(slot->mpp_sei_set.datas, 0xa5, 32);
    slot->mpp_frame->sei = slot->mpp_sei_set.datas;
    return failing(SEI) ? -ENOMEM : 0;
}
static int rkmpp_set_enc_cfg_prep(AVCodecContext *avctx, AVFrame *f) {
    (void)avctx; assert(f); return failing(PREP) ? AVERROR_EXTERNAL : 0;
}
static int mpp_packet_has_meta(MppPacket p) { return p->has_meta; }
static MppMeta mpp_packet_get_meta(MppPacket p) { return &p->meta; }
static int mpp_meta_get_frame(MppMeta m, int key, MppFrame *p) {
    assert(key == KEY_INPUT_FRAME);
    if (!m->frame) return MPP_NOK;
    *p = m->frame; m->frame = NULL; return MPP_OK;
}
static int mpp_meta_get_s32(MppMeta m, int key, int *p) {
    (void)m; *p = key == KEY_OUTPUT_INTRA ? 1 : 20; return MPP_OK;
}
static int mpp_packet_get_eos(MppPacket p) { return p->eos; }
static size_t mpp_packet_get_length(MppPacket p) { return p->eos ? 0 : sizeof(p->data); }
static uint8_t *mpp_packet_get_pos(MppPacket p) { return p->data; }
static int64_t mpp_packet_get_pts(MppPacket p) { return p->pts; }
static void mpp_packet_deinit(MppPacket *p) {
    assert(*p); /* no recursive KEY_INPUT_FRAME release in pinned MPP */
    packet_live--; free(*p); *p = NULL;
}
static int ff_get_encode_buffer(AVCodecContext *ctx, AVPacket *p, size_t len, int flags) {
    (void)ctx; (void)flags;
    if (failing(PACKET_ALLOC)) return -ENOMEM;
    if (p->data) { sleep_ctx->packet_overwrites++; assert(!p->data); }
    p->data = malloc(len ? len : 1); assert(p->data);
    p->buf = (AVBufferRef *)p->data; p->size = len; return 0;
}
#define ff_encode_add_stats_side_data(...) ((void)0)
static void av_buffer_unref(AVBufferRef **p) { free(*p); *p = NULL; }
static void mpp_enc_cfg_deinit(MppEncCfg cfg) { free(cfg); }
static MppPacket make_packet(MppFrame f) {
    MppPacket p = calloc(1, sizeof(*p)); assert(p); packet_live++;
    p->has_meta = 1; p->meta.frame = f; p->eos = f->eos; p->pts = f->pts;
    memset(p->data, 0x5a, sizeof(p->data)); return p;
}
static void process_one(MppCtx c) {
    assert(c->ninput && c->noutput < 512);
    MppFrame f = c->input[0];
    memmove(c->input, c->input + 1, sizeof(f) * --c->ninput);
    c->output[c->noutput++] = make_packet(f);
}
static int mock_control(MppCtx c, int command, MppParam param) {
    if (c->control_error) { c->control_error = 0; return MPP_NOK; }
    if (command == MPP_SET_OUTPUT_TIMEOUT) c->timeout = *(int *)param;
    if (command == MPP_ENC_SET_IDR_FRAME && failing(IDR)) return MPP_NOK;
    return MPP_OK;
}
static int mock_put(MppCtx c, MppFrame f) {
    assert(++c->tries < 2000); assert(f);
    if (c->reject_put || c->tries <= c->reject_first ||
        c->ninput + c->noutput >= c->capacity) return MPP_NOK;
    assert(c->accepted < 512 && c->ninput < 512);
    c->events[c->nevents++] = f->eos ? 10000 : f->pts + 1;
    c->order[c->accepted++] = f->eos ? -1 : f->pts;
    c->eos_count += f->eos; c->input[c->ninput++] = f; return MPP_OK;
}
static int mock_get(MppCtx c, MppPacket *p) {
    c->gets++; *p = NULL;
    if (c->timeout < 0) {
        c->blocks++;
        if (!c->ninput && !c->noutput) {
            c->empty_blocks++;
            fputs("empty input BLOCK would hang\n", stderr); abort();
        }
        fputs("unbounded BLOCK wait\n", stderr); abort();
    }
    if (c->timeout > 0) {
        assert(c->timeout <= 1000 && c->ninput + c->noutput > 0);
        c->timed_gets++;
    }
    if (c->hold_outputs > 0) {
        c->hold_outputs--;
        if (c->timeout > 0) {
            c->elapsed_us += c->timeout * 1000;
            return MPP_ERR_TIMEOUT;
        }
        return MPP_NOK;
    }
    if (c->null_packet) { c->null_packet = 0; return MPP_OK; }
    if (!c->noutput && c->ninput) process_one(c);
    if (!c->noutput) return MPP_NOK;
    *p = c->output[0]; memmove(c->output, c->output + 1, sizeof(*p) * --c->noutput);
    c->events[c->nevents++] = (*p)->eos ? -10000 : -(*p)->pts - 1;
    if (c->get_error) { c->get_error = 0; return -2; }
    return MPP_OK;
}
static int mock_reset(MppCtx c) {
    c->reset_count++;
    if (c->reset_error) return MPP_NOK;
    while (c->ninput) process_one(c); /* skip/terminate returns raw frames */
    return MPP_OK;
}
static void mpp_destroy(MppCtx c) {
    /* MPP list destructors own all residual input frames, including packet metadata. */
    while (c->noutput) {
        MppPacket p = c->output[--c->noutput]; MppFrame f = NULL;
        if (mpp_meta_get_frame(&p->meta, KEY_INPUT_FRAME, &f) == MPP_OK) {
            if (f->buffer) assert(f->buffer->refs == 2);
            mpp_frame_deinit(&f);
        }
        mpp_packet_deinit(&p);
    }
    while (c->ninput) {
        MppFrame f = c->input[--c->ninput];
        if (f->buffer) assert(f->buffer->refs == 2);
        mpp_frame_deinit(&f);
    }
    free(c);
}
static MppApi api = { mock_control, mock_put, mock_get, mock_reset };

#define INSERT_FUNCTIONS

/* BEGIN PINNED WRAPPERS */
static EncodeContext *encode_ctx(AVCodecInternal *avci)
{
    return (EncodeContext*)avci;
}

static int encode_make_refcounted(AVCodecContext *avctx, AVPacket *avpkt)
{
    uint8_t *data = avpkt->data;
    int ret;

    if (avpkt->buf)
        return 0;

    avpkt->data = NULL;
    ret = ff_get_encode_buffer(avctx, avpkt, avpkt->size, 0);
    if (ret < 0)
        return ret;
    memcpy(avpkt->data, data, avpkt->size);

    return 0;
}

int ff_encode_get_frame(AVCodecContext *avctx, AVFrame *frame)
{
    AVCodecInternal *avci = avctx->internal;

    if (avci->draining)
        return AVERROR_EOF;

    if (!avci->buffer_frame->buf[0])
        return AVERROR(EAGAIN);

    av_frame_move_ref(frame, avci->buffer_frame);

    return 0;
}

int ff_encode_encode_cb(AVCodecContext *avctx, AVPacket *avpkt,
                        AVFrame *frame, int *got_packet)
{
    const FFCodec *const codec = ffcodec(avctx->codec);
    int ret;

    ret = codec->cb.encode(avctx, avpkt, frame, got_packet);
    ff_assert1_fpu();
    av_assert0(ret <= 0);

    if (!ret && *got_packet) {
        if (avpkt->data) {
            ret = encode_make_refcounted(avctx, avpkt);
            if (ret < 0)
                goto unref;
            // Date returned by encoders must always be ref-counted
            av_assert0(avpkt->buf);
        }

        // set the timestamps for the simple no-delay case
        // encoders with delay have to set the timestamps themselves
        if (!(avctx->codec->capabilities & AV_CODEC_CAP_DELAY) ||
            (frame && (codec->caps_internal & FF_CODEC_CAP_EOF_FLUSH))) {
            if (avpkt->pts == AV_NOPTS_VALUE)
                avpkt->pts = frame->pts;

            if (!avpkt->duration) {
                if (frame->duration)
                    avpkt->duration = frame->duration;
                else if (avctx->codec->type == AVMEDIA_TYPE_AUDIO) {
                    avpkt->duration = ff_samples_to_time_base(avctx,
                                                              frame->nb_samples);
                }
            }

            ret = ff_encode_reordered_opaque(avctx, avpkt, frame);
            if (ret < 0)
                goto unref;
        }

        // dts equals pts unless there is reordering
        // there can be no reordering if there is no encoder delay
        if (!(avctx->codec_descriptor->props & AV_CODEC_PROP_REORDER) ||
            !(avctx->codec->capabilities & AV_CODEC_CAP_DELAY)        ||
            (codec->caps_internal & FF_CODEC_CAP_EOF_FLUSH))
            avpkt->dts = avpkt->pts;
    } else {
unref:
        av_packet_unref(avpkt);
    }

    if (frame)
        av_frame_unref(frame);

    return ret;
}

static int encode_simple_internal(AVCodecContext *avctx, AVPacket *avpkt)
{
    AVCodecInternal   *avci = avctx->internal;
    AVFrame          *frame = avci->in_frame;
    const FFCodec *const codec = ffcodec(avctx->codec);
    int got_packet;
    int ret;

    if (avci->draining_done)
        return AVERROR_EOF;

    if (!frame->buf[0] && !avci->draining) {
        av_frame_unref(frame);
        ret = ff_encode_get_frame(avctx, frame);
        if (ret < 0 && ret != AVERROR_EOF)
            return ret;
    }

    if (!frame->buf[0]) {
        if (!(avctx->codec->capabilities & AV_CODEC_CAP_DELAY ||
              avci->frame_thread_encoder))
            return AVERROR_EOF;

        // Flushing is signaled with a NULL frame
        frame = NULL;
    }

    got_packet = 0;

    av_assert0(codec->cb_type == FF_CODEC_CB_TYPE_ENCODE);

#if CONFIG_FRAME_THREAD_ENCODER
    if (avci->frame_thread_encoder)
        /* This will unref frame. */
        ret = ff_thread_video_encode_frame(avctx, avpkt, frame, &got_packet);
    else
#endif
        ret = ff_encode_encode_cb(avctx, avpkt, frame, &got_packet);

    if (avci->draining && !got_packet)
        avci->draining_done = 1;

    return ret;
}

static int encode_simple_receive_packet(AVCodecContext *avctx, AVPacket *avpkt)
{
    int ret;

    while (!avpkt->data && !avpkt->side_data) {
        ret = encode_simple_internal(avctx, avpkt);
        if (ret < 0)
            return ret;
    }

    return 0;
}

static int encode_receive_packet_internal(AVCodecContext *avctx, AVPacket *avpkt)
{
    AVCodecInternal *avci = avctx->internal;
    int ret;

    if (avci->draining_done)
        return AVERROR_EOF;

    av_assert0(!avpkt->data && !avpkt->side_data);

    if (avctx->codec->type == AVMEDIA_TYPE_VIDEO) {
        if ((avctx->flags & AV_CODEC_FLAG_PASS1) && avctx->stats_out)
            avctx->stats_out[0] = '\0';
    }

    if (ffcodec(avctx->codec)->cb_type == FF_CODEC_CB_TYPE_RECEIVE_PACKET) {
        ret = ffcodec(avctx->codec)->cb.receive_packet(avctx, avpkt);
        if (ret < 0)
            av_packet_unref(avpkt);
        else
            // Encoders must always return ref-counted buffers.
            // Side-data only packets have no data and can be not ref-counted.
            av_assert0(!avpkt->data || avpkt->buf);
    } else
        ret = encode_simple_receive_packet(avctx, avpkt);
    if (ret >= 0)
        avpkt->flags |= encode_ctx(avci)->intra_only_flag;

    if (ret == AVERROR_EOF)
        avci->draining_done = 1;

    return ret;
}

static int encode_send_frame_internal(AVCodecContext *avctx, const AVFrame *src)
{
    AVCodecInternal *avci = avctx->internal;
    EncodeContext     *ec = encode_ctx(avci);
    AVFrame *dst = avci->buffer_frame;
    int ret;

    if (avctx->codec->type == AVMEDIA_TYPE_AUDIO) {
        /* extract audio service type metadata */
        AVFrameSideData *sd = av_frame_get_side_data(src, AV_FRAME_DATA_AUDIO_SERVICE_TYPE);
        if (sd && sd->size >= sizeof(enum AVAudioServiceType))
            avctx->audio_service_type = *(enum AVAudioServiceType*)sd->data;

        /* check for valid frame size */
        if (!(avctx->codec->capabilities & AV_CODEC_CAP_VARIABLE_FRAME_SIZE)) {
            /* if we already got an undersized frame, that must have been the last */
            if (ec->last_audio_frame) {
                av_log(avctx, AV_LOG_ERROR, "frame_size (%d) was not respected for a non-last frame\n", avctx->frame_size);
                return AVERROR(EINVAL);
            }
            if (src->nb_samples > avctx->frame_size) {
                av_log(avctx, AV_LOG_ERROR, "nb_samples (%d) > frame_size (%d)\n", src->nb_samples, avctx->frame_size);
                return AVERROR(EINVAL);
            }
            if (src->nb_samples < avctx->frame_size) {
                ec->last_audio_frame = 1;
                if (!(avctx->codec->capabilities & AV_CODEC_CAP_SMALL_LAST_FRAME)) {
                    int pad_samples = avci->pad_samples ? avci->pad_samples : avctx->frame_size;
                    int out_samples = (src->nb_samples + pad_samples - 1) / pad_samples * pad_samples;

                    if (out_samples != src->nb_samples) {
                        ret = pad_last_frame(avctx, dst, src, out_samples);
                        if (ret < 0)
                            return ret;
                        goto finish;
                    }
                }
            }
        }
    }

    ret = av_frame_ref(dst, src);
    if (ret < 0)
        return ret;

finish:

    if (avctx->codec->type == AVMEDIA_TYPE_VIDEO) {
        ret = encode_generate_icc_profile(avctx, dst);
        if (ret < 0)
            return ret;
    }

    // unset frame duration unless AV_CODEC_FLAG_FRAME_DURATION is set,
    // since otherwise we cannot be sure that whatever value it has is in the
    // right timebase, so we would produce an incorrect value, which is worse
    // than none at all
    if (!(avctx->flags & AV_CODEC_FLAG_FRAME_DURATION))
        dst->duration = 0;

    return 0;
}

int attribute_align_arg avcodec_send_frame(AVCodecContext *avctx, const AVFrame *frame)
{
    AVCodecInternal *avci = avctx->internal;
    int ret;

    if (!avcodec_is_open(avctx) || !av_codec_is_encoder(avctx->codec))
        return AVERROR(EINVAL);

    if (avci->draining)
        return AVERROR_EOF;

    if (avci->buffer_frame->buf[0])
        return AVERROR(EAGAIN);

    if (!frame) {
        avci->draining = 1;
    } else {
        ret = encode_send_frame_internal(avctx, frame);
        if (ret < 0)
            return ret;
    }

    if (!avci->buffer_pkt->data && !avci->buffer_pkt->side_data) {
        ret = encode_receive_packet_internal(avctx, avci->buffer_pkt);
        if (ret < 0 && ret != AVERROR(EAGAIN) && ret != AVERROR_EOF)
            return ret;
    }

    avctx->frame_num++;

    return 0;
}

int attribute_align_arg avcodec_receive_packet(AVCodecContext *avctx, AVPacket *avpkt)
{
    AVCodecInternal *avci = avctx->internal;
    int ret;

    av_packet_unref(avpkt);

    if (!avcodec_is_open(avctx) || !av_codec_is_encoder(avctx->codec))
        return AVERROR(EINVAL);

    if (avci->buffer_pkt->data || avci->buffer_pkt->side_data) {
        av_packet_move_ref(avpkt, avci->buffer_pkt);
    } else {
        ret = encode_receive_packet_internal(avctx, avpkt);
        if (ret < 0)
            return ret;
    }

    return 0;
}
/* END PINNED WRAPPERS */

static void init(AVCodecContext *avctx, RKMPPEncContext *r, int software) {
    memset(r, 0, sizeof(*r)); memset(avctx, 0, sizeof(*avctx));
    r->mctx = calloc(1, sizeof(*r->mctx)); assert(r->mctx);
    r->mctx->capacity = 32; r->mapi = &api; r->async_frames = 4;
    sleep_ctx = r->mctx;
    r->pix_fmt = MOCK_NV12; r->udu_sei = 1;
    avctx->priv_data = r; avctx->codec_id = AV_CODEC_ID_H264;
    avctx->pix_fmt = software ? MOCK_NV12 : AV_PIX_FMT_DRM_PRIME;
    avctx->width = 64; avctx->time_base = (AVRational){1, 30};
}
static void wrapper_init(AVCodecContext *ctx) {
    static FFCodec codec = {
        .p = { .type = AVMEDIA_TYPE_VIDEO, .capabilities = AV_CODEC_CAP_DELAY },
        .cb_type = FF_CODEC_CB_TYPE_ENCODE, .cb.encode = rkmpp_encode_frame,
    };
    static struct { int props; } descriptor;
    ctx->codec = &codec.p; ctx->codec_descriptor = (void *)&descriptor;
    ctx->internal = calloc(1, sizeof(EncodeContext)); assert(ctx->internal);
    ctx->internal->in_frame = av_frame_alloc();
    ctx->internal->buffer_frame = av_frame_alloc();
    ctx->internal->buffer_pkt = calloc(1, sizeof(AVPacket));
    assert(ctx->internal->buffer_pkt);
}
static AVFrame *input(int pts) {
    AVFrame *f = av_frame_alloc(); assert(f); set_resource(f);
    f->width = f->height = 64; f->pts = pts; return f;
}
static unsigned queued(RKMPPEncContext *r) {
    unsigned n = 0; for (MPPEncFrame *s = r->frame_list; s; s = s->next) n += s->queued;
    return n;
}
static void clean(AVCodecContext *ctx) {
    assert(rkmpp_encode_close(ctx) == 0);
    assert(rkmpp_encode_close(ctx) == 0); /* repeated close */
    if (ctx->internal) {
        av_frame_free(&ctx->internal->in_frame);
        av_frame_free(&ctx->internal->buffer_frame);
        av_packet_unref(ctx->internal->buffer_pkt);
        free(ctx->internal->buffer_pkt); free(ctx->internal); ctx->internal = NULL;
    }
    sleep_ctx = NULL;
    assert(!av_live && !resource_live && !frame_live && !buffer_live && !packet_live);
}
static void failure_tests(void) {
    const enum Failure drm[] = { SLOT_ALLOC, FRAME_INIT, CLONE, STRIDE, IMPORT, SEI };
    const enum Failure sw[] = { FRAME_INIT, FRAME_ALLOC, HW_BUFFER, TRANSFER, PROPS, STRIDE, IMPORT, SEI };
    for (int soft = 0; soft < 2; soft++) {
        const enum Failure *cases = soft ? sw : drm; size_t count = soft ? sizeof(sw)/sizeof(*sw) : sizeof(drm)/sizeof(*drm);
        for (size_t i = 0; i < count; i++) {
            AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, soft);
            AVFrame *f = input(42); AVBufferRef hw = {0}; f->hw_frames_ctx = &hw;
            fail = cases[i]; assert(!rkmpp_submit_frame(&ctx, f));
            assert(f->hw_frames_ctx == &hw && f->pts == 42 && f->resource->refs == 1);
            assert(!queued(&r) && !frame_live && !buffer_live && av_live == 1);
            assert(!get_oldest_unsent_frame(r.frame_list));
            assert(rkmpp_submit_frame(&ctx, f)); /* slot reusable after rollback */
            av_frame_free(&f); clean(&ctx);
        }
    }
    for (int which = 0; which < 4; which++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); AVFrame *f = input(3);
        if (which == 0) f->resource->drm.objects[0].fd = -1;
        if (which == 1) f->width = 63;
        if (which == 2) f->resource->drm.objects[0].format_modifier = 2;
        if (which == 3) { f->resource->drm.objects[0].format_modifier = 1; ctx.codec_id = AV_CODEC_ID_MJPEG; }
        assert(!rkmpp_submit_frame(&ctx, f)); assert(!queued(&r));
        assert(f->resource->refs == 1 && !frame_live && !buffer_live);
        av_frame_free(&f); clean(&ctx);
    }
}
static int public_input(AVCodecContext *ctx, int pts) {
    AVFrame *f = input(pts);
    int ret = avcodec_send_frame(ctx, f);
    /* No buffered packet at entry: the actual legacy wrapper consumed input,
     * including on fatal error. The caller still owns its original reference. */
    assert(!ctx->internal->in_frame->buf[0] && !ctx->internal->buffer_frame->buf[0]);
    assert(f->pts == pts && f->resource->refs >= 1);
    av_frame_free(&f); return ret;
}
static unsigned slots(RKMPPEncContext *r) {
    unsigned n = 0; for (MPPEncFrame *s = r->frame_list; s; s = s->next) n++;
    return n;
}
static void queue_tests(void) {
    for (int soft = 0; soft < 2; soft++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, soft); wrapper_init(&ctx);
        r.async_frames = r.mctx->capacity = 2; r.mctx->hold_outputs = 2;
        AVPacket p = {0}; int outputs = 0;
        for (int i = 0; i < 12; i++) {
            assert(public_input(&ctx, i) == 0);
            assert(r.mctx->accepted == i + 1 && !get_oldest_unsent_frame(r.frame_list));
            assert(slots(&r) <= 2 && queued(&r) <= 2);
            if (i >= 2) {
                /* cap-full callback must return OLD pts, after committing new pts */
                assert(avcodec_receive_packet(&ctx, &p) == 0 && p.pts == outputs++);
                av_packet_unref(&p);
            }
            assert(avcodec_receive_packet(&ctx, &p) == -EAGAIN);
        }
        assert(r.mctx->events[0] == 1 && r.mctx->events[1] == 2);
        assert(r.mctx->events[2] == -1 && r.mctx->events[3] == 3);
        /* At the cap EOS must also drain BEFORE submission, preserving old packet. */
        assert(avcodec_send_frame(&ctx, NULL) == 0 && r.eos_queued && !r.eos_received);
        assert(r.mctx->events[22] == -11 && r.mctx->events[23] == 10000);
        int ret;
        while ((ret = avcodec_receive_packet(&ctx, &p)) == 0) {
            assert(p.pts == outputs++); av_packet_unref(&p);
        }
        assert(ret == AVERROR_EOF && outputs == 12 && ctx.internal->draining_done);
        assert(r.eos_received && r.mctx->accepted == 13 && r.mctx->eos_count == 1 && !queued(&r));
        for (int i = 0; i < 12; i++) assert(r.mctx->order[i] == i);
        assert(r.mctx->order[12] == -1 && !r.mctx->packet_overwrites && !r.mctx->blocks);
        for (int i = 0; i < 3; i++) {
            assert(avcodec_receive_packet(&ctx, &p) == AVERROR_EOF);
            assert(avcodec_send_frame(&ctx, NULL) == AVERROR_EOF);
        }
        assert(r.mctx->eos_count == 1); clean(&ctx);
    }
}
static void limit_tests(void) {
    AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); wrapper_init(&ctx);
    r.async_frames = 2; r.mctx->hold_outputs = 1000;
    AVPacket p = {0}; int ret = 0, i;
    for (i = 0; i < 200; i++) {
        ret = public_input(&ctx, i);
        if (ret < 0) break;
        assert(avcodec_receive_packet(&ctx, &p) == -EAGAIN);
    }
    fprintf(stdout, "stalled: callbacks=%d queued=%u slots=%u\n", i, queued(&r), slots(&r));
    fflush(stdout);
    assert(ret == AVERROR_EXTERNAL && i == 2); /* old callback queues all 200 */
    assert(get_sent_frame_count(r.frame_list) == 2 && queued(&r) == 2 && slots(&r) == 2);
    assert(resource_live == 2 && frame_live == 2 && buffer_live == 2 && av_live == 4);
    assert(r.mctx->accepted == 2 && r.mctx->timed_gets == 1 && !r.mctx->blocks);
    assert(r.mctx->elapsed_us == 1000000 && !ctx.internal->draining_done);
    clean(&ctx);
}
static void packet_tests(void) {
    for (int mode = 0; mode < 7; mode++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0);
        AVFrame *f = mode == 1 || mode >= 5 ? NULL : input(7);
        MPPEncFrame *s = rkmpp_submit_frame(&ctx, f); assert(s);
        av_frame_free(&f); assert(rkmpp_send_frame(&ctx, s) == 0 && s->sent);
        assert(rkmpp_send_frame(&ctx, s) == 0 && r.mctx->accepted == 1); /* no resubmit */
        if (mode == 0) fail = PACKET_ALLOC;
        if (mode == 2) r.mctx->get_error = 1;
        if (mode >= 3) {
            process_one(r.mctx);
            if (mode == 3 || mode == 5) r.mctx->output[0]->has_meta = 0;
            r.mctx->output[0]->meta.frame = NULL;
            /* Missing metadata is not an ownership return; MPP retains the frame. */
            r.mctx->input[r.mctx->ninput++] = s->mpp_frame;
        }
        AVPacket p = {0}; int ret = rkmpp_get_packet(&ctx, &p, 0);
        if (mode == 0) assert(ret == -ENOMEM);
        if (mode == 1) assert(ret == AVERROR_EOF && r.eos_received);
        if (mode >= 2) assert(ret == AVERROR_EXTERNAL && !r.eos_received);
        if (mode < 3) assert(!queued(&r) && !frame_live && !buffer_live);
        else assert(queued(&r) == 1 && frame_live == 1);
        assert(!packet_live); free(p.data); clean(&ctx);
    }
}
static void low_delay_tests(void) {
    for (int persistent = 0; persistent < 2; persistent++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); wrapper_init(&ctx);
        ctx.flags = AV_CODEC_FLAG_LOW_DELAY;
        r.mctx->reject_first = persistent ? 1000 : 1;
        int ret = public_input(&ctx, 17);
        AVPacket p = {0};
        if (!persistent) {
            assert(ret == 0 && r.mctx->accepted == 1 && r.mctx->tries == 2);
            assert(r.mctx->sleeps == 1 && r.mctx->timed_gets == 1);
            assert(avcodec_receive_packet(&ctx, &p) == 0 && p.pts == 17);
            av_packet_unref(&p);
            assert(avcodec_receive_packet(&ctx, &p) == -EAGAIN);
        } else {
            assert(ret == AVERROR_EXTERNAL && !r.mctx->accepted && !queued(&r));
            assert(r.mctx->tries == 100 && r.mctx->sleeps == 99 && !r.mctx->gets);
            assert(r.mctx->elapsed_us == 99000 && !ctx.internal->draining_done);
            assert(!resource_live && !frame_live && !buffer_live);
        }
        assert(!r.mctx->blocks && !r.mctx->empty_blocks); clean(&ctx);
    }
}
static void stalled_tests(void) {
    for (int mode = 0; mode < 4; mode++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); wrapper_init(&ctx);
        if (mode == 0) r.mctx->reject_put = 1;
        if (mode == 1 || mode == 2) r.mctx->hold_outputs = 1;
        if (mode == 2) ctx.flags = AV_CODEC_FLAG_LOW_DELAY;
        if (mode == 3) r.mctx->reject_first = 1;
        int ret = mode == 2 ? public_input(&ctx, 9) : avcodec_send_frame(&ctx, NULL);
        if (mode == 3) {
            assert(ret == 0 && r.eos_received && ctx.internal->draining_done);
            assert(r.mctx->tries == 2 && r.mctx->sleeps == 1 && r.mctx->eos_count == 1);
        } else {
            assert(ret == AVERROR_EXTERNAL && !r.eos_received);
            if (mode == 0) {
                assert(!r.eos_queued && !queued(&r) && !r.mctx->gets);
                assert(r.mctx->tries == 100 && r.mctx->sleeps == 99);
            } else {
                assert(r.mctx->tries == 1 && r.mctx->accepted == 1);
                assert(r.mctx->timed_gets == 1 && r.mctx->elapsed_us == 1000000);
            }
            if (mode != 2) {
                /* Fixed encode.c marks done EVEN on fatal/no packet. The first
                 * public send must expose fatal, never silently appear as EOF. */
                assert(ctx.internal->draining_done);
                assert(r.mctx->eos_count == (mode == 1));
            } else assert(!ctx.internal->draining_done);
        }
        assert(!r.mctx->blocks); clean(&ctx); /* fatal means close, not retry drain */
    }
    /* A prefetched packet followed by put failure must be unrefed by the real
     * wrapper; old sent slot and new unsent slot still close without double free. */
    AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); wrapper_init(&ctx);
    r.async_frames = 1; r.mctx->hold_outputs = 1;
    assert(public_input(&ctx, 0) == 0);
    r.mctx->reject_put = 1;
    assert(public_input(&ctx, 1) == AVERROR_EXTERNAL);
    assert(!ctx.internal->buffer_pkt->data && !queued(&r) && slots(&r) == 1);
    assert(r.mctx->accepted == 1 && !r.mctx->packet_overwrites); clean(&ctx);
}
static void close_tests(void) {
    for (int codec = AV_CODEC_ID_H264; codec <= AV_CODEC_ID_HEVC; codec++) {
        for (int early = 0; early < 3; early++) {
            AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, early & 1); ctx.codec_id = codec;
            for (int i = 0; i < 8; i++) {
                AVFrame *f = input(i); MPPEncFrame *s = rkmpp_submit_frame(&ctx, f);
                assert(s && rkmpp_send_frame(&ctx, s) == 0); av_frame_free(&f);
            }
            if (early == 0) {
                AVPacket p = {0}; for (int i = 0; i < 8; i++) {
                    assert(rkmpp_get_packet(&ctx, &p, 0) == 0); free(p.data); p = (AVPacket){0};
                }
                assert(!frame_live && !buffer_live);
            } else if (early == 1) {
                process_one(r.mctx); /* residual packet plus residual input */
            } else {
                mock_reset(r.mctx); /* reset then close's reset and destroy */
            }
            clean(&ctx);
        }
    }
    for (int mode = 0; mode < 3; mode++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); AVFrame *f = input(0);
        f->pict_type = AV_PICTURE_TYPE_I; MPPEncFrame *s = rkmpp_submit_frame(&ctx, f); assert(s);
        if (mode == 0) fail = PREP;
        if (mode == 1) fail = IDR;
        if (mode == 2) r.mctx->reject_put = 1;
        assert(rkmpp_send_frame(&ctx, s) < 0 && !s->sent && !r.mctx->accepted);
        av_frame_free(&f); clean(&ctx);
    }
}
static void normal_encode_tests(void) {
    for (int codec = AV_CODEC_ID_H264; codec <= AV_CODEC_ID_MJPEG; codec++) {
        for (int soft = 0; soft < 2; soft++) {
            AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, soft); ctx.codec_id = codec;
            wrapper_init(&ctx);
            AVPacket p = {0}; int outputs = 0;
            for (int i = 0; i < 180; i++) {
                assert(public_input(&ctx, i) == 0);
                assert(avcodec_receive_packet(&ctx, &p) == 0);
                assert(p.pts == i && p.dts == i && p.data[0] == 0x5a); outputs++;
                av_packet_unref(&p);
                assert(avcodec_receive_packet(&ctx, &p) == -EAGAIN);
                assert(slots(&r) == 1 && !queued(&r));
            }
            assert(avcodec_send_frame(&ctx, NULL) == 0);
            assert(avcodec_receive_packet(&ctx, &p) == AVERROR_EOF);
            assert(outputs == 180 && r.eos_received && r.mctx->eos_count == 1 && !queued(&r));
            clean(&ctx);
        }
    }
}
static void additional_error_tests(void) {
    for (int mode = 0; mode < 4; mode++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); AVFrame *f = input(2);
        MPPEncFrame *s = rkmpp_submit_frame(&ctx, f); assert(s); av_frame_free(&f);
        assert(rkmpp_send_frame(&ctx, s) == 0);
        AVPacket p = {0};
        if (mode == 0) r.mctx->control_error = 1;
        if (mode == 1) r.mctx->null_packet = 1;
        if (mode == 2) r.mctx->hold_outputs = 1;
        if (mode == 3) r.mctx->reset_error = 1;
        if (mode < 3) {
            int ret = rkmpp_get_packet(&ctx, &p, 0);
            assert(ret == (mode == 0 ? AVERROR_EXTERNAL : mode == 1 ? -ENOMEM : -EAGAIN));
            assert(queued(&r) == 1 && frame_live == 1 && !p.data);
        }
        clean(&ctx); /* including failed reset with raw inputs still on MPP list */
    }
    AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0);
    MPPEncFrame *s = rkmpp_submit_frame(&ctx, NULL); assert(s);
    assert(rkmpp_send_frame(&ctx, s) == 0); process_one(r.mctx);
    clean(&ctx); /* bufferless EOS still on MPP packet list */
}
static void wrapper_error_tests(void) {
    for (int mode = 0; mode < 6; mode++) {
        AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, mode == 1); wrapper_init(&ctx);
        AVFrame *f = input(1); /* inject allocation faults only inside callback */
        if (mode == 0) fail = CLONE;
        if (mode == 1) fail = FRAME_ALLOC;
        if (mode == 2) fail = PACKET_ALLOC;
        if (mode == 3) r.mctx->get_error = 1;
        if (mode >= 4) {
            r.async_frames = 1; r.mctx->hold_outputs = 1;
            assert(public_input(&ctx, 0) == 0);
            process_one(r.mctx);
            if (mode == 4) r.mctx->output[0]->has_meta = 0;
            r.mctx->output[0]->meta.frame = NULL;
            /* The mock MPP owns unreclaimed metadata until destroy. */
            r.mctx->input[r.mctx->ninput++] = r.frame_list->mpp_frame;
        }
        int ret = avcodec_send_frame(&ctx, f);
        assert(!ctx.internal->in_frame->buf[0] && !ctx.internal->buffer_frame->buf[0]);
        assert(f->pts == 1 && f->resource->refs == 1); av_frame_free(&f);
        assert(ret == (mode < 3 ? -ENOMEM : AVERROR_EXTERNAL));
        assert(!ctx.internal->buffer_pkt->data && !ctx.internal->draining_done);
        assert(!get_oldest_unsent_frame(r.frame_list) && slots(&r) <= 1);
        assert(r.mctx->accepted == (mode >= 2));
        assert(queued(&r) == (mode >= 4)); clean(&ctx);
    }
    /* The true public API can buffer one input behind one packet: send success
     * is not callback success. Receive consumes that input exactly once later. */
    AVCodecContext ctx; RKMPPEncContext r; init(&ctx, &r, 0); wrapper_init(&ctx);
    AVFrame *f = input(0); assert(avcodec_send_frame(&ctx, f) == 0); av_frame_free(&f);
    f = input(1); assert(avcodec_send_frame(&ctx, f) == 0); av_frame_free(&f);
    assert(r.mctx->accepted == 1 && ctx.internal->buffer_frame->buf[0]);
    f = input(2); assert(avcodec_send_frame(&ctx, f) == -EAGAIN); av_frame_free(&f);
    AVPacket p = {0};
    assert(avcodec_receive_packet(&ctx, &p) == 0 && p.pts == 0); av_packet_unref(&p);
    assert(avcodec_receive_packet(&ctx, &p) == 0 && p.pts == 1); av_packet_unref(&p);
    assert(r.mctx->accepted == 2 && !ctx.internal->buffer_frame->buf[0]);
    assert(avcodec_receive_packet(&ctx, &p) == -EAGAIN); clean(&ctx);
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "limit")) { limit_tests(); return 0; }
    if (argc == 2 && !strcmp(argv[1], "low-delay")) { low_delay_tests(); return 0; }
    failure_tests(); queue_tests(); limit_tests(); low_delay_tests();
    packet_tests(); stalled_tests(); close_tests();
    normal_encode_tests(); additional_error_tests(); wrapper_error_tests();
    puts("RKMPP actual-function lifetime regressions passed"); return 0;
}
